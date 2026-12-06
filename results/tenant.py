"""The single active-school resolver for the whole platform.

Every view, API, export, download and job that needs to know "which school is
this request for?" asks this module. The historical helpers
(``get_school``, ``_user_school``, ``resolve_school``, direct ``user.school``
reads) delegate here, so standalone behaviour is unchanged while a group
member's chosen school becomes a first-class, server-validated context.

Design rules (Gate 2, spec §5.2–5.3):

* The chosen school lives in the session and is **never** trusted from the
  browser (no GET/POST/URL school id for group members).
* It is re-validated on **every request**: membership active, organisation
  active and enabled, school attached to that organisation, school inside the
  member's scope.
* Switching is a POST with CSRF and rotates the session key.
* A group context is **read-only in Release 1**; write helpers refuse it.
"""
import contextvars
from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404

#: The request currently being served, bound by the middleware so the legacy
#: ``get_school(user)`` helpers can see a switched group context without every
#: call site changing signature.
_CURRENT_REQUEST = contextvars.ContextVar("tenant_request", default=None)

#: Session key holding the chosen school id (validated on every request).
SESSION_SCHOOL_KEY = "school_context_id"

#: Group POSTs used for the group UI itself (they enforce their own rules).
_GROUP_SELF_SERVICE_PREFIXES = ("/group/", "/logout/", "/login/",
                                "/password", "/change-password")


def bind_request(request):
    return _CURRENT_REQUEST.set(request)


def reset_request(token):
    try:
        _CURRENT_REQUEST.reset(token)
    except (ValueError, RuntimeError):
        pass


#: Real, mounted finance writes (URL names enumerated from results/urls.py
#: and modules/erp/urls.py). A name here is authoritative: it cannot be
#: shadowed by a GET page that happens to share a path prefix.
FINANCE_WRITE_URL_NAMES = frozenset({
    "add_expense", "delete_expense", "add_bank_account",
    "add_cashbook_entry", "add_budget", "approve_budget",
    "add_asset", "edit_asset", "delete_asset", "assign_asset",
    "return_asset", "add_maintenance", "complete_maintenance",
    "depreciation_calculate", "depreciation_delete",
    "add_fee", "generate_invoice", "fee_structure", "payment_methods",
    "tuition_finance",
})

#: Real, mounted HR / payroll writes.
HR_WRITE_URL_NAMES = frozenset({
    "hr_set_payroll_number", "hr_exit_add", "hr_exit_approve",
    "hr_exit_complete", "hr_review_add", "hr_review_edit",
    "hr_review_delete", "add_contract", "add_leave_request",
    "approve_leave", "reject_leave", "generate_payroll",
    "hr_payroll_calculate", "mark_payroll_paid", "statutory_rule_save",
    "payroll_run_create", "payroll_run_edit", "payroll_run_delete",
    "payroll_run_close", "hr_payroll_finalise", "salary_advance_add",
    "salary_advance_decide", "department_add", "department_delete",
    "biometric_import", "hr_feedback_settings", "hr_feedback_update",
    "add_teacher", "edit_teacher", "delete_teacher",
    "edit_staff", "delete_staff",
    "update_teacher_permissions", "bulk_update_teacher_permissions",
    "bulk_update_staff_permissions",
})

#: Real, mounted store writes (school store + the ERP store desk).
STORE_WRITE_URL_NAMES = frozenset({
    "add_store_item", "edit_store_item", "delete_store_item",
    "store_adjustment", "store_stock_issues",
    "supplier_add", "supplier_edit", "supplier_delete",
    "po_add", "po_approve", "po_receive", "po_cancel", "po_item_add",
    "alert_acknowledge", "alert_resolve",
})

#: Real, mounted kitchen / catering writes.
CATERING_WRITE_URL_NAMES = frozenset({
    "kitchen_requisition_new", "kitchen_requisition_approve",
    "kitchen_requisition_changes", "kitchen_requisition_reject",
    "kitchen_requisition_issue", "kitchen_requisition_close",
    "kitchen_requisition_purchase", "kitchen_approvers_set",
    "kitchen_meals_log", "kitchen_menu_plan", "kitchen_recipe_add",
    "kitchen_waste_add", "kitchen_budget_set",
})

_WRITE_CAPABILITY_BY_URL_NAME = None


