"""Server-side access control for the EduSport tenancy layer.

One decorator (:func:`org_access`) resolves the tenant, verifies membership,
applies the school entitlement bridge (Sports & Clubs feature access + school
subscription), checks the organisation status and enforces plan features.
Sidebar states are presentation only — nothing here trusts a URL or form value.
"""
from datetime import date
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse

from results.decorators import GRACE_DAYS
from results.models import SchoolSubscription
from modules.sports.access import is_platform_staff, module_available

from .entitlements import entitlements_for
from .models import (
    SportsOrganisation,
    SportsOrganisationMembership,
    SportsOrganisationSchoolLink,
)
from .services import SESSION_KEY

#: Membership roles that may administer the whole organisation.
ORG_ADMIN_ROLES = ("org_admin",)

#: Roles that belong to a learner or guardian portal. Everyone else with a
#: school belongs to the school's staff side.
PORTAL_ONLY_ROLES = ("student", "parent")


def is_school_staff(user):
    """A school-side account (staff, teacher, admin) rather than a portal user.

    Teachers do not need an EduSport membership to use their own school's
    workspace: their school link plus the Sports & Clubs grant is the gate.
    """
    if not getattr(user, "is_authenticated", False):
        return False
    if is_platform_staff(user):
        return True
    if (getattr(user, "role", "") or "").lower() in PORTAL_ONLY_ROLES:
        return False
    return bool(getattr(user, "school_id", None))


def school_link_for(user):
    """The school's EduSport link row, if the school has one."""
    if not is_school_staff(user) or not getattr(user, "school_id", None):
        return None
    return (
        SportsOrganisationSchoolLink.objects
        .select_related("organisation", "organisation__branding")
        .filter(school_id=user.school_id)
        .first()
    )


def school_workspace_url(user):
    """Where a school user's Sports & Clubs entry should land.

    Returns the EduSport workspace only when the school is linked and the
    workspace is live; otherwise ``None`` so callers keep the classic page
    (no dead ends for schools that have not activated EduSport yet).
    """
    if not is_school_staff(user) or not module_available(user):
        return None
    link = school_link_for(user)
    if link is None or not link.is_activated:
        return None
    return reverse("edusport:workspace")


def memberships_for(user):
    """Active memberships for a user, with everything the workspace needs.

    One join fetches the organisation, its branding, plan/subscription and
    school link so tenant resolution never turns into 4-6 lazy queries.
    """
    if not getattr(user, "is_authenticated", False):
        return SportsOrganisationMembership.objects.none()
    return (
        SportsOrganisationMembership.objects
        .filter(user=user, status="active")
        .select_related(
            "organisation",
            "organisation__branding",
            "organisation__settings",
            "organisation__subscription__plan",
            "organisation__school_link__school",
        )
    )


def user_organisations(user):
    return [m.organisation for m in memberships_for(user)]


def current_organisation(request):
    """Resolve the active tenant for this request (memoised per request)."""
    if hasattr(request, "_edusport_org"):
        return request._edusport_org

    org = None
    membership = None
    requested_id = request.session.get(SESSION_KEY)

    if getattr(request.user, "is_authenticated", False):
        # Reuse the list the context processor already fetched (if it ran).
        memberships = getattr(request, "_edusport_memberships", None)
        if memberships is None:
            memberships = list(memberships_for(request.user))
            request._edusport_memberships = memberships
        if requested_id:
            membership = next(
                (m for m in memberships if m.organisation_id == int(requested_id)), None,
            )
        if membership is None:
            membership = next(
                iter(sorted(memberships, key=lambda m: m.organisation.name.lower())), None,
            )
        if membership is not None:
            org = membership.organisation
            if request.session.get(SESSION_KEY) != org.pk:
                request.session[SESSION_KEY] = org.pk
        elif is_platform_staff(request.user) and requested_id:
            org = SportsOrganisation.objects.filter(pk=requested_id).first()
        elif is_school_staff(request.user):
            # A teacher / school admin belongs to the school that owns the link,
            # so the school tenant is theirs without an EduSport membership.
            link = school_link_for(request.user)
            if link is not None and link.is_activated:
                org = link.organisation
                request._edusport_school_member = True

    request._edusport_org = org
    request._edusport_membership = membership
    return org


def current_membership(request):
    current_organisation(request)
    return getattr(request, "_edusport_membership", None)


def set_current_organisation(request, organisation):
    request.session[SESSION_KEY] = organisation.pk
    request._edusport_org = organisation
    request._edusport_membership = memberships_for(request.user).filter(
        organisation=organisation,
    ).first()


