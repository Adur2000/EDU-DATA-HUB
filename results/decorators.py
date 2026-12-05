from datetime import date

from django.shortcuts import redirect
from functools import wraps

from .models import SchoolSubscription

#: Days after expiry that still allow full access (mirrors
#: modules.billing.middleware.plan_limit.GRACE_DAYS — kept in sync).
GRACE_DAYS = 3


def control_tower_required(view_func):
    """Allow only Control Tower users (CEO / Super Admin). School staff are
    redirected to their dashboard — cross-school revenue, ledger and platform
    payment configuration must never leak into a school tenancy."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not (request.user.is_superuser
                or getattr(request.user, "role", None) in ("ceo", "super_admin")):
            from django.contrib import messages
            messages.error(request, "Control Tower access required.")
            return redirect("dashboard")
        return view_func(request, *args, **kwargs)

    return wrapper


def subscription_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        if not request.user.is_authenticated:
            return redirect("login")

        # superuser bypass
        if request.user.is_superuser:
            return view_func(request, *args, **kwargs)

        # A group member has no ``user.school`` of their own; the resolver
        # returns the school they switched into (validated on every request).
        # With no school selected they are on the group overview, which is a
        # legitimate page and must not be bounced to /no-school/.
        from . import tenant as _tenant

        context = _tenant.acting_context(request)
        if context.is_group and context.school is None:
            return view_func(request, *args, **kwargs)
        school = context.school or getattr(request.user, "school", None)

        if not school:
            return redirect("no_school")

        # PlanLimitMiddleware already resolved this for the request. Reusing
        # it avoids a second identical subscription query on every page.
        sub = getattr(request, "school_subscription", None)
        if sub is None:
            sub = SchoolSubscription.objects.filter(school=school).first()

        if not sub or not sub.is_valid():
            # Grace window: a recently expired subscription (≤ GRACE_DAYS)
            # keeps full access so the middleware's renewal funnel — not a
            # hard block — decides what the school sees.
            if sub and sub.is_active and sub.end_date:
                days_late = (date.today() - sub.end_date).days
                if 0 <= days_late <= GRACE_DAYS:
                    return view_func(request, *args, **kwargs)
            return redirect("subscription_expired")

        return view_func(request, *args, **kwargs)

    return wrapper