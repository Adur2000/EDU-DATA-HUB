"""First-login privacy enforcement.

``ForcePasswordChangeMiddleware`` redirects any signed-in user whose
``must_change_password`` flag is set to the change-password page and keeps
them there (plus logout) until they choose a new password. All other
requests pass through untouched.

The flag is raised when an account is provisioned (teachers/staff) or an
admin resets the password, so a freshly issued password is never a
permanent one.
"""
from django.shortcuts import redirect, render
from django.urls import reverse


CHANGE_PASSWORD_URL = "/change-password/"

# Paths reachable while the change is pending. Everything else is blocked.
_ALLOWED_PREFIXES = (
    "/change-password",
    "/logout",
    "/static/",
    "/media/",
)


class ForcePasswordChangeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and getattr(user, "must_change_password", False)
        ):
            path = request.path or "/"
            if not path.startswith(_ALLOWED_PREFIXES):
                return redirect(CHANGE_PASSWORD_URL)

        return self.get_response(request)


# ----------------------------------------------------------------------
# View: the change-password page the middleware funnels users to.
# ----------------------------------------------------------------------
def change_password_first_login(request):
    """Let a flagged user replace their own password; clears the flag."""
    from django.contrib import messages
    from django.contrib.auth import update_session_auth_hash

    if not request.user.is_authenticated:
        return redirect("login")

    def _home():
        # _home_for_role is the single destination resolver. It asks
        # tuition_auth.tuition_home_for first — Tuition Room, tuition student
        # portal, tuition parent portal — then falls back to the unchanged
        # school role ladder. Keeping a second tuition branch here used to
        # mean two places to keep in step; the first-change-after-login flow
        # now resolves exactly like every other caller.
        from .portal_views import _home_for_role
        try:
            return redirect(_home_for_role(request.user))
        except Exception:
            return redirect("dashboard")

    if not getattr(request.user, "must_change_password", False):
        # Nothing pending — send them where they were heading.
        return _home()

    if request.method == "POST":
        new1 = request.POST.get("new_password") or ""
        new2 = request.POST.get("confirm_password") or ""

        if not new1 or not new2:
            messages.error(request, "Both password fields are required.")
        elif new1 != new2:
            messages.error(request, "Passwords do not match.")
        elif len(new1) < 6:
            messages.error(request, "Password must be at least 6 characters.")
        else:
            from django.contrib.auth.password_validation import validate_password
            from django.core.exceptions import ValidationError as DjangoValidationError

            try:
                validate_password(new1, user=request.user)
            except DjangoValidationError as exc:
                messages.error(request, " ".join(exc.messages))
            else:
                request.user.set_password(new1)
                request.user.must_change_password = False
                request.user.save(
                    update_fields=["password", "must_change_password"])
                # Keep the session signed in despite the hash change.
                update_session_auth_hash(request, request.user)
                messages.success(
                    request,
                    "Password updated successfully — welcome aboard!")
                return _home()

    # Portal shell context (nav, unread badge, home link).
    try:
        from .portal_views import _portal_ctx
        ctx = _portal_ctx(request.user, {}, request)
    except Exception:
        ctx = {}
    ctx["page_title"] = "Set Your New Password"
    return render(request, "results/change_password_first_login.html", ctx)
