"""EduSport workspace + Control Tower tenancy views."""
import re

from results.group_access import has_school_admin_rights
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from modules.sports.access import is_platform_staff

from .access import (
    ORG_ADMIN_ROLES,
    access_denied,
    can_manage_organisation,
    current_organisation,
    memberships_for,
    org_access,
    platform_staff_required,
    set_current_organisation,
)
from .dashboard import command_centre
from .navigation import plans_by_feature
from modules.sports.matchday import POSITION_LABELS

from .panel_actions import handle_action, may_write
from .permissions import member_can, member_features
from .panels import (
    PANEL_FEATURES,
    SCHOOL_PANELS,
    build_panel,
    panel_meta,
)
from .entitlements import FEATURES, entitlements_for
from .models import (
    OrganisationPlan,
    SportsOrganisation,
    SportsOrganisationBranding,
    SportsOrganisationInvitation,
    SportsOrganisationMembership,
    SportsOrganisationSchoolLink,
    SportsOrganisationSettings,
    SportsOrganisationSubscription,
)
from .services import (
    accept_invitation,
    activate_school,
    activate_subscription,
    bootstrap_organisation,
    create_invitation,
    create_org_admin,
    entry_code_for,
    invitation_from_token,
    record_audit,
    reset_org_admin_password,
)

HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

#: Every Sports & Clubs service EduSport hosts. The engine's own routes are the
#: single implementation — EduSport is the one place they are entered from.
#: Every panel the workspace can open, with the counter we already measured.
SPORTS_SERVICES = (
    ("matchday", "📋", "Matchday Centre", "Pick a squad, shape and starting eleven.", None),
    ("teams", "🏃", "Teams", "Squads, coaches, rosters and age groups.", "teams"),
    ("fixtures", "⚽", "Fixtures & results", "Fixtures, results and match sheets.", "matches"),
    ("clubs", "🎭", "Clubs & societies", "Club registers, patrons and membership.", "clubs"),
    ("athletes", "🎓", "Athletes", "Player profiles, registration and availability.", None),
    ("schedule", "🗓️", "Schedule", "Training sessions and venue slots across teams.", None),
    ("calendar", "📅", "Calendar", "Co-curricular events on the school calendar.", None),
    ("tournaments", "🏆", "Tournaments", "Competitions, brackets, standings and results.", "competitions"),
    ("equipment", "🧤", "Equipment", "Kit inventory, issue and returns.", None),
    ("facilities", "🏟️", "Facilities", "Pitches, courts, halls and bookings.", None),
    ("scouting", "🔭", "Talent scouting", "Trial notes and talent pipelines.", None),
    ("parent", "👨‍👩‍👧", "Parent access", "Guardian view of fixtures, consent and progress.", None),
    ("certificates", "🏅", "Certification Centre", "Design, issue, verify and bulk-export certificates.", "certificates"),
    ("reports", "🗂️", "Reports", "Participation, performance and spreadsheet exports.", None),
)


#: Panel -> entitlement key, so a plan-locked tile cannot be a link.
SERVICE_FEATURES = {
    "teams": "teams",
    "fixtures": "matches",
    "matchday": "matches",
    "clubs": "clubs",
    "athletes": "athletes",
    "certificates": "certificates",
    "reports": "reports",
}


def _sports_services(organisation, usage, entitlements, plan_for, allowed=None):
    """Links into every engine service, with the counts we already measured.

    A service the plan does not include stays discoverable but is rendered as a
    lock, never as a link that would land on a 403.
    """
    services = []
    for name, icon, label, blurb, count_key in SPORTS_SERVICES:
        url = reverse("edusport:workspace") + f"?panel={name}"
        feature = SERVICE_FEATURES.get(name)
        if allowed is None:
            on_plan = not feature or entitlements.can(feature)
        else:
            on_plan = not feature or feature in allowed
        locked = not on_plan
        services.append({
            "icon": icon,
            "label": label,
            "blurb": blurb,
            "url": url,
            "count": usage.get(count_key) if count_key else None,
            "locked": locked,
            "lock": {
                "label": label,
                "description": blurb,
                "plan": plan_for.get(feature, ""),
            } if locked else None,
        })
    return services


