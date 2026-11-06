"""EduSport tenancy services — activation, entry codes, memberships, audit.

Security notes for the school activation flow:

* the signed-in user must already belong to the school they are activating;
* the entry code is stored as a Django password hash (never plain text) and is
  single-use — it is cleared the moment activation succeeds;
* failed attempts are counted per school link and lock the school out for
  :data:`SportsOrganisationSchoolLink.LOCKOUT_MINUTES` after
  :data:`SportsOrganisationSchoolLink.MAX_FAILED_ATTEMPTS` misses;
* unknown school codes and wrong ownership return the *same* message, so the
  form cannot be used to enumerate schools;
* every attempt (success or failure) writes an audit row.
"""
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

#: Unambiguous alphabet (no 0/O/1/I/l) for human-typed entry codes.
ENTRY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

GENERIC_FAILURE = (
    "That school code and EduSport entry code do not match. "
    "Check both codes and try again."
)

ADMIN_ROLES = ("admin",)


# =========================================================
# ENTRY CODES
# =========================================================
def generate_entry_code(prefix="ESP"):
    raw = "".join(secrets.choice(ENTRY_ALPHABET) for _ in range(12))
    return f"{prefix}-{raw[:4]}-{raw[4:8]}-{raw[8:12]}"


def issue_entry_code(link, *, days=30, actor=None, request=None):
    """Mint a new single-use entry code; returns the plain code ONCE."""
    if link.is_activated:
        raise ValueError("This school is already activated.")
    code = generate_entry_code()
    link.entry_code_hash = make_password(code)
    link.entry_code_hint = code[-4:]
    link.entry_code_expires_at = timezone.now() + timedelta(days=days)
    link.failed_attempts = 0
    link.last_failed_at = None
    link.revoked_at = None
    link.save(update_fields=[
        "entry_code_hash", "entry_code_hint", "entry_code_expires_at",
        "failed_attempts", "last_failed_at", "revoked_at", "updated_at",
    ])
    record_audit(
        link.organisation, actor, "school.entry_code_issued",
        target=link, request=request,
        detail={"hint": link.entry_code_hint, "expires_at": link.entry_code_expires_at.isoformat()},
    )
    return code


# =========================================================
# ORGANISATION BOOTSTRAP
# =========================================================
def default_subscription_defaults():
    today = timezone.localdate()
    plan = _starter_plan()
    return {
        "plan": plan,
        "status": "trialing",
        "trial_ends_at": timezone.now() + timedelta(days=(plan.trial_days if plan else 14)),
        "current_period_start": today,
    }


def _starter_plan():
    from .models import OrganisationPlan

    return OrganisationPlan.objects.filter(slug="starter").first()


def ensure_tenant_records(organisation, *, actor=None, request=None):
    """Branding, settings and a trial subscription — idempotent."""
    SportsOrganisationBranding.objects.get_or_create(
        organisation=organisation,
        defaults={"display_name": organisation.name, "contact_email": organisation.email,
                  "contact_phone": organisation.phone},
    )
    SportsOrganisationSettings.objects.get_or_create(organisation=organisation)
    SportsOrganisationSubscription.objects.get_or_create(
        organisation=organisation, defaults=default_subscription_defaults(),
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

    if not link.has_entry_code:
        record_audit(organisation, user, "school.activation_failed",
                     detail={"reason": "no_code"}, request=request)
        return False, (
            "EduSport activation is not open for this school yet. "
            "Ask the EduSport platform team for an entry code."
        ), None

    if link.entry_code_expired:
        record_audit(organisation, user, "school.activation_failed",
                     detail={"reason": "expired_code"}, request=request)
        return False, (
            "This entry code has expired. "
            "Ask the EduSport platform team to issue a new one."
        ), None

    if not check_password((entry_code or "").strip().upper(), link.entry_code_hash):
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
        # Single-use: the code cannot be replayed after success.
        link.entry_code_hash = ""
        link.entry_code_hint = ""
        link.entry_code_expires_at = None
        link.save(update_fields=[
            "activated_at", "activated_by", "failed_attempts", "last_failed_at",
            "entry_code_hash", "entry_code_hint", "entry_code_expires_at", "updated_at",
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