def write_capability_by_url_name():
    """URL name -> capability. Checked before the prefix table so the map
    covers what is actually mounted; the prefix table remains the safety net
    for endpoints added later, and anything unclassified needs write_school.
    Built lazily because the capability constants are defined below this
    table in the module.
    """
    global _WRITE_CAPABILITY_BY_URL_NAME
    if _WRITE_CAPABILITY_BY_URL_NAME is None:
        _WRITE_CAPABILITY_BY_URL_NAME = {
            **{name: CAP_MANAGE_FINANCE for name in FINANCE_WRITE_URL_NAMES},
            **{name: CAP_MANAGE_HR for name in HR_WRITE_URL_NAMES},
            **{name: CAP_MANAGE_STORE for name in STORE_WRITE_URL_NAMES},
            **{name: CAP_MANAGE_CATERING for name in CATERING_WRITE_URL_NAMES},
        }
    return _WRITE_CAPABILITY_BY_URL_NAME


def required_write_capability(path, url_name=None):
    """Capability a group member needs to POST to ``path``.

    ``url_name`` (resolved from the mounted URLconf) is the precise signal;
    the path-prefix table is only the fallback.
    """
    capability = write_capability_by_url_name().get(url_name or "")
    if capability:
        return capability
    path = path or ""
    for prefixes, capability in MODULE_WRITE_CAPABILITIES:
        if path.startswith(prefixes):
            return capability
    return CAP_WRITE_SCHOOL


def is_group_self_service(path):
    return (path or "").startswith(_GROUP_SELF_SERVICE_PREFIXES)

MODE_STANDALONE = "standalone"
MODE_GROUP = "group"

CAP_VIEW_GROUP = "view_group"
CAP_SWITCH_SCHOOL = "switch_school"
CAP_VIEW_SCHOOL = "view_school"
CAP_WRITE_SCHOOL = "write_school"
CAP_VIEW_FINANCE = "view_finance"
CAP_MANAGE_FINANCE = "manage_finance"
CAP_VIEW_HR = "view_hr"
CAP_MANAGE_HR = "manage_hr"
CAP_MANAGE_MEMBERS = "manage_members"
CAP_APPROVE = "approve"
CAP_VIEW_AUDIT = "view_audit"
# Release 3: the remaining school dashboards, extended to the group.
CAP_VIEW_ACADEMICS = "view_academics"
CAP_VIEW_STORE = "view_store"
CAP_MANAGE_STORE = "manage_store"
CAP_VIEW_CATERING = "view_catering"
CAP_MANAGE_CATERING = "manage_catering"
#: Push group templates to schools (Director / CEO only, spec §9).
CAP_PUSH_TEMPLATES = "push_templates"

ALL_CAPABILITIES = (
    CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL, CAP_WRITE_SCHOOL,
    CAP_VIEW_FINANCE, CAP_MANAGE_FINANCE, CAP_VIEW_HR, CAP_MANAGE_HR,
    CAP_MANAGE_MEMBERS, CAP_APPROVE, CAP_VIEW_AUDIT, CAP_VIEW_ACADEMICS,
    CAP_VIEW_STORE, CAP_MANAGE_STORE, CAP_VIEW_CATERING, CAP_MANAGE_CATERING,
    CAP_PUSH_TEMPLATES,
)

#: Drawn from existing, school-scoped infrastructure only (spec §8.1).
ROLE_CAPABILITIES = {
    # Appointed by the CEO only; full administrative authority over existing
    # school operations, but no power to add/remove schools or change
    # ownership (those stay Control Tower actions).
    "director": frozenset(ALL_CAPABILITIES),
    # Finance/HR manage members *within their delegated scope* only: every
    # target they may touch must hold a subset of their own capabilities.
    "finance": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                          CAP_VIEW_FINANCE, CAP_MANAGE_FINANCE, CAP_APPROVE,
                          CAP_MANAGE_MEMBERS, CAP_VIEW_ACADEMICS}),
    "hr": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                     CAP_VIEW_HR, CAP_MANAGE_HR, CAP_APPROVE,
                     CAP_MANAGE_MEMBERS, CAP_VIEW_ACADEMICS}),
    "registrar": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                            CAP_VIEW_ACADEMICS}),
    # Release 3 presets: the store and kitchen consoles, extended to the group.
    "store": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                        CAP_VIEW_STORE, CAP_MANAGE_STORE}),
    "catering": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                           CAP_VIEW_CATERING, CAP_MANAGE_CATERING}),
    # "Full delegated admin" is a preset the Director MAY grant, never the
    # default for finance or HR.
    "school_admin": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL,
                               CAP_WRITE_SCHOOL, CAP_VIEW_FINANCE,
                               CAP_MANAGE_FINANCE, CAP_VIEW_HR, CAP_MANAGE_HR,
                               CAP_APPROVE, CAP_VIEW_AUDIT, CAP_VIEW_ACADEMICS,
                               CAP_VIEW_STORE, CAP_MANAGE_STORE,
                               CAP_VIEW_CATERING, CAP_MANAGE_CATERING}),
    "custom": frozenset(),  # filled from membership.custom_capabilities
    "member": frozenset({CAP_VIEW_GROUP, CAP_SWITCH_SCHOOL, CAP_VIEW_SCHOOL}),
}