def can_manage_organisation(user, organisation, membership=None):
    if is_platform_staff(user):
        return True
    membership = membership or memberships_for(user).filter(organisation=organisation).first()
    return bool(membership and membership.is_admin)


# =========================================================
# DENIALS
# =========================================================
_DENIALS = {
    "membership": (
        "You do not belong to this organisation",
        "Your account has no active EduSport membership for this organisation. "
        "Ask an organisation administrator to invite you.",
    ),
    "role": (
        "Your role cannot open this page",
        "Your membership role does not include this area. "
        "Ask an organisation administrator if you need access.",
    ),
    "plan": (
        "This feature is not in your plan",
        "Your organisation's EduSport plan does not include this feature. "
        "Ask an organisation administrator to upgrade the plan.",
    ),
    "suspended": (
        "EduSport access is suspended",
        "This organisation's EduSport workspace is currently suspended. "
        "Contact the EduSport platform team to restore access.",
    ),
    "access": (
        "This service is switched off for your account",
        "Your organisation includes this service, but your personal access was "
        "switched off. Ask an organisation administrator or the EduSport platform "
        "team to restore it.",
    ),
    "workspace": (
        "This workspace has no records yet",
        "Sports & Clubs keeps every roster, fixture and certificate against a "
        "school. No school is linked to this organisation yet, so there is nothing "
        "to open here. A platform administrator can link one from the Control Tower.",
    ),
    "school": (
        "Sports & Clubs is not enabled",
        "EduSport uses your school's Sports & Clubs module, which is not enabled "
        "for this school. Ask your school administrator about access.",
    ),
}


def access_denied(request, organisation, reason):
    title, body = _DENIALS.get(reason, _DENIALS["role"])
    return render(
        request,
        "edusport/denied.html",
        {
            "organisation": organisation,
            "denial_title": title,
            "denial_body": body,
            "denial_reason": reason,
        },
        status=403,
    )


def _school_gate(request, organisation):
    """Apply the existing school gates to school-linked tenants."""
    school = organisation.school
    if school is None or is_platform_staff(request.user):
        return None

    if not module_available(request.user):
        try:
            return redirect(f"{reverse('module_locked', kwargs={'key': 'sports'})}?reason=module")
        except Exception:  # pragma: no cover - URL always exists
            return access_denied(request, organisation, "school")

    # PlanLimitMiddleware already resolved the school subscription for this
    # request — reuse it instead of paying for the same row twice.
    subscription = getattr(request, "school_subscription", None)
    if subscription is None:
        subscription = SchoolSubscription.objects.filter(school=school).first()
    if not subscription or not subscription.is_valid():
        if subscription and subscription.is_active and subscription.end_date:
            days_late = (date.today() - subscription.end_date).days
            if 0 <= days_late <= GRACE_DAYS:
                return None
        return redirect("subscription_expired")
    return None


# =========================================================
# DECORATORS
# =========================================================
def org_access(*roles, feature=None):
    """Guard an organisation-scoped view.

    ``roles`` are membership roles allowed through (empty = any active member).
    ``feature`` is an entitlement key required by the page.
    Platform staff (CEO / super admin) keep support access for every tenant.
    """

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            organisation = current_organisation(request)
            if organisation is None:
                return redirect("edusport:home")

            membership = getattr(request, "_edusport_membership", None)
            request.edusport_org = organisation
            request.edusport_membership = membership
            request.edusport_entitlements = entitlements_for(organisation)

            staff = is_platform_staff(request.user)
            school_member = getattr(request, "_edusport_school_member", False)
            if not staff:
                if membership is None and not school_member:
                    return access_denied(request, organisation, "membership")
                gated = _school_gate(request, organisation)
                if gated is not None:
                    return gated
                if organisation.status == "suspended":
                    return access_denied(request, organisation, "suspended")
                # Role-restricted pages (settings, members, audit) stay closed
                # to school staff who joined through the school link.
                if roles and (membership is None or membership.role not in roles):
                    return access_denied(request, organisation, "role")

            if feature and not (staff or request.edusport_entitlements.can(feature)):
                return access_denied(request, organisation, "plan")

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def platform_staff_required(view_func):
    """Control Tower only — never a school tenant."""

    @login_required
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not is_platform_staff(request.user):
            return access_denied(request, None, "role")
        return view_func(request, *args, **kwargs)

    return wrapper
