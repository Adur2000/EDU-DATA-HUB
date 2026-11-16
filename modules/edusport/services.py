"""EduSport tenancy services — activation, memberships, audit.

Activation deliberately works exactly like the Tuition Room's "Import from
School" lookup: the school code plus the **same key shown in the School Admin
sidebar** (``School.import_secret``). One pair, one mental model, no
platform-issued code to chase.

Security notes for the school activation flow:

* the signed-in user must already belong to the school they are activating,
  so the key never grants access to another school;
* the key is compared in constant time (``hmac.compare_digest``);
* failed attempts are counted per school link and lock the school out for
  :data:`SportsOrganisationSchoolLink.LOCKOUT_MINUTES` after
  :data:`SportsOrganisationSchoolLink.MAX_FAILED_ATTEMPTS` misses;
* unknown school codes and wrong ownership return the *same* message, so the
  form cannot be used to enumerate schools;
* every attempt (success or failure) writes an audit row.
"""
import hmac
import re
import secrets
from datetime import timedelta

from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from .models import (
    SportsOrganisation,
    SportsOrganisationAuditLog,
    SportsOrganisationBranding,
    SportsOrganisationInvitation,
    SportsOrganisationMembership,
    SportsOrganisationSchoolLink,
    SportsOrganisationSettings,
    SportsOrganisationSubscription,
)

GENERIC_FAILURE = (
    "That school code and EduSport entry code do not match. "
    "Check both codes and try again."
)

ADMIN_ROLES = ("admin",)


# =========================================================
# ENTRY CODE (the school's sidebar key — same as Tuition import)
# =========================================================
def entry_code_for(school):
    """The EduSport entry code for a school.

    This is the exact key the School Admin sidebar shows next to the school
    code, and the same key the Tuition Room import lookup accepts. Minting is
    handled by ``School.ensure_import_secret`` so both flows stay in step.
    """
    return school.ensure_import_secret()


def _normalise_entry_code(value):
    """Forgiving paste handling: ignore spaces/dashes, ignore letter case."""
    return "".join((value or "").split()).replace("-", "").upper()


def entry_code_matches(school, submitted):
    """Constant-time comparison against the school's sidebar key."""
    expected = entry_code_for(school)
    return hmac.compare_digest(
        expected.encode("utf-8"), _normalise_entry_code(submitted).encode("utf-8"),
    )


# =========================================================
# ORGANISATION BOOTSTRAP
# =========================================================
#: Plan a new tenant trials on, by organisation type. A federation or league
#: cannot do its job on the Starter set — it has no athletes, competitions,
#: officials, transfers, certificates or public portal.
PLAN_FOR_ORG_TYPE = {
    "federation": "federation",
    "association": "federation",
    "league": "league",
    "tournament_organiser": "professional",
}


def default_subscription_defaults(org_type="club"):
    today = timezone.localdate()
    plan = _plan_for(org_type)
    return {
        "plan": plan,
        "status": "trialing",
        "trial_ends_at": timezone.now() + timedelta(days=(plan.trial_days if plan else 14)),
        "current_period_start": today,
    }


def _plan_for(org_type):
    from .models import OrganisationPlan

    slug = PLAN_FOR_ORG_TYPE.get(org_type or "", "starter")
    return (OrganisationPlan.objects.filter(slug=slug).first()
            or OrganisationPlan.objects.filter(slug="starter").first())