#: Prefixes whose writes need a module capability rather than full admin.
#: Mirrors the mounted URLconf: /accounting/ (the ledger/cashbook writes),
#: /assets/ (asset register), /modules/erp/store/ and /modules/erp/kitchen/.
MODULE_WRITE_CAPABILITIES = (
    (("/hr/", "/payroll", "/contracts/", "/leave/", "/staff/",
      "/teachers/", "/teacher-attendance/", "/update-teacher-permissions/",
      "/bulk-update-staff-permissions/", "/school-admin/teachers/",
      "/school-admin/staff/"), CAP_MANAGE_HR),
    (("/accountant/", "/accounting/", "/assets/", "/maintenance/",
      "/fees/", "/fee/", "/invoices/", "/invoice/", "/payments/",
      "/payment/", "/expenses/", "/budgets/", "/finance/", "/ledger/",
      "/add-fee/", "/generate-invoice/", "/fee-structure/",
      "/export-finance", "/tuition/finance/",
      "/modules/erp/depreciation/"), CAP_MANAGE_FINANCE),
    (("/store/", "/modules/erp/store/", "/modules/erp/suppliers/",
      "/modules/erp/purchase-orders/", "/modules/erp/stock-alerts/"),
     CAP_MANAGE_STORE),
    (("/kitchen", "/catering/", "/erp/kitchen", "/modules/erp/kitchen/",
      "/modules/erp/chef/"), CAP_MANAGE_CATERING),
)

#: Roles that may never be granted by anyone except the CEO.
CEO_ONLY_ROLES = frozenset({"director"})


def capabilities_for(membership):
    """The effective capability bundle of a membership (custom validated)."""
    if membership is None:
        return frozenset()
    if membership.role == "custom":
        return frozenset(
            cap for cap in (membership.custom_capabilities or [])
            if cap in ALL_CAPABILITIES
        )
    return ROLE_CAPABILITIES.get(membership.role, frozenset())


def has_capability(membership, capability):
    return capability in capabilities_for(membership)


def assignable_roles(actor_membership, *, is_ceo=False):
    """Roles this actor may assign: never more than they hold (spec §8.1)."""
    if is_ceo:
        return [role for role, _ in _role_choices()]
    if not has_capability(actor_membership, CAP_MANAGE_MEMBERS):
        return []
    own = capabilities_for(actor_membership)
    allowed = []
    for role, _label in _role_choices():
        if role in CEO_ONLY_ROLES or role == "custom":
            continue
        caps = ROLE_CAPABILITIES.get(role, frozenset())
        if caps and caps <= own:
            allowed.append(role)
    return allowed


def _role_choices():
    from .models import OrganisationMembership

    return OrganisationMembership.ROLES


def can_assign_role(actor_membership, target_role, *, is_ceo=False):
    if target_role in CEO_ONLY_ROLES:
        return bool(is_ceo)
    if is_ceo:
        return target_role in dict(_role_choices())
    return target_role in assignable_roles(actor_membership)


def can_grant_capabilities(actor_membership, capabilities, *, is_ceo=False):
    """A custom bundle can never exceed the granter's own capabilities."""
    if is_ceo:
        return True
    if not has_capability(actor_membership, CAP_MANAGE_MEMBERS):
        return False
    wanted = set(capabilities or [])
    return wanted <= set(capabilities_for(actor_membership))


def can_manage_membership(actor_membership, target_membership, *, is_ceo=False):
    """Guard for editing/suspending/revoking one member.

    * never your own role (no self-escalation),
    * a Group Director is appointed and changed only by the CEO,
    * nobody can edit a member who holds capabilities they lack.
    """
    if target_membership is None:
        return False
    if is_ceo:
        return True
    if actor_membership is None or actor_membership.pk == target_membership.pk:
        return False
    if not has_capability(actor_membership, CAP_MANAGE_MEMBERS):
        return False
    if target_membership.role in CEO_ONLY_ROLES:
        return False
    return capabilities_for(target_membership) <= capabilities_for(actor_membership)