def _onboarding_steps(entitlements, plan_for, allowed=None):
    """The four guided first steps, each honest about plan locks."""
    spec = (
        ("Step 1", "Add your first team", "Name a squad, pick the sport and age group.",
         "teams", "teams"),
        ("Step 2", "Create a competition", "League table or knockout bracket — or a friendly fixture.",
         "tournaments", "competitions"),
        ("Step 3", "Register athletes", "Add learners to squads so selection and certificates work.",
         "athletes", "athletes"),
        ("Step 4", "Plan the week", "Fixtures, training and facility bookings in one schedule.",
         "schedule", None),
    )
    steps = []
    for step, label, description, panel_key, feature in spec:
        url = reverse("edusport:workspace") + f"?panel={panel_key}"
        if allowed is None:
            locked = bool(feature and not entitlements.can(feature))
        else:
            locked = bool(feature and feature not in allowed)
        steps.append({
            "step": step,
            "label": label,
            "description": description,
            "url": url,
            "locked": locked,
            "lock": {
                "label": label,
                "description": description,
                "plan": plan_for.get(feature, ""),
            } if locked else None,
        })
    return steps


def _colour(value, fallback):
    value = (value or "").strip()
    return value if HEX.match(value) else fallback


def _branding_for(organisation):
    branding, _ = SportsOrganisationBranding.objects.get_or_create(
        organisation=organisation,
        defaults={"display_name": organisation.name},
    )
    return branding


def _settings_for(organisation):
    settings_obj, _ = SportsOrganisationSettings.objects.get_or_create(organisation=organisation)
    return settings_obj


# =========================================================
# ENTRY / ACTIVATION
# =========================================================
@login_required
def home(request):
    """The one EduSport entry point for every user type."""
    user = request.user
    organisation = current_organisation(request)
    if organisation is not None:
        return redirect("edusport:workspace")

    if is_platform_staff(user) and not memberships_for(user).exists():
        return redirect("edusport:platform")

    link = None
    if getattr(user, "school_id", None):
        link = (
            SportsOrganisationSchoolLink.objects
            .select_related("organisation", "organisation__branding")
            .filter(school_id=user.school_id).first()
        )

    context = {
        "school": getattr(user, "school", None),
        "link": link,
        "is_school_admin": has_school_admin_rights(user),
        "memberships": memberships_for(user),
        "plans": OrganisationPlan.objects.filter(is_active=True),
    }
    return render(request, "edusport/home.html", context)


@login_required
def activate(request):
    if request.method != "POST":
        return redirect("edusport:home")

    ok, message, link = activate_school(
        user=request.user,
        school_code=request.POST.get("school_code", ""),
        entry_code=request.POST.get("entry_code", ""),
        request=request,
    )
    if not ok:
        messages.error(request, message)
        return redirect("edusport:home")

    if link is not None:
        set_current_organisation(request, link.organisation)
    messages.success(request, message)
    return redirect("edusport:workspace")


