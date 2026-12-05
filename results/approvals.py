"""Two-person approvals for sensitive group actions (spec §8.5).

The rule: for a configured action, a second person must approve before the
action takes effect, and the approver must differ from the requester. The gate
returns an ``ApprovalRequest`` when the caller must stop; on a later retry,
once approved, it returns ``None`` and the caller continues — the same view
performs the action, so no business logic is duplicated.

Standalone schools (no organisation) are never affected: with no organisation
the gate always returns ``None``.
"""
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from . import tenant
from .models import ApprovalRequest, AuditLog, OrganisationPolicy

DEFAULT_TWO_PERSON_ACTIONS = (
    "payroll_close",
    "payroll_mark_paid",
    "staff_bank_change",
    "financial_delete",
    "role_grant",
    "fee_waiver",
)

ACTION_LABELS = dict(ApprovalRequest.ACTIONS)


def policy_for(organisation):
    """The organisation's policy (an unsaved default when none is stored)."""
    if organisation is None:
        return None
    try:
        return organisation.policy
    except OrganisationPolicy.DoesNotExist:
        return OrganisationPolicy(organisation=organisation)


def action_enabled(organisation, action):
    policy = policy_for(organisation)
    if policy is None:
        return False
    return action in policy.enabled_two_person_actions()


def set_policy(organisation, *, actions=None, fee_waiver_threshold=None,
               user=None):
    """Configure the per-organisation rule set (Control Tower action)."""
    policy, _ = OrganisationPolicy.objects.get_or_create(organisation=organisation)
    if actions is not None:
        unknown = set(actions) - set(ACTION_LABELS)
        if unknown:
            raise ValueError(f"Unknown approval actions: {sorted(unknown)}")
        policy.two_person_actions = sorted(actions)
    if fee_waiver_threshold is not None:
        policy.fee_waiver_threshold = fee_waiver_threshold
    policy.updated_by = user
    policy.save()
    return policy


def _audit(request, approval, action, *, outcome="success", details=None):
    try:
        AuditLog.objects.create(
            user=getattr(request, "user", None),
            school=approval.school,
            organisation=approval.organisation,
            action=action[:255],
            action_type="approval",
            action_details=(details or "")[:255],
            module="group",
            actor_role=getattr(getattr(request, "user", None), "role", "") or "",
            model_name="ApprovalRequest",
            object_id=str(approval.pk),
            outcome=outcome,
            ip_address=_client_ip(request),
        )
    except Exception:
        pass


def _client_ip(request):
    meta = getattr(request, "META", {}) or {}
    forwarded = (meta.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or meta.get("REMOTE_ADDR") or None


def gate(request, action, *, school, obj, summary="", payload=None):
    """Return a pending/created approval when this action needs a second person.

    ``None`` means "proceed": either no organisation governs this school, the
    action is not configured, or an approval by someone else already exists.
    """
    organisation = getattr(school, "organisation", None) if school else None
    if organisation is None:
        return None
    if action not in ACTION_LABELS:
        raise ValueError(f"Unknown approval action: {action}")
    if not action_enabled(organisation, action):
        return None

    model = obj.__class__.__name__ if obj is not None else ""
    object_id = str(getattr(obj, "pk", "") or "")

    approved = (
        ApprovalRequest.objects
        .filter(organisation=organisation, action=action, object_model=model,
                object_id=object_id, requested_by=request.user,
                status="approved")
        .order_by("-decided_at")
        .first()
    )
    if approved is not None:
        approved.status = "executed"
        approved.executed_at = timezone.now()
        approved.save(update_fields=["status", "executed_at"])
        _audit(request, approved, "Approval executed", details=approved.summary)
        return None

    pending = (
        ApprovalRequest.objects
        .filter(organisation=organisation, action=action, object_model=model,
                object_id=object_id, status="pending")
        .first()
    )
    if pending is not None:
        return pending

    approval = ApprovalRequest.objects.create(
        organisation=organisation,
        school=school,
        action=action,
        object_model=model,
        object_id=object_id,
        summary=(summary or ACTION_LABELS[action])[:255],
        payload=payload or {},
        requested_by=request.user,
    )
    _audit(request, approval, "Approval requested", details=approval.summary)
    return approval


def _require_approver(request, approval):
    if approval.status != "pending":
        raise PermissionDenied("This request has already been decided.")
    if approval.requested_by_id == getattr(request.user, "pk", None):
        raise PermissionDenied(
            "A second person must approve this action; you cannot approve "
            "your own request.")
    ctx = tenant.acting_context(request)
    if tenant.is_control_tower(request.user):
        return
    if not ctx.is_group or ctx.organisation_id != approval.organisation_id:
        raise PermissionDenied("Only this organisation's approvers may decide.")
    if not ctx.allows(tenant.CAP_APPROVE):
        raise PermissionDenied("Your role cannot approve this action.")


def approve(request, approval, note=""):
    _require_approver(request, approval)
    approval.status = "approved"
    approval.decided_by = request.user
    approval.decided_at = timezone.now()
    approval.decision_note = (note or "")[:255]
    approval.save(update_fields=["status", "decided_by", "decided_at",
                                 "decision_note"])
    _audit(request, approval, "Approval granted", details=note)
    return approval


def reject(request, approval, note=""):
    _require_approver(request, approval)
    approval.status = "rejected"
    approval.decided_by = request.user
    approval.decided_at = timezone.now()
    approval.decision_note = (note or "")[:255]
    approval.save(update_fields=["status", "decided_by", "decided_at",
                                 "decision_note"])
    _audit(request, approval, "Approval rejected", outcome="denied",
           details=note)
    return approval


def pending_for(organisation):
    return (
        ApprovalRequest.objects
        .filter(organisation=organisation, status="pending")
        .select_related("requested_by", "school")
        .order_by("requested_at")
    )


def recent_for(organisation, limit=50):
    return (
        ApprovalRequest.objects
        .filter(organisation=organisation)
        .select_related("requested_by", "decided_by", "school")
        .order_by("-requested_at")[:limit]
    )