# ---------------------------------------------------------------- resolution
def resolve_user_school(
    user,
    *,
    include_profile_links=True,
    include_student=True,
    superuser_none=True,
    superuser_fallback=False,
):
    """Resolve a user's *home* school from the database (no session).

    The keyword flags exist **only** so the pre-existing helpers can delegate
    while keeping their exact historical semantics. New code must call
    :func:`active_school` / :func:`acting_context` instead.
    """
    from .models import School

    if user is None or not getattr(user, "is_authenticated", False):
        return None

    if superuser_none and getattr(user, "is_superuser", False):
        return None

    # A validated group context wins: the legacy per-view helpers then read
    # the school the member switched to, without any call site changing.
    request = _CURRENT_REQUEST.get()
    if request is not None and getattr(request, "user", None) is user:
        cached = getattr(request, "_legacy_group_school", _UNSET)
        if cached is not _UNSET:
            if cached is not None:
                return cached
        else:
            membership = _active_membership(user)
            school = None
            if membership is not None:
                school_id = _session_school_id(request)
                if school_id:
                    school = _validated_group_school(membership, school_id)
            request._legacy_group_school = school
            if school is not None:
                return school

    if include_profile_links:
        # 1. School admin profile
        admin_profile = getattr(user, "schooladmin", None)
        if admin_profile is not None:
            return admin_profile.school

        # 2. Teacher profile
        teacher = getattr(user, "teacher", None)
        if teacher is not None:
            return teacher.school

        # 3. Student profile
        if include_student:
            student = getattr(user, "student_profile", None)
            if student is not None:
                return student.school

    # 4. Direct FK (staff accounts, legacy rows, tuition tenants)
    school = getattr(user, "school", None)
    if school is not None:
        return school

    if superuser_fallback and getattr(user, "is_superuser", False):
        return School.objects.order_by("pk").first()

    return None


def school_users(school, *, active_only=True):
    """Accounts belonging to ``school``, following every profile link.

    ``User.school`` is not the only link: a school admin's school can live on
    ``SchoolAdmin``, a teacher's on ``Teacher`` and a student's on ``Student``.
    Picker querysets built from the raw FK silently dropped those accounts.
    """
    from django.contrib.auth import get_user_model

    if school is None:
        return get_user_model().objects.none()
    users = get_user_model().objects.filter(
        Q(school=school)
        | Q(schooladmin__school=school)
        | Q(teacher__school=school)
        | Q(student_profile__school=school)
    ).distinct()
    if active_only:
        users = users.filter(is_active=True)
    return users


def user_school_only(user):
    """``user.school`` and nothing else (health / ERP / messaging semantics)."""
    return resolve_user_school(
        user, include_profile_links=False, superuser_none=False)


def is_control_tower(user):
    """Control Tower operators (platform staff)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return bool(
        getattr(user, "is_superuser", False)
        or getattr(user, "role", None) in ("ceo", "super_admin")
    )


# ------------------------------------------------------------------ context
@dataclass(frozen=True)
class ActingContext:
    """What the current request may do, resolved server-side."""

    mode: str = MODE_STANDALONE
    school: object = None
    organisation: object = None
    membership: object = None
    role: str = ""
    capabilities: frozenset = field(default_factory=frozenset)

    @property
    def is_group(self):
        return self.mode == MODE_GROUP

    @property
    def organisation_id(self):
        return getattr(self.organisation, "pk", None)

    @property
    def is_read_only(self):
        """Group contexts are read-only in Release 1."""
        return self.is_group

    def allows(self, capability):
        return capability in self.capabilities

    # Template-friendly capability flags (Django templates cannot pass args).
    @property
    def can_write(self):
        return CAP_WRITE_SCHOOL in self.capabilities

    @property
    def can_view_hr(self):
        return CAP_VIEW_HR in self.capabilities

    @property
    def can_view_finance(self):
        return CAP_VIEW_FINANCE in self.capabilities

    @property
    def can_manage_members(self):
        return CAP_MANAGE_MEMBERS in self.capabilities

    @property
    def can_approve(self):
        return CAP_APPROVE in self.capabilities

    @property
    def can_view_audit(self):
        return CAP_VIEW_AUDIT in self.capabilities

    @property
    def can_view_academics(self):
        return CAP_VIEW_ACADEMICS in self.capabilities

    @property
    def can_view_store(self):
        return CAP_VIEW_STORE in self.capabilities

    @property
    def can_manage_store(self):
        return CAP_MANAGE_STORE in self.capabilities

    @property
    def can_view_catering(self):
        return CAP_VIEW_CATERING in self.capabilities

    @property
    def can_manage_catering(self):
        return CAP_MANAGE_CATERING in self.capabilities

    @property
    def can_push_templates(self):
        return CAP_PUSH_TEMPLATES in self.capabilities

    @property
    def can_view_board_pack(self):
        """The board pack is a finance/governance document."""
        return bool(self.allows(CAP_VIEW_FINANCE)
                    or self.allows(CAP_MANAGE_MEMBERS))


def _active_membership(user):
    """The user's active membership in an active, enabled organisation."""
    from .models import OrganisationMembership

    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return (
        OrganisationMembership.objects
        .filter(
            user=user,
            status="active",
            organisation__status="active",
            organisation__group_features_enabled=True,
        )
        .select_related("organisation")
        .order_by("id")
        .first()
    )