# =========================================================
# WORKSPACE
# =========================================================
@org_access(feature="workspace")
def workspace(request):
    organisation = request.edusport_org
    entitlements = request.edusport_entitlements
    summary = entitlements.summary()
    can_manage = can_manage_organisation(
        request.user, organisation, request.edusport_membership,
    )
    panel_key = (request.GET.get("panel") or "command").strip()

    school_member = getattr(request, "_edusport_school_member", False)
    can_write = may_write(
        request.edusport_membership,
        is_platform_staff(request.user) or school_member,
    )

    # Panels write through the same tenant-scoped handlers as the workspace.
    if request.method == "POST":
        panel_key = (request.POST.get("panel") or "command").strip()
        if can_write:
            response = handle_action(request, organisation)
            if response is not None:
                return response
        messages.error(request, "You cannot make that change in this workspace.")
        return redirect(f"{request.path}?panel={panel_key}")

    is_staff = is_platform_staff(request.user)
    allowed = member_features(organisation, request.edusport_membership, is_staff=is_staff)

    panel = None
    if panel_key != "command":
        feature = PANEL_FEATURES.get(panel_key)
        if feature and feature not in allowed:
            if entitlements.can(feature):
                return access_denied(request, organisation, "access")
            return access_denied(request, organisation, "plan")
        if (panel_key in SCHOOL_PANELS and not organisation.is_school_linked
                and not is_staff):
            return access_denied(request, organisation, "workspace")
        if panel_meta(panel_key) is None:
            panel_key = "command"
        else:
            panel = build_panel(panel_key, request, organisation, entitlements)

    feature_rows = [
        {"key": key, "label": key.replace("_", " ").title(), "enabled": entitlements.can(key)}
        for key in FEATURES
    ]

    # Read-only page: never get_or_create here (a GET must not write).
    branding = getattr(organisation, "branding", None) or SportsOrganisationBranding(
        organisation=organisation, display_name=organisation.name,
    )
    workspace_settings = getattr(organisation, "settings", None) or SportsOrganisationSettings(
        organisation=organisation,
    )

    context = {
        "organisation": organisation,
        "branding": branding,
        "settings": workspace_settings,
        "entitlements": entitlements,
        "membership": request.edusport_membership,
        "subscription": summary["subscription"],
        "plan": summary["plan"],
        "is_live": summary["is_live"],
        "usage": summary["usage"],
        "limit_rows": summary["rows"],
        "feature_rows": feature_rows,
        "command": command_centre(
            organisation, entitlements,
            user=request.user, membership=request.edusport_membership,
        ),
        "onboarding_steps": _onboarding_steps(
            entitlements, plans_by_feature(request), allowed),
        "quick_actions": _quick_actions(organisation, entitlements, can_manage, allowed),
        "recent_audit": organisation.audit_logs.select_related("actor")[:10],
        "sports_services": _sports_services(
            organisation, summary["usage"], entitlements, plans_by_feature(request),
            allowed,
        ),
        "school": organisation.school,
        "can_manage": can_manage,
        "member_count": summary["usage"]["members"],
        "panel_key": panel_key,
        "panel": panel,
        "positions": POSITION_LABELS,
        "allowed_features": allowed,
        "can_write": can_write,
        "school_member": school_member,
        "back_url": (reverse("teacher_dashboard")
                     if (getattr(request.user, "role", "") or "").lower()
                     in ("teacher", "staff") else reverse("dashboard"))
                   if school_member else "",
    }
    return render(request, "edusport/workspace.html", context)


def _quick_actions(organisation, entitlements, can_manage, allowed=None):
    """Header actions — only what this user may actually do."""
    if not can_manage or not organisation.is_school_linked:
        return []
    actions = []
    for label, feature, panel_key in (
        ("+ Add team", "teams", "teams"),
        ("+ Plan a squad", "matches", "matchday"),
        ("+ Create competition", "competitions", "tournaments"),
    ):
        if (feature not in allowed) if allowed is not None else (not entitlements.can(feature)):
            continue
        actions.append({
            "label": label,
            "url": reverse("edusport:workspace") + f"?panel={panel_key}",
        })
    return actions