def activate_subscription(organisation, plan, billing_cycle="monthly", *,
                          actor=None, request=None, amount_paid=None, reference=""):
    """Activate or renew one EduSport plan and unlock its features immediately.

    The subscription is the single entitlements source, so writing it here is
    enough for the workspace, sidebar and API feature gates to open. A renewal
    of the same plan extends from the current period end; a plan change starts
    today. Every change is audited with the amount/reference supplied by the
    payment path.
    """
    from .models import OrganisationPlan

    if plan is None:
        raise ValueError("Choose an EduSport plan before activating.")
    if not isinstance(plan, OrganisationPlan):
        plan = OrganisationPlan.objects.filter(pk=getattr(plan, "pk", plan)).first()
    if plan is None:
        raise ValueError("That EduSport plan no longer exists.")

    cycle = "annual" if billing_cycle == "annual" else "monthly"
    days = 365 if cycle == "annual" else 30
    today = timezone.localdate()

    with transaction.atomic():
        subscription, _ = (
            SportsOrganisationSubscription.objects.select_for_update()
            .get_or_create(organisation=organisation)
        )
        before = {
            "plan": subscription.plan.slug if subscription.plan else "",
            "status": subscription.status,
            "end": subscription.current_period_end.isoformat()
            if subscription.current_period_end else "",
        }
        same_plan = subscription.plan_id == plan.pk
        period_start = (
            subscription.current_period_end
            if same_plan and subscription.current_period_end
            and subscription.current_period_end >= today
            else today
        )
        subscription.plan = plan
        subscription.billing_cycle = cycle
        subscription.status = "active"
        subscription.current_period_start = period_start
        subscription.current_period_end = period_start + timedelta(days=days)
        subscription.trial_ends_at = None
        subscription.cancelled_at = None
        subscription.save()

        if organisation.status in ("pending", "trial", "suspended", "expired"):
            organisation.status = "active"
            organisation.save(update_fields=["status", "updated_at"])

        record_audit(
            organisation, actor, "subscription.activated",
            target=subscription, request=request,
            detail={
                "before": before,
                "after": plan.slug,
                "cycle": cycle,
                "period_start": period_start.isoformat(),
                "period_end": subscription.current_period_end.isoformat(),
                "amount_paid": amount_paid if amount_paid is not None else "",
                "reference": reference or "",
            },
        )
    return subscription


def ensure_tenant_records(organisation, *, actor=None, request=None):
    """Branding, settings and a trial subscription — idempotent."""
    SportsOrganisationBranding.objects.get_or_create(
        organisation=organisation,
        defaults={"display_name": organisation.name, "contact_email": organisation.email,
                  "contact_phone": organisation.phone},
    )
    SportsOrganisationSettings.objects.get_or_create(organisation=organisation)
    SportsOrganisationSubscription.objects.get_or_create(
        organisation=organisation,
        defaults=default_subscription_defaults(organisation.org_type),
    )
    return organisation


def bootstrap_organisation(*, name, org_type="club", actor=None, country="KE",
                           currency="KES", time_zone="Africa/Nairobi", request=None,
                           email="", phone=""):
    """Create a standalone organisation with its admin membership."""
    org = SportsOrganisation.objects.create(
        name=name, org_type=org_type, status="trial", country=country,
        currency=currency, time_zone=time_zone, email=email, phone=phone,
        created_by=actor,
    )
    ensure_tenant_records(org, actor=actor, request=request)
    if actor is not None:
        ensure_membership(org, actor, "org_admin")
    record_audit(org, actor, "organisation.created",
                 detail={"org_type": org_type, "name": name}, request=request)
    return org


def ensure_membership(organisation, user, role="coach", *, request=None, actor=None):
    membership, created = SportsOrganisationMembership.objects.get_or_create(
        organisation=organisation, user=user,
        defaults={"role": role, "status": "active"},
    )
    if not created and membership.status != "active":
        membership.status = "active"
        membership.save(update_fields=["status", "updated_at"])
    if created:
        record_audit(organisation, actor or user, "membership.added",
                     target=membership, request=request, detail={"role": role})
    return membership


#: Unambiguous characters for temporary passwords shown once in the console.
TEMP_PASSWORD_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def _temp_password(length=14):
    from django.utils.crypto import get_random_string

    return get_random_string(length, TEMP_PASSWORD_ALPHABET)


def _username_for(email, requested=""):
    """The username the administrator will actually type at the login page.

    The Control Tower may choose it explicitly — that is the whole point: the
    account must sign in with exactly what was written on the screen, not a
    silently lower-cased variant of it.
    """
    from django.contrib.auth.validators import UnicodeUsernameValidator
    from django.core.exceptions import ValidationError

    candidate = (requested or "").strip()
    if not candidate:
        candidate = re.sub(r"[^A-Za-z0-9._-]", "", email.split("@")[0]) or "edusport"
    if len(candidate) < 3:
        raise ValueError("Use at least 3 characters for the username.")
    try:
        UnicodeUsernameValidator()(candidate)
    except ValidationError:
        raise ValueError(
            "Usernames may only contain letters, digits and @ . + - _ characters."
        )
    return candidate[:150]