def membership_school_ids(membership):
    if membership is None:
        return set()
    return membership.school_ids()


def can_act_in_school(user, school, *, membership=None):
    """True only when ``school`` is inside the member's validated scope."""
    if school is None:
        return False
    membership = membership or _active_membership(user)
    if membership is None:
        # Standalone path: the person's own school.
        own = resolve_user_school(user)
        return own is not None and own.pk == school.pk
    return (
        school.organisation_id == membership.organisation_id
        and school.pk in membership_school_ids(membership)
    )


def _context_from_membership(membership, school):
    return ActingContext(
        mode=MODE_GROUP,
        school=school,
        organisation=membership.organisation,
        membership=membership,
        role=membership.role,
        capabilities=capabilities_for(membership),
    )


def acting_context(request):
    """Resolve (and memoise) the request's acting context.

    Order: validated session school (group), then the user's home school
    (standalone). A session school that no longer validates is cleared.
    """
    cached = getattr(request, "_acting_context", None)
    if cached is not None:
        return cached

    user = getattr(request, "user", None)
    ctx = ActingContext()

    if user is not None and getattr(user, "is_authenticated", False):
        membership = _active_membership(user)
        requested_id = _session_school_id(request)

        if membership is not None:
            school = None
            if requested_id:
                school = _validated_group_school(membership, requested_id)
                if school is None:
                    _clear_session_school(request)
                    _warn(request, "Your school selection is no longer "
                                  "available. You have been returned to the "
                                  "group overview.")
            if school is not None:
                ctx = _context_from_membership(membership, school)
            else:
                ctx = ActingContext(
                    mode=MODE_GROUP,
                    organisation=membership.organisation,
                    membership=membership,
                    role=membership.role,
                    capabilities=capabilities_for(membership),
                )
        else:
            # No group membership: standalone. Ignore/drop any stale key so a
            # revoked member can never keep a switched context.
            if requested_id:
                _clear_session_school(request)
            ctx = ActingContext(mode=MODE_STANDALONE,
                                school=resolve_user_school(user))

    request._acting_context = ctx
    return ctx


def active_school(request):
    """The one function every school-scoped path should ask for a school."""
    cached = getattr(request, "_active_school", _UNSET)
    if cached is not _UNSET:
        return cached
    school = acting_context(request).school
    request._active_school = school
    return school


_UNSET = object()


def _session_school_id(request):
    session = getattr(request, "session", None)
    if session is None:
        return None
    try:
        return session.get(SESSION_SCHOOL_KEY)
    except Exception:
        return None


def _clear_session_school(request):
    session = getattr(request, "session", None)
    if session is None:
        return
    try:
        session.pop(SESSION_SCHOOL_KEY, None)
    except Exception:
        pass


def _validated_group_school(membership, school_id):
    """Re-validate the stored school id against live membership state."""
    from .models import School

    try:
        school_pk = int(school_id)
    except (TypeError, ValueError):
        return None
    school = School.objects.filter(pk=school_pk).select_related(
        "organisation").first()
    if school is None:
        return None
    if school.organisation_id != membership.organisation_id:
        return None
    if school.pk not in membership_school_ids(membership):
        return None
    return school


def _warn(request, message):
    try:
        from django.contrib import messages

        messages.warning(request, message)
    except Exception:
        pass