# =========================================================
# ORGANISATION SETTINGS & BRANDING
# =========================================================
@org_access(*ORG_ADMIN_ROLES, feature="branding")
def organisation_settings(request):
    organisation = request.edusport_org
    branding = _branding_for(organisation)
    settings_obj = _settings_for(organisation)

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "branding":
            before = {
                "display_name": branding.display_name,
                "primary_color": branding.primary_color,
                "secondary_color": branding.secondary_color,
                "accent_color": branding.accent_color,
            }
            branding.display_name = request.POST.get("display_name", "").strip()[:200]
            branding.primary_color = _colour(request.POST.get("primary_color"), branding.primary_color)
            branding.secondary_color = _colour(
                request.POST.get("secondary_color"), branding.secondary_color)
            branding.accent_color = _colour(request.POST.get("accent_color"), branding.accent_color)
            branding.signatory_name = request.POST.get("signatory_name", "").strip()[:120]
            branding.signatory_title = request.POST.get("signatory_title", "").strip()[:120]
            branding.contact_email = request.POST.get("contact_email", "").strip()[:254]
            branding.contact_phone = request.POST.get("contact_phone", "").strip()[:40]
            if request.FILES.get("logo"):
                branding.logo = request.FILES["logo"]
            if request.FILES.get("crest"):
                branding.crest = request.FILES["crest"]
            branding.save()
            record_audit(organisation, request.user, "branding.updated", target=branding,
                         request=request, detail={"before": before})
            messages.success(request, "Branding saved.")

        elif action == "profile":
            organisation.name = request.POST.get("name", organisation.name).strip()[:200] or organisation.name
            org_type = request.POST.get("org_type", organisation.org_type)
            if org_type in dict(SportsOrganisation.ORG_TYPES):
                organisation.org_type = org_type
            organisation.country = (request.POST.get("country", organisation.country) or "KE")[:2].upper()
            organisation.currency = (request.POST.get("currency", organisation.currency) or "KES")[:3].upper()
            organisation.time_zone = request.POST.get("time_zone", organisation.time_zone).strip()[:64] or organisation.time_zone
            organisation.locale = request.POST.get("locale", organisation.locale).strip()[:10] or organisation.locale
            organisation.email = request.POST.get("email", "").strip()[:254]
            organisation.phone = request.POST.get("phone", "").strip()[:40]
            organisation.website = request.POST.get("website", "").strip()[:200]
            organisation.address = request.POST.get("address", "").strip()[:255]
            organisation.save()
            record_audit(organisation, request.user, "organisation.updated", target=organisation,
                         request=request, detail={"name": organisation.name})
            messages.success(request, "Organisation profile saved.")

        elif action == "settings":
            settings_obj.default_sport = request.POST.get("default_sport", settings_obj.default_sport)[:20]
            settings_obj.enabled_sports = [
                sport[:20] for sport in request.POST.getlist("enabled_sports")
            ]
            settings_obj.registration_requires_approval = (
                request.POST.get("registration_requires_approval") == "on")
            settings_obj.public_portal_enabled = request.POST.get("public_portal_enabled") == "on"
            settings_obj.public_show_athletes = request.POST.get("public_show_athletes") == "on"
            settings_obj.allow_cross_organisation_competitions = (
                request.POST.get("allow_cross_organisation_competitions") == "on")
            prefix = request.POST.get("certificate_prefix", "").strip().upper()
            if prefix:
                settings_obj.certificate_prefix = prefix[:8]
            try:
                retention = int(request.POST.get("data_retention_months") or 0)
                settings_obj.data_retention_months = retention or None
            except ValueError:
                pass
            settings_obj.save()
            record_audit(organisation, request.user, "settings.updated", target=settings_obj,
                         request=request,
                         detail={"default_sport": settings_obj.default_sport,
                                 "public_portal_enabled": settings_obj.public_portal_enabled})
            messages.success(request, "Workspace settings saved.")

        else:
            messages.error(request, "Unknown action.")

        return redirect("edusport:settings")

    context = {
        "organisation": organisation,
        "branding": branding,
        "settings": settings_obj,
        "org_types": SportsOrganisation.ORG_TYPES,
        "sports": [("football", "Football"), ("athletics", "Athletics"),
                   ("basketball", "Basketball"), ("volleyball", "Volleyball"),
                   ("rugby", "Rugby"), ("handball", "Handball"), ("hockey", "Hockey"),
                   ("tennis", "Tennis"), ("swimming", "Swimming"), ("cricket", "Cricket"),
                   ("badminton", "Badminton")],
        "membership": request.edusport_membership,
    }
    return render(request, "edusport/settings.html", context)


# =========================================================
# MEMBERS & INVITATIONS
# =========================================================
@org_access(*ORG_ADMIN_ROLES, feature="members")
def members(request):
    organisation = request.edusport_org
    new_invitation = None

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "invite":
            email = request.POST.get("email", "").strip().lower()
            role = request.POST.get("role", "coach")
            if "@" not in email:
                messages.error(request, "Enter a valid email address.")
            elif role not in dict(SportsOrganisationMembership.ROLES):
                messages.error(request, "Choose a valid role.")
            elif SportsOrganisationMembership.objects.filter(
                    organisation=organisation, user__email__iexact=email, status="active").exists():
                messages.info(request, "That person is already a member.")
            else:
                invitation, token = create_invitation(
                    organisation=organisation, email=email, role=role,
                    invited_by=request.user, request=request,
                )
                new_invitation = {
                    "email": invitation.email,
                    "role": invitation.get_role_display(),
                    "url": request.build_absolute_uri(
                        reverse("edusport:accept_invite", args=[token])),
                    "expires_at": invitation.expires_at,
                }
                messages.success(request, f"Invitation ready for {invitation.email}.")

        elif action in ("suspend", "reactivate"):
            membership = get_object_or_404(
                SportsOrganisationMembership, pk=request.POST.get("membership_id"),
                organisation=organisation,
            )
            if membership.user_id == request.user.pk:
                messages.error(request, "You cannot change your own membership.")
            elif (membership.is_admin
                  and organisation.memberships.filter(status="active", role__in=ORG_ADMIN_ROLES).count() <= 1):
                messages.error(request, "The organisation needs at least one active administrator.")
            else:
                membership.status = "suspended" if action == "suspend" else "active"
                membership.save(update_fields=["status", "updated_at"])
                record_audit(organisation, request.user, f"membership.{action}",
                             target=membership, request=request)
                messages.success(request, f"{membership.user} marked {membership.get_status_display().lower()}.")

        elif action == "revoke_invitation":
            invitation = get_object_or_404(
                SportsOrganisationInvitation, pk=request.POST.get("invitation_id"),
                organisation=organisation, status="pending",
            )
            invitation.status = "revoked"
            invitation.save(update_fields=["status"])
            record_audit(organisation, request.user, "invitation.revoked",
                         target=invitation, request=request)
            messages.success(request, "Invitation revoked.")

        else:
            messages.error(request, "Unknown action.")

        if new_invitation is None:
            return redirect("edusport:members")

    context = {
        "organisation": organisation,
        "memberships": organisation.memberships.select_related("user").order_by("role", "user__username"),
        "invitations": organisation.invitations.filter(status="pending").order_by("-created_at"),
        "roles": SportsOrganisationMembership.ROLES,
        "new_invitation": new_invitation,
        "membership": request.edusport_membership,
    }
    return render(request, "edusport/members.html", context)