def create_org_admin(organisation, *, email, full_name="", username="", password="",
                     actor=None, request=None):
    """Create (or reuse) a login that can administer one EduSport tenant.

    Returns ``(user, password | None, created, password_applied)``. The password
    is only ever returned to the caller once so the Control Tower can show it a
    single time; ``must_change_password`` forces a change at first sign-in.
    """
    from django.contrib.auth import get_user_model

    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 254:
        raise ValueError("Enter a valid email address.")

    supplied = (password or "").strip()
    if supplied and len(supplied) < 8:
        raise ValueError("Use at least 8 characters for the password.")

    User = get_user_model()
    existing = User.objects.filter(email__iexact=email).first()
    if existing is not None:
        # An account already has this email: do not mint a second one. If a
        # password was typed, apply it — silently ignoring it is what makes
        # "I set Otieno@2000 but login says invalid" happen.
        password_applied = False
        if supplied:
            existing.set_password(supplied)
            existing.must_change_password = True
            existing.save(update_fields=["password", "must_change_password"])
            password_applied = existing.check_password(supplied)
            if not password_applied:  # pragma: no cover - defensive
                raise ValueError("The password could not be set. Try a different one.")
            record_audit(organisation, actor, "admin.password_set", target=existing,
                         request=request, detail={"username": existing.username})
        ensure_membership(organisation, existing, "org_admin", request=request, actor=actor)
        record_audit(organisation, actor, "admin.login_linked", target=existing,
                     request=request, detail={"email": email})
        return existing, (supplied if password_applied else None), False, password_applied

    chosen = _username_for(email, username)
    clash = User.objects.filter(username__iexact=chosen).first()
    if clash is not None:
        raise ValueError(
            f"The username '{clash.username}' is already taken (email "
            f"{clash.email or 'none'}). Choose another one."
        )

    temp = supplied or _temp_password()
    first, _, last = (full_name or "").strip().partition(" ")
    school = organisation.school  # one lookup; None for standalone tenants

    user = User.objects.create_user(
        username=chosen,
        email=email,
        password=temp,
        first_name=first[:150],
        last_name=last.strip()[:150],
        role="admin" if school is not None else "staff",
        school=school,
        must_change_password=True,
    )
    if not user.check_password(temp):  # guard: never hand over a password that fails
        raise ValueError("The password could not be set. Try a different one.")
    ensure_membership(organisation, user, "org_admin", request=request, actor=actor)
    record_audit(organisation, actor, "admin.login_created", target=user,
                 request=request, detail={"email": email, "username": chosen})
    return user, temp, True, True


def reset_org_admin_password(user, *, organisation=None, actor=None, request=None):
    """Issue a fresh one-time password for an existing tenant administrator."""
    temp = _temp_password()
    user.set_password(temp)
    user.must_change_password = True
    user.save(update_fields=["password", "must_change_password"])
    if organisation is not None:
        record_audit(organisation, actor, "admin.password_reset", target=user,
                     request=request, detail={"username": user.username})
    return temp


def ensure_school_tenant(school):
    """Create (or repair) the EduSport organisation for one school.

    Safe to call for every school at any time: it only fills in what is
    missing and never issues an entry code, so creating the tenant does not
    open activation.
    """
    if school is None:
        return None
    if not getattr(school, "code", None):
        _assign_school_code(school)
    link = (
        SportsOrganisationSchoolLink.objects.select_related("organisation")
        .filter(school=school).first()
    )
    if link is not None:
        ensure_tenant_records(link.organisation)
        return link

    base = f"{slugify(school.name)[:60] or 'school'}-{school.pk}"
    slug, index = base, 2
    while SportsOrganisation.objects.filter(slug=slug).exists():
        slug = f"{base}-{index}"[:80]
        index += 1

    organisation = SportsOrganisation.objects.create(
        name=school.name,
        slug=slug,
        org_type="school",
        status="trial",
        email=getattr(school, "email", "") or "",
    )
    link = SportsOrganisationSchoolLink.objects.create(
        school=school, organisation=organisation,
    )
    ensure_tenant_records(organisation)
    return link


