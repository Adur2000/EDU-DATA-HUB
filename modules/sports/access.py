"""Central server-side access control for the Sports & Clubs module.

Every route is guarded by :func:`sports_access`, so the rules live in one place
instead of being re-implemented per view:

1. the user is signed in;
2. the school has an active subscription (platform-wide gate, with grace);
3. the module is enabled for the school in the CEO module matrix;
4. the role is allowed:
   - platform staff (superuser / CEO) keep Control-Tower recovery access;
   - school admins get the whole module;
   - teachers / staff need at least one of the requested permissions;
   - students and parents are only allowed on the portal pages that pass
     ``portal=("student",)`` or ``portal=("parent",)`` and enforce ownership
     inside the view.

The sidebar lock icons are presentation only; nothing here depends on them.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse

from results.decorators import subscription_required
from results.models import SchoolFeatureAccess
from results.utils.school import get_school
from results.views import has_perm_flag

#: Roles that belong to a learner / guardian portal.
PORTAL_ROLES = ("student", "parent")

#: Roles with school-wide (or platform-wide) authority inside the module.
MANAGER_ROLES = ("admin", "ceo", "super_admin")


def is_platform_staff(user):
    """Superusers and Control-Tower roles are never blocked by a school toggle.

    Stored roles are not consistently cased (``CEO`` vs ``ceo``), so compare
    case-insensitively — a platform owner must never be treated as a tenant user.
    """
    role = (getattr(user, "role", "") or "").lower()
    return bool(getattr(user, "is_superuser", False)) or role in ("ceo", "super_admin")


def is_manager(user):
    return is_platform_staff(user) or (getattr(user, "role", "") or "").lower() == "admin"


def module_available(user):
    """True when the Sports & Clubs module may be used for this user's school.

    A missing ``SchoolFeatureAccess`` row means nothing was switched off, which
    matches how the sidebar already treats absent rows.
    """
    if is_platform_staff(user):
        return True
    school = get_school(user)
    if school is None:
        return False
    access = SchoolFeatureAccess.objects.filter(school=school).only("sports").first()
    return access is None or access.sports


def _safe_reverse(name, fallback="/"):
    try:
        return reverse(name)
    except NoReverseMatch:
        return fallback


def portal_home(user):
    role = getattr(user, "role", "")
    if role == "student":
        return _safe_reverse("student_dashboard", "/")
    if role == "parent":
        return _safe_reverse("parent_dashboard", "/")
    return _safe_reverse("dashboard", "/")


def sports_home(user):
    """Where "Back to Sports" should point for this user."""
    if getattr(user, "role", "") in ("student", "parent"):
        return _safe_reverse("module_sports:student_view" if user.role == "student"
                             else "module_sports:parent_view")
    if is_manager(user):
        return _safe_reverse("module_sports:dashboard")
    return portal_home(user)


#: Engine route names mapped to EduSport feature keys, so a platform switch
#: (Control Tower → Feature & service switches) also closes the direct URL.
ROUTE_FEATURES = {
    "teams": "teams", "team_detail": "teams",
    "matches": "matches", "match_detail": "matches",
    "clubs": "clubs", "club_detail": "clubs",
    "tournaments": "competitions", "tournament_detail": "competitions",
    "certification_centre": "certificates", "certificate_preview": "certificates",
    "certificate_pdf": "certificates", "issue_certificate": "certificates",
    "reports": "reports",
    "participation_excel": "exports", "certificate_bulk_pdf": "exports",
    "certificate_sample": "certificates",
}


def organisation_for(user):
    """The EduSport tenant behind a user (school link first, then membership)."""
    from modules.edusport.models import (
        SportsOrganisationMembership, SportsOrganisationSchoolLink,
    )

    school = get_school(user)
    if school is not None:
        link = (
            SportsOrganisationSchoolLink.objects.filter(school=school)
            .select_related("organisation").first()
        )
        if link is not None:
            return link.organisation
    membership = (
        SportsOrganisationMembership.objects.filter(user=user, status="active")
        .select_related("organisation").first()
    )
    return membership.organisation if membership is not None else None


def access_denied(request, reason, status=403):
    """Professional Access-Denied page (never a raw 403/stack trace)."""
    messages = {
        "module": (
            "Sports & Clubs is not available",
            "This module is not enabled for your school. Please contact your "
            "school administrator if you believe you should have access.",
        ),
        "locked": (
            "This service is switched off",
            "An EduSport administrator has switched this service off for your "
            "organisation. Contact your organisation administrator to have it "
            "enabled again.",
        ),
        "permission": (
            "Feature access restricted",
            "You do not currently have permission to access this section. "
            "Please contact your School Administrator if you believe you "
            "require access.",
        ),
    }
    title, body = messages.get(reason, messages["permission"])
    return render(
        request,
        "sports/access_denied.html",
        {
            "denial_title": title,
            "denial_body": body,
            "denial_reason": reason,
            "sports_home": sports_home(request.user),
            "portal_home": portal_home(request.user),
        },
        status=status,
    )


def sports_access(*perms, portal=()):
    """Guard a Sports & Clubs view.

    ``perms`` are TeacherPermission/StaffPermission fields; a teacher or staff
    member passes when at least one of them is granted. Admins and platform
    staff always pass (after the module gate). ``portal`` lists the portal
    roles allowed on this page — only pass it for views that resolve and
    enforce the signed-in learner/guardian themselves.
    """

    def decorator(view_func):
        @login_required
        @subscription_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user

            if not module_available(user):
                return access_denied(request, "module")

            # Platform switches (Control Tower) close the direct URL too — the
            # sidebar lock is only the visible half of the rule.
            feature = ROUTE_FEATURES.get(
                getattr(getattr(request, "resolver_match", None), "url_name", ""),
            )
            if feature and not is_platform_staff(user):
                organisation = organisation_for(user)
                if organisation is not None:
                    from modules.edusport.entitlements import entitlements_for

                    if entitlements_for(organisation).overrides.get(feature) is False:
                        return access_denied(request, "locked")

            role = getattr(user, "role", "")
            if role in PORTAL_ROLES:
                if role in portal:
                    return view_func(request, *args, **kwargs)
                # Portals never see the management workspace: send them to
                # their own sports page instead of an error wall.
                return redirect(sports_home(user))

            if is_manager(user):
                return view_func(request, *args, **kwargs)

            if perms and any(has_perm_flag(user, perm) for perm in perms):
                return view_func(request, *args, **kwargs)

            return access_denied(request, "permission")

        return wrapper

    return decorator


# --------------------------------------------------------------------------
# Identity helpers — reuse the platform's existing user <-> student links
# --------------------------------------------------------------------------
def student_for_user(user):
    """The Student row behind a role=student portal account (or None)."""
    if getattr(user, "role", "") != "student":
        return None
    student = getattr(user, "student_profile", None)
    if student is not None:
        return student
    # Legacy accounts without the FK link: the admission number as username.
    from results.models import Student

    username = (user.username or "").strip()
    if username and get_school(user) is not None:
        return Student.objects.filter(
            school=get_school(user), student_id__iexact=username
        ).first()
    return None


def children_for_user(user):
    """Students linked to a role=parent account (link table, then phone)."""
    if getattr(user, "role", "") != "parent":
        return []
    try:
        from results.portal import parent_children

        return list(parent_children(user))
    except Exception:
        return []


def owns_student(user, student):
    """True when the signed-in user is allowed to see this student's sports data."""
    if student is None:
        return False
    if is_manager(user):
        return True
    role = getattr(user, "role", "")
    if role == "student":
        mine = student_for_user(user)
        return mine is not None and mine.pk == student.pk
    if role == "parent":
        return any(child.pk == student.pk for child in children_for_user(user))
    return False