@login_required
def accept_invite(request, token):
    invitation = invitation_from_token(token)
    if invitation is None:
        messages.error(request, "This invitation link is invalid, used or expired.")
        return redirect("edusport:home")

    ok, message = accept_invitation(invitation, request.user, request=request)
    if not ok:
        messages.error(request, message)
        return redirect("edusport:home")

    set_current_organisation(request, invitation.organisation)
    messages.success(request, message)
    return redirect("edusport:workspace")


# =========================================================
# ORGANISATION SWITCHER
# =========================================================
@login_required
def switch_organisation(request):
    if request.method != "POST":
        return redirect("edusport:home")

    org_id = request.POST.get("organisation_id")
    membership = memberships_for(request.user).filter(organisation_id=org_id).first()
    if membership is not None:
        set_current_organisation(request, membership.organisation)
        return redirect("edusport:workspace")

    if is_platform_staff(request.user):
        organisation = SportsOrganisation.objects.filter(pk=org_id).first()
        if organisation is not None:
            set_current_organisation(request, organisation)
            return redirect("edusport:workspace")

    return access_denied(request, None, "membership")


@org_access(*ORG_ADMIN_ROLES)
def audit_log(request):
    organisation = request.edusport_org
    entries = organisation.audit_logs.select_related("actor")[:200]
    return render(request, "edusport/audit.html", {
        "organisation": organisation,
        "entries": entries,
        "membership": request.edusport_membership,
    })


# =========================================================
# CONTROL TOWER — PLATFORM ADMINISTRATION
# =========================================================
def _mrr(organisations):
    total = Decimal("0")
    for organisation in organisations:
        subscription = getattr(organisation, "subscription", None)
        if not subscription or not subscription.plan:
            continue
        if subscription.status not in ("active", "trialing"):
            continue
        if subscription.billing_cycle == "annual":
            total += (subscription.plan.annual_price or Decimal("0")) / 12
        else:
            total += subscription.plan.monthly_price or Decimal("0")
    return total.quantize(Decimal("0.01"))


@platform_staff_required
def platform_console(request):
    organisations = list(
        SportsOrganisation.objects
        .select_related("subscription__plan", "branding", "school_link__school")
        .order_by("-created_at")
    )
    query = request.GET.get("q", "").strip()
    org_type = request.GET.get("type", "").strip()

    filtered = organisations
    if query:
        needle = query.lower()
        filtered = [
            org for org in filtered
            if needle in org.name.lower() or needle in org.slug.lower()
            or (org.school and needle in org.school.name.lower())
        ]
    if org_type:
        filtered = [org for org in filtered if org.org_type == org_type]

    context = {
        "organisations": filtered,
        "totals": {
            "all": len(organisations),
            "active": sum(1 for o in organisations if o.status == "active"),
            "trial": sum(1 for o in organisations if o.status == "trial"),
            "suspended": sum(1 for o in organisations if o.status == "suspended"),
            "expired": sum(1 for o in organisations if o.status == "expired"),
            "schools": sum(1 for o in organisations if o.is_school_linked),
            "members": sum(
                o.memberships.filter(status="active").count() for o in organisations
            ),
            "mrr": _mrr(organisations),
        },
        "org_types": SportsOrganisation.ORG_TYPES,
        "query": query,
        "selected_type": org_type,
        "plans": OrganisationPlan.objects.filter(is_active=True),
    }
    return render(request, "edusport/platform.html", context)