# ------------------------------------------------------------------ actions
def switch_school(request, school):
    """Set the validated group context (POST + CSRF enforced by the view)."""
    from .models import AuditLog

    ctx = acting_context(request)
    membership = ctx.membership
    if ctx.mode != MODE_GROUP or membership is None:
        raise PermissionDenied("Only organisation members can switch schools.")
    if school is None or school.organisation_id != membership.organisation_id:
        raise PermissionDenied("That school is not part of your organisation.")
    if school.pk not in membership_school_ids(membership):
        raise PermissionDenied("That school is outside your assigned scope.")

    previous = ctx.school
    request.session[SESSION_SCHOOL_KEY] = school.pk
    try:
        request.session.cycle_key()
    except Exception:
        pass

    request._acting_context = None
    request._active_school = _UNSET

    try:
        AuditLog.objects.create(
            user=request.user,
            school=school,
            organisation=membership.organisation,
            action=f"Switched to {school.name}",
            action_type="context_switch",
            module="group",
            actor_role=membership.role,
            model_name="Organisation",
            object_id=str(membership.organisation_id),
            before={"school_id": getattr(previous, "pk", None)},
            after={"school_id": school.pk},
            ip_address=_client_ip(request),
        )
    except Exception:
        # Auditing must never break the switch itself.
        pass
    return school


def clear_school_context(request):
    """Leave a switched school and return to the group overview."""
    from .models import AuditLog

    ctx = acting_context(request)
    previous = ctx.school
    _clear_session_school(request)
    request._acting_context = None
    request._active_school = _UNSET

    if previous is not None and ctx.membership is not None:
        try:
            AuditLog.objects.create(
                user=request.user,
                school=previous,
                organisation=ctx.organisation,
                action="Returned to group overview",
                action_type="context_switch",
                module="group",
                actor_role=ctx.role,
                model_name="Organisation",
                object_id=str(ctx.organisation_id),
                before={"school_id": previous.pk},
                after={"school_id": None},
                ip_address=_client_ip(request),
            )
        except Exception:
            pass


def _client_ip(request):
    meta = getattr(request, "META", {}) or {}
    forwarded = (meta.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or meta.get("REMOTE_ADDR") or None


# ------------------------------------------------------- request-level guards
def require_school(request):
    """The active school or a hard 403 (never a fallback to another tenant)."""
    school = active_school(request)
    if school is None:
        raise PermissionDenied(
            "This account is not linked to a school. Ask an administrator.")
    return school


def require_writable_school(request):
    """A write needs a real school *and* a bundle that allows writing.

    Release 2: Director / Full delegated admin hold ``write_school``; Finance
    and HR hold their module capabilities (enforced per view via
    ``require_perm``); read-only presets are refused here.
    """
    ctx = acting_context(request)
    if ctx.is_group and not ctx.allows(CAP_WRITE_SCHOOL):
        raise PermissionDenied(
            "Your group role can view this school but cannot change its data.")
    school = require_school(request)
    return school


def resolve_request_school(request, raw_school_id=None):
    """School for a write path, tolerating an explicit id for Control Tower.

    A school-linked user is always pinned to their own school. Only Control
    Tower (superuser / CEO / super_admin) may name a school explicitly, and
    the id is validated as an existing school. Everyone else gets 403.
    """
    from .models import School

    school = active_school(request)
    if school is not None:
        return school
    if not is_control_tower(getattr(request, "user", None)):
        raise PermissionDenied(
            "This account is not linked to a school. Ask an administrator.")
    if raw_school_id in (None, ""):
        raise PermissionDenied("Select a school before saving.")
    try:
        pk = int(raw_school_id)
    except (TypeError, ValueError):
        raise PermissionDenied("Invalid school reference.")
    school = School.objects.filter(pk=pk).first()
    if school is None:
        raise Http404("School not found")
    return school


def module_enabled_for_school(school, key):
    """The school's own module flag still applies inside a group context."""
    from .feature_access import feature_enabled

    if school is None:
        return False
    return feature_enabled(school, key)


def enabled_school_modules(school):
    from .models import SchoolFeatureAccess

    row = SchoolFeatureAccess.objects.filter(school=school).first()
    if row is None:
        return []
    return row.enabled_modules()


def group_schools_for(user):
    """All schools of the user's organisation (for overviews), or none."""
    membership = _active_membership(user)
    if membership is None:
        return []
    from .models import School

    ids = membership_school_ids(membership)
    return list(
        School.objects.filter(pk__in=ids, organisation_id=membership.organisation_id)
        .select_related("organisation").order_by("name")
    )