def _assign_school_code(school):
    """Give a school a stable ``SCHnnnn`` code when it has none.

    EduSport activation needs the code, and every school must be able to
    activate without a platform operator editing the row by hand.
    """
    from results.models import School

    highest = 0
    for code in School.objects.exclude(code__isnull=True).exclude(code="").values_list("code", flat=True):
        match = re.match(r"^SCH(\d{4,})$", (code or "").strip().upper())
        if match:
            highest = max(highest, int(match.group(1)))
    number = highest + 1
    while School.objects.filter(code=f"SCH{number:04d}").exists():
        number += 1
    candidate = f"SCH{number:04d}"
    School.objects.filter(pk=school.pk).update(code=candidate)
    school.code = candidate
    return candidate


def organisation_for_school(school):
    """The EduSport organisation linked to a school (or None)."""
    if school is None:
        return None
    link = (
        SportsOrganisationSchoolLink.objects.select_related("organisation")
        .filter(school=school).first()
    )
    return link.organisation if link else None


def backfill_engine_organisation(organisation, school):
    """Attach a school's existing Sports & Clubs rows to its EduSport org."""
    from modules.sports.models import (
        Certificate, Club, CoCurricularEvent, EquipmentItem, Facility, Match,
        SportTeam, Tournament,
    )

    updated = {}
    for model in (SportTeam, Club, Match, Tournament, Certificate,
                  EquipmentItem, Facility, CoCurricularEvent):
        count = model.objects.filter(school=school, organisation__isnull=True).update(
            organisation=organisation,
        )
        if count:
            updated[model.__name__] = count
    return updated


# =========================================================
# SCHOOL ACTIVATION
# =========================================================
def activate_school(*, user, school_code, entry_code, request=None):
    """Activate EduSport for the signed-in administrator's own school.

    Returns ``(ok: bool, message: str, link | None)``. Never raises for bad
    input — the caller renders the message.
    """
    from results.models import School

    code = (school_code or "").strip()
    school = School.objects.filter(code__iexact=code).first() if code else None

    # Ownership is checked BEFORE anything school-specific is revealed.
    if school is None or not getattr(user, "school_id", None) or user.school_id != school.pk:
        record_audit(None, user, "school.activation_failed",
                     detail={"reason": "ownership_or_unknown_school"}, request=request)
        return False, GENERIC_FAILURE, None

    if getattr(user, "role", "") not in ADMIN_ROLES and not user.is_superuser:
        record_audit(None, user, "school.activation_failed",
                     detail={"reason": "not_school_admin", "school": school.pk}, request=request)
        return False, "Only a school administrator can activate EduSport for this school.", None

    link = (
        SportsOrganisationSchoolLink.objects.select_related("organisation")
        .filter(school=school).first()
    )
    if link is None:
        record_audit(None, user, "school.activation_failed",
                     detail={"reason": "no_link", "school": school.pk}, request=request)
        return False, (
            "EduSport is not open for this school yet. "
            "Contact the EduSport platform team to have your workspace prepared."
        ), None

    organisation = link.organisation

    if link.is_revoked:
        record_audit(organisation, user, "school.activation_failed",
                     detail={"reason": "revoked"}, request=request)
        return False, (
            "EduSport access for this school has been revoked. "
            "Contact the EduSport platform team."
        ), None

    if link.is_activated:
        ensure_membership(organisation, user, "org_admin", request=request)
        record_audit(organisation, user, "school.activation_repeated",
                     target=link, request=request)
        return True, "EduSport is already active for this school.", link

    if link.is_locked:
        record_audit(organisation, user, "school.activation_locked",
                     target=link, request=request)
        return False, (
            "Too many incorrect entry codes. "
            f"Try again in {link.LOCKOUT_MINUTES} minutes."
        ), None

    if not entry_code_matches(school, entry_code):
        link.failed_attempts += 1
        link.last_failed_at = timezone.now()
        link.save(update_fields=["failed_attempts", "last_failed_at", "updated_at"])
        record_audit(organisation, user, "school.activation_failed",
                     target=link, request=request,
                     detail={"reason": "bad_code", "attempts": link.failed_attempts})
        remaining = max(0, link.MAX_FAILED_ATTEMPTS - link.failed_attempts)
        if remaining == 0:
            return False, (
                "Too many incorrect entry codes. "
                f"Try again in {link.LOCKOUT_MINUTES} minutes."
            ), None
        return False, (
            f"That entry code is not correct. {remaining} attempt"
            f"{'' if remaining == 1 else 's'} left before a temporary lock."
        ), None

    with transaction.atomic():
        link.activated_at = timezone.now()
        link.activated_by = user
        link.failed_attempts = 0
        link.last_failed_at = None
        link.save(update_fields=[
            "activated_at", "activated_by", "failed_attempts", "last_failed_at",
            "updated_at",
        ])
        if organisation.status == "pending":
            organisation.status = "trial"
            organisation.save(update_fields=["status", "updated_at"])
        ensure_tenant_records(organisation, actor=user, request=request)
        ensure_membership(organisation, user, "org_admin", request=request)
        backfill_engine_organisation(organisation, school)

    record_audit(organisation, user, "school.activated", target=link, request=request,
                 detail={"school_id": school.pk, "school_name": school.name})
    return True, "EduSport is now active for your school. Welcome to your workspace.", link