@platform_staff_required
def platform_create(request):
    if request.method != "POST":
        return redirect("edusport:platform")

    name = request.POST.get("name", "").strip()
    org_type = request.POST.get("org_type", "club")
    if not name:
        messages.error(request, "Organisation name is required.")
        return redirect("edusport:platform")
    if org_type not in dict(SportsOrganisation.ORG_TYPES):
        org_type = "club"

    organisation = bootstrap_organisation(
        name=name, org_type=org_type, actor=request.user, request=request,
        country=(request.POST.get("country") or "KE")[:2].upper(),
        email=request.POST.get("email", "").strip()[:254],
        phone=request.POST.get("phone", "").strip()[:40],
    )
    messages.success(request, f"Organisation '{organisation.name}' created.")
    return redirect("edusport:platform_org", org_id=organisation.pk)


@platform_staff_required
def platform_org(request, org_id):
    organisation = get_object_or_404(
        SportsOrganisation.objects.select_related("subscription__plan", "branding"),
        pk=org_id,
    )
    link = SportsOrganisationSchoolLink.objects.select_related("school").filter(
        organisation=organisation).first()
    credentials = None
    keep_form = False  # validation failed: re-render with the message + typed values

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "set_status":
            new_status = request.POST.get("status")
            if new_status in dict(SportsOrganisation.STATUSES):
                before = organisation.status
                organisation.status = new_status
                organisation.save(update_fields=["status", "updated_at"])
                record_audit(organisation, request.user, "organisation.status_changed",
                             target=organisation, request=request,
                             detail={"before": before, "after": new_status})
                messages.success(request, f"Status set to {organisation.get_status_display()}.")
            else:
                messages.error(request, "Unknown status.")

        elif action == "set_plan":
            plan = OrganisationPlan.objects.filter(slug=request.POST.get("plan")).first()
            cycle = request.POST.get("billing_cycle", "monthly")
            if plan is None:
                messages.error(request, "Choose a valid EduSport plan.")
            else:
                activate_subscription(
                    organisation, plan, cycle, actor=request.user, request=request,
                    amount_paid=request.POST.get("amount_paid") or None,
                    reference=request.POST.get("payment_reference", ""),
                )
                messages.success(
                    request,
                    f"{plan.name} activated — the organisation's plan features "
                    "are unlocked immediately.")

        elif action in ("set_features", "reset_features"):
            entitlements = entitlements_for(organisation)
            overrides = {}
            if action == "set_features":
                posted = set(request.POST.getlist("feature"))
                for feature in FEATURES:
                    desired = feature in posted
                    if desired != (feature in entitlements.plan_features):
                        overrides[feature] = desired
            before = entitlements.overrides
            organisation.feature_overrides = overrides
            organisation.save(update_fields=["feature_overrides", "updated_at"])
            record_audit(
                organisation, request.user, "organisation.features_updated",
                target=organisation, request=request,
                detail={
                    "locked": sorted(feature for feature, on in overrides.items() if not on),
                    "unlocked": sorted(feature for feature, on in overrides.items() if on),
                    "before": len(before), "after": len(overrides),
                },
            )
            messages.success(
                request,
                "Feature switches reset to the plan." if action == "reset_features"
                else "Feature switches saved for this organisation.",
            )

        elif action in ("set_member_access", "reset_member_access"):
            membership = get_object_or_404(
                SportsOrganisationMembership, pk=request.POST.get("membership_id"),
                organisation=organisation,
            )
            if membership.user.is_superuser:
                messages.error(
                    request,
                    "Platform superusers always keep full access — their access "
                    "cannot be narrowed from a tenant console.",
                )
                return redirect("edusport:platform_org", org_id=organisation.pk)
            organisation_entitlements = entitlements_for(organisation)
            available = {f for f in FEATURES if organisation_entitlements.can(f)}
            before = sorted(
                key for key, value in (membership.feature_overrides or {}).items()
                if value is False
            )
            if action == "reset_member_access":
                membership.feature_overrides = {}
            else:
                posted = set(request.POST.getlist("feature"))
                membership.feature_overrides = {
                    feature: False for feature in available if feature not in posted
                }
            membership.save(update_fields=["feature_overrides", "updated_at"])
            record_audit(
                organisation, request.user, "membership.access_updated",
                target=membership, request=request,
                detail={
                    "user": membership.user.username,
                    "before": before,
                    "after": sorted(
                        key for key, value in membership.feature_overrides.items()
                        if value is False
                    ),
                },
            )
            messages.success(
                request,
                "Access reset to the organisation default." if action == "reset_member_access"
                else f"Access saved for {membership.user.get_full_name() or membership.user.username}.",
            )

        elif action == "extend_trial":
            subscription, _ = SportsOrganisationSubscription.objects.get_or_create(
                organisation=organisation,
            )
            subscription.status = "trialing"
            subscription.trial_ends_at = timezone.now() + timedelta(days=14)
            subscription.save(update_fields=["status", "trial_ends_at", "updated_at"])
            record_audit(organisation, request.user, "subscription.trial_extended",
                         target=subscription, request=request)
            messages.success(request, "Trial extended by 14 days.")

        elif action == "link_school":
            from results.models import School

            code = request.POST.get("school_code", "").strip()
            school = School.objects.filter(code__iexact=code).first() if code else None
            if school is None:
                messages.error(request, "No school matches that code. Set the school's code first.")
            elif SportsOrganisationSchoolLink.objects.filter(school=school).exists():
                messages.error(request, "That school is already linked to an EduSport organisation.")
            elif link is not None:
                messages.error(request, "This organisation is already linked to a school.")
            else:
                link = SportsOrganisationSchoolLink.objects.create(
                    school=school, organisation=organisation,
                )
                record_audit(organisation, request.user, "school.linked", target=link,
                             request=request, detail={"school": school.pk, "code": school.code})
                messages.success(request, f"Linked to {school.name}. The school activates with its own sidebar key.")

        elif action == "revoke_link":
            if link is not None:
                link.revoked_at = timezone.now()
                link.save(update_fields=["revoked_at", "updated_at"])
                record_audit(organisation, request.user, "school.link_revoked", target=link,
                             request=request)
                messages.success(request, "School link revoked.")
            else:
                messages.error(request, "There is no school link to revoke.")

        elif action == "create_admin":
            try:
                user, password, created, password_applied = create_org_admin(
                    organisation,
                    email=request.POST.get("email", ""),
                    full_name=request.POST.get("full_name", ""),
                    username=request.POST.get("username", ""),
                    password=request.POST.get("password", ""),
                    actor=request.user,
                    request=request,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
                keep_form = True
            else:
                credentials = {
                    "username": user.username,
                    "email": user.email,
                    "password": password,
                    "created": created,
                    "login_url": request.build_absolute_uri(reverse("login")),
                }
                if created:
                    messages.success(request, f"Login created for {user.username}.")
                elif password_applied:
                    messages.success(
                        request,
                        f"{user.email} already had an account — its password was set to "
                        "the one you typed and it now administers this tenant.",
                    )
                else:
                    messages.info(
                        request,
                        f"{user.email} already had an account — added as an organisation "
                        "administrator. Its password was left unchanged; use Reset "
                        "password if it is unknown.",
                    )

        elif action == "reset_admin_password":
            membership = get_object_or_404(
                SportsOrganisationMembership, pk=request.POST.get("membership_id"),
                organisation=organisation,
            )
            if membership.user.is_superuser:
                # A tenant console must never be able to lock the platform
                # owner out of their own account.
                messages.error(
                    request,
                    f"{membership.user.username} is a platform superuser. Reset its "
                    "password from its own account settings, not from a tenant "
                    "console, so the platform owner cannot be locked out.",
                )
                return redirect("edusport:platform_org", org_id=organisation.pk)
            temp = reset_org_admin_password(
                membership.user, organisation=organisation,
                actor=request.user, request=request,
            )
            credentials = {
                "username": membership.user.username,
                "email": membership.user.email,
                "password": temp,
                "created": False,
                "login_url": request.build_absolute_uri(reverse("login")),
            }
            messages.success(
                request,
                f"New password issued for {membership.user.username}.",
            )

        else:
            messages.error(request, "Unknown action.")

        if credentials is None and not keep_form:
            return redirect("edusport:platform_org", org_id=organisation.pk)
        # A brand-new password stays on screen — a flashed message is too easy
        # to miss, and it is the only time the password is readable.

    platform_entitlements = entitlements_for(organisation)
    feature_rows = [
        {
            "key": feature,
            "label": feature.replace("_", " ").title(),
            "enabled": platform_entitlements.can(feature),
            "in_plan": feature in platform_entitlements.plan_features,
            "override": platform_entitlements.overrides.get(feature),
        }
        for feature in FEATURES
    ]

    member_access_rows = []
    for membership in organisation.memberships.filter(status="active").select_related("user").order_by(
            "role", "user__first_name", "user__username"):
        denied = {
            key for key, value in (membership.feature_overrides or {}).items()
            if value is False
        }
        rows = [
            {"key": feature, "label": feature.replace("_", " ").title(),
             "in_plan": platform_entitlements.can(feature),
             "enabled": feature in platform_entitlements.features and feature not in denied}
            for feature in FEATURES
        ]
        member_access_rows.append({
            "membership": membership,
            "user": membership.user,
            "denied": sorted(denied),
            "allowed": sum(1 for row in rows if row["enabled"]),
            "rows": rows,
            "is_superuser": membership.user.is_superuser,
        })

    context = {
        "organisation": organisation,
        "branding": getattr(organisation, "branding", None),
        "subscription": getattr(organisation, "subscription", None),
        "link": link,
        "member_access_rows": member_access_rows,
        # Same pair the school sees in its sidebar (and the Tuition import).
        "school_entry_code": entry_code_for(link.school) if link is not None else "",
        "admins": organisation.memberships.filter(
            status="active", role__in=ORG_ADMIN_ROLES,
        ).select_related("user").order_by("user__first_name", "user__username"),
        "credentials": credentials,
        "entitlements": platform_entitlements,
        "feature_rows": feature_rows,
        "plans": OrganisationPlan.objects.filter(is_active=True),
        "statuses": SportsOrganisation.STATUSES,
        "audit": organisation.audit_logs.select_related("actor")[:30],
        "member_count": organisation.memberships.filter(status="active").count(),
        "usage": entitlements_for(organisation).usage(),
    }
    return render(request, "edusport/platform_org.html", context)


# =========================================================
# PUBLIC COMPETITION PORTAL (no login)
# =========================================================
def _public_org(slug):
    organisation = get_object_or_404(
        SportsOrganisation, slug=slug,
        status__in=("active", "trial"),
    )
    return organisation


def public_home(request, slug):
    """Login-free competition index for one organisation."""
    from modules.sports import competition
    from modules.sports.models import Tournament

    organisation = _public_org(slug)
    tournaments = (
        Tournament.objects.filter(organisation=organisation, published=True)
        .order_by("-start_date", "-created_at")
    )
    cards = []
    for tournament in tournaments:
        info = competition.summary(tournament)
        cards.append({
            "tournament": tournament,
            "info": info,
            "url": reverse("edusport:public_competition",
                           args=[organisation.slug, tournament.pk]),
            "leader": (competition.standings(tournament)[:3]
                       if tournament.format != "knockout" else []),
        })
    return render(request, "edusport/public/home.html", {
        "organisation": organisation,
        "cards": cards,
        "branding": getattr(organisation, "branding", None),
    })


def public_competition(request, slug, pk):
    """Published competition: table, bracket and approved results."""
    from modules.sports import competition
    from modules.sports.models import Tournament

    organisation = _public_org(slug)
    tournament = get_object_or_404(
        Tournament, pk=pk, organisation=organisation, published=True)
    info = competition.summary(tournament)
    tables = competition.group_tables(tournament) if tournament.format in (
        "groups", "groups_knockout") else []
    single_table = (
        competition.standings(tournament)
        if tournament.format in ("league", "league_double") else [])
    bracket = competition.bracket_rounds(tournament)
    fixtures = list(competition.fixtures(tournament).exclude(
        home_entry__isnull=True, away_entry__isnull=True)[:80])
    return render(request, "edusport/public/competition.html", {
        "organisation": organisation,
        "tournament": tournament,
        "info": info,
        "tables": tables,
        "single_table": single_table,
        "bracket": bracket,
        "fixtures": fixtures,
        "branding": getattr(organisation, "branding", None),
    })
