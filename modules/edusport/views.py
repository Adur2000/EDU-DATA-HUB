"""EduSport workspace + Control Tower tenancy views."""
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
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
    bootstrap_organisation,
    create_invitation,
    invitation_from_token,
    issue_entry_code,
    record_audit,
)

HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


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
        "is_school_admin": getattr(user, "role", "") == "admin" or user.is_superuser,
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
        "membership": request.edusport_membership,
        "subscription": summary["subscription"],
        "plan": summary["plan"],
        "is_live": summary["is_live"],
        "usage": summary["usage"],
        "limit_rows": summary["rows"],
        "feature_rows": feature_rows,
        "recent_audit": organisation.audit_logs.select_related("actor")[:10],
        "school": organisation.school,
        "can_manage": can_manage_organisation(
            request.user, organisation, request.edusport_membership,
        ),
        "member_count": summary["usage"]["members"],
    }
    return render(request, "edusport/workspace.html", context)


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
    entry_code = None

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "issue_code":
            if link is None:
                messages.error(request, "Link a school before issuing an entry code.")
            elif link.is_activated:
                messages.info(request, "This school has already activated EduSport.")
            else:
                entry_code = issue_entry_code(link, actor=request.user, request=request)
                messages.success(request, "New entry code generated — copy it now, it is shown once.")

        elif action == "set_status":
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
            subscription, _ = SportsOrganisationSubscription.objects.get_or_create(
                organisation=organisation,
            )
            before = subscription.plan.slug if subscription.plan else ""
            subscription.plan = plan
            subscription.billing_cycle = cycle if cycle in ("monthly", "annual") else "monthly"
            subscription.status = "active"
            subscription.current_period_start = timezone.localdate()
            subscription.current_period_end = timezone.localdate() + timedelta(
                days=365 if subscription.billing_cycle == "annual" else 30)
            subscription.trial_ends_at = None
            subscription.save()
            record_audit(organisation, request.user, "subscription.plan_changed",
                         target=subscription, request=request,
                         detail={"before": before, "after": plan.slug if plan else "none",
                                 "cycle": subscription.billing_cycle})
            messages.success(request, "Plan updated.")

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
                messages.success(request, f"Linked to {school.name}. Generate an entry code next.")

        elif action == "revoke_link":
            if link is not None:
                link.revoked_at = timezone.now()
                link.entry_code_hash = ""
                link.entry_code_hint = ""
                link.entry_code_expires_at = None
                link.save(update_fields=["revoked_at", "entry_code_hash", "entry_code_hint",
                                         "entry_code_expires_at", "updated_at"])
                record_audit(organisation, request.user, "school.link_revoked", target=link,
                             request=request)
                messages.success(request, "School link revoked.")
            else:
                messages.error(request, "There is no school link to revoke.")

        else:
            messages.error(request, "Unknown action.")

        if action != "issue_code":
            return redirect("edusport:platform_org", org_id=organisation.pk)

    context = {
        "organisation": organisation,
        "branding": getattr(organisation, "branding", None),
        "subscription": getattr(organisation, "subscription", None),
        "link": link,
        "entry_code": entry_code,
        "plans": OrganisationPlan.objects.filter(is_active=True),
        "statuses": SportsOrganisation.STATUSES,
        "audit": organisation.audit_logs.select_related("actor")[:30],
        "member_count": organisation.memberships.filter(status="active").count(),
        "usage": entitlements_for(organisation).usage(),
    }
    return render(request, "edusport/platform_org.html", context)