# =========================================================
# INVITATIONS
# =========================================================
def create_invitation(*, organisation, email, role, invited_by, request=None):
    """Create (or replace) a pending invitation; returns (invitation, raw token)."""
    email = (email or "").strip().lower()
    SportsOrganisationInvitation.objects.filter(
        organisation=organisation, email=email, status="pending",
    ).update(status="revoked")

    token = secrets.token_urlsafe(32)
    invitation = SportsOrganisationInvitation.objects.create(
        organisation=organisation, email=email, role=role,
        token_hash=make_password(token), token_hint=token[-6:],
        expires_at=timezone.now() + timedelta(days=SportsOrganisationInvitation.DEFAULT_VALID_DAYS),
        invited_by=invited_by,
    )
    record_audit(organisation, invited_by, "invitation.created",
                 target=invitation, request=request, detail={"email": email, "role": role})
    return invitation, token


def invitation_from_token(token):
    """Resolve a raw invitation token by its non-sensitive hint, then verify."""
    token = (token or "").strip()
    if len(token) < 8:
        return None
    candidates = SportsOrganisationInvitation.objects.select_related("organisation").filter(
        token_hint=token[-6:], status="pending",
    )
    for invitation in candidates:
        if check_password(token, invitation.token_hash):
            return invitation
    return None


def accept_invitation(invitation, user, *, request=None):
    """Join the organisation; returns (ok, message)."""
    if invitation.is_expired:
        return False, "This invitation has expired. Ask the organisation administrator for a new one."
    if (user.email or "").strip().lower() != invitation.email:
        return False, (
            "This invitation was sent to a different email address. "
            "Sign in with the invited address to accept it."
        )
    with transaction.atomic():
        invitation.status = "accepted"
        invitation.accepted_at = timezone.now()
        invitation.accepted_user = user
        invitation.save(update_fields=["status", "accepted_at", "accepted_user"])
        ensure_membership(invitation.organisation, user, invitation.role,
                          actor=invitation.invited_by, request=request)
    record_audit(invitation.organisation, user, "invitation.accepted",
                 target=invitation, request=request)
    return True, f"You joined {invitation.organisation.name}."


# =========================================================
# AUDIT
# =========================================================
def record_audit(organisation, actor, action, *, target=None, detail=None, request=None):
    """Write an immutable audit row (never raises into the request path)."""
    ip = None
    if request is not None:
        ip = (request.META.get("REMOTE_ADDR") or "").strip() or None
    payload = {}
    for key, value in (detail or {}).items():
        payload[str(key)] = value if isinstance(value, (int, float, bool)) else str(value)[:200]
    try:
        return SportsOrganisationAuditLog.objects.create(
            organisation=organisation,
            actor=actor if getattr(actor, "is_authenticated", False) else None,
            action=action,
            target_type=type(target).__name__ if target is not None else "",
            target_id=str(getattr(target, "pk", "")) if target is not None else "",
            detail=payload,
            ip_address=ip,
        )
    except Exception:  # pragma: no cover - audit must never break a request
        return None


# =========================================================
# SESSION (organisation switcher)
# =========================================================
SESSION_KEY = "edusport_organisation"


def remember_organisation(request, organisation):
    request.session[SESSION_KEY] = organisation.pk


def forget_organisation(request):
    request.session.pop(SESSION_KEY, None)
