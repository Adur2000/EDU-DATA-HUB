"""Plan limit enforcement middleware.

On every request by a school-scoped user, checks the school's subscription
state (SchoolSubscription is the source of truth; School fields are the
denormalised cache). Expired / suspended schools are redirected to their
Payment Settings with a clear message; a short-lived ``request.school_plan``
is attached for downstream use (module gating, limits).

Control Tower users, staff/superusers and auth/health endpoints are exempt.
Grace handling: days 0–3 after expiry stay fully usable (grace), days 4–7
are read-only flagged via ``request.plan_readonly``, day 7+ suspends.
"""
from datetime import date

from django.contrib import messages
from django.shortcuts import redirect

EXEMPT_PREFIXES = (
    "/login", "/logout", "/admin", "/healthz", "/static", "/media",
    "/documentation/payment-settings",  # where we send them to fix it
    "/modules/payments",                # parent-facing payment pages
    "/password-reset", "/accounts/password",
)
GRACE_DAYS = 3
READONLY_DAYS = 7


def _is_control_tower(user):
    return bool(
        user.is_authenticated
        and (user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin"))
    )


class PlanLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        path = request.path or "/"

        if (
            user is None or not user.is_authenticated
            or _is_control_tower(user)
            or getattr(user, "is_staff", False)
            or path.startswith(EXEMPT_PREFIXES)
        ):
            return self.get_response(request)

        school = getattr(user, "school", None)
        if school is None:
            return self.get_response(request)

        # Standalone tuition tenants bought Tuition Management ONLY — they
        # hold no platform subscription by design (their entitlement lives
        # in TuitionEntitlement, enforced by tuition_guard). Never funnel
        # them into the school payment flow.
        if getattr(school, "tenant_mode", "full_school") == "tuition_only":
            request.school_plan = None
            request.school_subscription = None
            request.plan_readonly = False
            return self.get_response(request)

        # Attach the plan for downstream gating (views, template tag).
        try:
            from results.feature_access import subscription_row
            from results.plans import plan_for_school
            # The dashboard header and the tuition entitlement read this same
            # row; the per-request row cache makes the three reads one SELECT.
            plan, sub = plan_for_school(
                school, sub=subscription_row(school))
        except Exception:  # noqa: BLE001 — never break a request on plan lookup
            plan = sub = None
        request.school_plan = plan
        request.school_subscription = sub
        request.plan_readonly = False

        today = date.today()
        end = getattr(sub, "end_date", None) if sub is not None else None

        if sub is not None and not sub.is_active:
            return self._block(request)
        if end is not None and end < today:
            days_late = (today - end).days
            if days_late > READONLY_DAYS:
                return self._block(request)
            if days_late > GRACE_DAYS:
                request.plan_readonly = True  # days 4–7: read-only
        return self.get_response(request)

    def _block(self, request):
        if request.method == "POST" or request.headers.get("HX-Request") == "true":
            from django.http import JsonResponse
            return JsonResponse(
                {"error": "subscription_inactive",
                 "message": "Your subscription is inactive. Renew to continue."},
                status=402,
            )
        messages.warning(
            request,
            "Your school's subscription is inactive or expired. "
            "Renew now from Payment Settings to restore full access.",
        )
        return redirect("module_documentation:payment_settings")
