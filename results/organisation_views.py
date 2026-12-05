"""Organisation (school group) screens — Release 1.

Control Tower:
    * list / create organisations
    * attach, detach and transfer schools (CEO only, atomic)
    * add or update a member's role and school scope
    * per-organisation feature flag / kill switch

Group members (read-only in Release 1):
    * group overview
    * a switched school's read-only overview
    * POST-only switch and "back to group" actions

Every view goes through :mod:`results.tenant`; no school id is trusted from the
browser except the Control Tower's explicit, validated selection.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import approvals, group_reports, group_templates, snapshots, tenant
from .decorators import control_tower_required
from .models import (
    AccessReview,
    AccessReviewItem,
    ApprovalRequest,
    AuditLog,
    GroupTemplate,
    GroupTemplatePush,
    Organisation,
    OrganisationMembership,
    OrganisationMembershipSchool,
    OrganisationPolicy,
    Result,
    School,
    SchoolAdmin,
    SchoolFeatureAccess,
    SchoolTemplateOverride,
    SchoolSubscription,
    StaffRecord,
    Student,
    Teacher,
    User,
)


# ------------------------------------------------------------------ helpers
def _audit(request, organisation, school, action, *, before=None, after=None,
           action_type="organisation"):
    try:
        ctx = tenant.acting_context(request)
        AuditLog.objects.create(
            user=request.user,
            school=school,
            organisation=organisation,
            action=action[:255],
            action_type=action_type,
            module="organisation",
            actor_role=(ctx.role or getattr(request.user, "role", "") or "")[:20],
            model_name="Organisation",
            object_id=str(organisation.pk),
            before=before,
            after=after,
            ip_address=_ip(request),
        )
    except Exception:
        # Auditing must never break a governance action.
        pass


def _ip(request):
    meta = getattr(request, "META", {}) or {}
    forwarded = (meta.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
    return forwarded or meta.get("REMOTE_ADDR") or None


def _membership_context(request):
    ctx = tenant.acting_context(request)
    if not ctx.is_group or ctx.membership is None:
        raise PermissionDenied("You do not manage an organisation.")
    return ctx


def _school_rows(schools):
    """Live, labelled figures for the schools in scope (no invented numbers)."""
    ids = [s.pk for s in schools]
    if not ids:
        return [], {"students": 0, "teachers": 0, "staff": 0}

    students = dict(
        Student.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(n=Count("id"))
    )
    teachers = dict(
        Teacher.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(n=Count("id"))
    )
    staff = dict(
        StaffRecord.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(n=Count("id"))
    )
    subs = {
        row.school_id: row
        for row in SchoolSubscription.objects.filter(school_id__in=ids)
        .select_related("plan")
    }
    features = {
        row.school_id: row
        for row in SchoolFeatureAccess.objects.filter(school_id__in=ids)
    }
    last_activity = dict(
        AuditLog.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(last=Max("timestamp"))
    )

    rows = []
    for school in schools:
        sub = subs.get(school.pk)
        feature = features.get(school.pk)
        rows.append({
            "school": school,
            "students": students.get(school.pk, 0),
            "teachers": teachers.get(school.pk, 0),
            "staff": staff.get(school.pk, 0),
            "plan": (sub.plan.name if sub and sub.plan else
                     (sub.plan_type if sub else "No subscription")),
            "subscription_valid": bool(sub and sub.is_valid()),
            "days_left": sub.days_left() if sub else None,
            "modules_enabled": len(feature.enabled_modules()) if feature else 0,
            "last_activity": last_activity.get(school.pk),
        })

    totals = {
        "students": sum(r["students"] for r in rows),
        "teachers": sum(r["teachers"] for r in rows),
        "staff": sum(r["staff"] for r in rows),
    }
    return rows, totals


# ------------------------------------------------------- Control Tower screens
@control_tower_required
def organisation_list(request):
    organisations = (
        Organisation.objects
        .annotate(school_count=Count("schools", distinct=True),
                  member_count=Count("memberships", distinct=True))
        .order_by("name")
    )
    return render(request, "results/organisation/ct_list.html", {
        "organisations": organisations,
        "as_of": timezone.now(),
    })


@control_tower_required
def organisation_create(request):
    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        reference = (request.POST.get("reference") or "").strip()
        errors = []
        if not name:
            errors.append("Name is required.")
        if not reference:
            errors.append("Reference is required.")
        if not errors and Organisation.objects.filter(reference=reference).exists():
            errors.append("That reference is already in use.")
        if errors:
            for error in errors:
                messages.error(request, error)
        else:
            try:
                with transaction.atomic():
                    organisation = Organisation.objects.create(
                        name=name,
                        reference=reference,
                        org_type=request.POST.get("org_type") or "school_group",
                        status="active",
                        contact_email=(request.POST.get("contact_email") or "").strip(),
                        contact_phone=(request.POST.get("contact_phone") or "").strip(),
                        address=(request.POST.get("address") or "").strip(),
                        registration_number=(request.POST.get("registration_number") or "").strip(),
                        plan_name=(request.POST.get("plan_name") or "").strip(),
                        created_by=request.user,
                    )
                _audit(request, organisation, None, f"Created organisation {organisation.name}")
                messages.success(request, f"Organisation “{organisation.name}” created.")
                return redirect("organisation_detail", pk=organisation.pk)
            except IntegrityError:
                messages.error(request, "That reference is already in use.")
    return render(request, "results/organisation/ct_form.html", {
        "org_types": Organisation.ORG_TYPES,
    })


@control_tower_required
def organisation_detail(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    schools = organisation.schools.order_by("name")
    attachable = School.objects.exclude(pk__in=schools.values_list("pk", flat=True)).order_by("name")
    members = (
        organisation.memberships
        .select_related("user")
        .prefetch_related("school_scopes__school")
        .order_by("user__username")
    )
    rows, totals = _school_rows(list(schools))
    policy = approvals.policy_for(organisation)
    return render(request, "results/organisation/ct_detail.html", {
        "organisation": organisation,
        "policy": policy,
        "approval_actions": ApprovalRequest.ACTIONS,
        "enabled_actions": policy.enabled_two_person_actions(),
        "rows": rows,
        "totals": totals,
        "attachable": attachable,
        "members": members,
        "roles": OrganisationMembership.ROLES,
        "scope_modes": OrganisationMembership.SCOPE_MODES,
        "in_scope_schools": schools,
        "as_of": timezone.now(),
    })


@control_tower_required
@require_POST
def organisation_attach_school(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    school = get_object_or_404(School, pk=request.POST.get("school_id"))
    if not organisation.is_active:
        messages.error(request, "Only an active organisation can own schools.")
        return redirect("organisation_detail", pk=organisation.pk)

    with transaction.atomic():
        # Row lock: two concurrent attaches cannot both win.
        locked = School.objects.select_for_update().get(pk=school.pk)
        current = locked.organisation
        if current is not None and current.pk != organisation.pk and current.is_active:
            messages.error(
                request,
                f"“{locked.name}” already belongs to an active organisation "
                f"({current.name}). Detach it first.",
            )
            return redirect("organisation_detail", pk=organisation.pk)
        before = {"organisation_id": locked.organisation_id}
        locked.organisation = organisation
        locked.save(update_fields=["organisation"])

    _audit(request, organisation, school, f"Attached {school.name}",
           before=before, after={"organisation_id": organisation.pk})
    messages.success(request, f"“{school.name}” now belongs to {organisation.name}.")
    return redirect("organisation_detail", pk=organisation.pk)


@control_tower_required
@require_POST
def organisation_detach_school(request, pk, school_id):
    organisation = get_object_or_404(Organisation, pk=pk)
    school = get_object_or_404(School, pk=school_id, organisation=organisation)
    with transaction.atomic():
        locked = School.objects.select_for_update().get(pk=school.pk)
        locked.organisation = None
        locked.save(update_fields=["organisation"])
    _audit(request, organisation, school, f"Detached {school.name}",
           before={"organisation_id": organisation.pk}, after={"organisation_id": None})
    messages.success(request, f"“{school.name}” is now a standalone school.")
    return redirect("organisation_detail", pk=organisation.pk)


@control_tower_required
@require_POST
def organisation_toggle_features(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    organisation.group_features_enabled = not organisation.group_features_enabled
    organisation.save(update_fields=["group_features_enabled"])
    state = "enabled" if organisation.group_features_enabled else "disabled"
    _audit(request, organisation, None,
           f"Group features {state} for {organisation.name}",
           action_type="kill_switch")
    messages.success(request, f"Group features are now {state} for this organisation.")
    return redirect("organisation_detail", pk=organisation.pk)


@login_required
@require_POST
def organisation_member_add(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    ctx = tenant.acting_context(request)
    is_ceo = _is_ceo(request)
    actor = ctx.membership if ctx.organisation_id == organisation.pk else None
    if not is_ceo and not tenant.has_capability(
            actor, tenant.CAP_MANAGE_MEMBERS):
        raise PermissionDenied("You cannot add members to this organisation.")
    username = (request.POST.get("username") or "").strip()
    role = request.POST.get("role") or "member"
    if not tenant.can_assign_role(actor, role, is_ceo=is_ceo):
        raise PermissionDenied(
            "You cannot grant a role with more authority than your own.")
    scope = request.POST.get("school_scope") or "all"
    if role not in dict(OrganisationMembership.ROLES):
        messages.error(request, "Choose a valid role.")
        return redirect("organisation_detail", pk=organisation.pk)
    if scope not in dict(OrganisationMembership.SCOPE_MODES):
        scope = "all"
    user = (
        User.objects.filter(username__iexact=username).first()
        or User.objects.filter(email__iexact=username).first()
    )
    if user is None:
        messages.error(request, f"No account found with username “{username}”.")
        return redirect("organisation_detail", pk=organisation.pk)

    with transaction.atomic():
        membership, created = OrganisationMembership.objects.get_or_create(
            organisation=organisation, user=user,
            defaults={
                "role": role,
                "status": "active",
                "school_scope": scope,
                "invited_by": request.user,
            },
        )
        if not created:
            membership.role = role
            membership.status = "active"
            membership.school_scope = scope
            membership.save(update_fields=["role", "status", "school_scope", "updated_at"])
        if scope == "selected":
            wanted = request.POST.getlist("school_ids")
            OrganisationMembershipSchool.objects.filter(membership=membership).delete()
            for school_id in wanted:
                OrganisationMembershipSchool.objects.get_or_create(
                    membership=membership,
                    school_id=school_id,
                )

    _audit(request, organisation, None,
           f"{'Added' if created else 'Updated'} member {user.username} as {role}")
    messages.success(request, f"{user.username} is now a {membership.get_role_display()}.")
    return redirect("organisation_detail", pk=organisation.pk)


# ------------------------------------------------------------- group screens
@login_required
def group_overview(request):
    ctx = tenant.acting_context(request)
    if not ctx.is_group:
        raise PermissionDenied("You do not manage an organisation.")

    organisation = ctx.organisation
    enabled = organisation.features_enabled
    schools = tenant.group_schools_for(request.user) if enabled else []
    # Stored snapshots only — never a live aggregate across every school.
    rows = snapshots.snapshot_rows(schools)
    totals = snapshots.totals_for(rows)

    return render(request, "results/organisation/group_overview.html", {
        "organisation": organisation,
        "membership": ctx.membership,
        "role_label": ctx.membership.get_role_display(),
        "features_enabled": enabled,
        "rows": rows,
        "totals": totals,
        "scope_mode": ctx.membership.get_school_scope_display(),
        "as_of": max((r["as_of"] for r in rows if r["as_of"]), default=None),
        "next_run": snapshots.next_run_hint(),
        "metric_definitions": snapshots.METRIC_DEFINITIONS,
        "missing_snapshots": sum(1 for r in rows if not r["has_snapshot"]),
    })


@login_required
def group_school_overview(request, school_id):
    ctx = _membership_context(request)
    organisation = ctx.organisation
    if not organisation.features_enabled:
        raise PermissionDenied("Group features are disabled for this organisation.")

    school = get_object_or_404(
        School.objects.select_related("organisation"), pk=school_id)
    if not tenant.can_act_in_school(request.user, school, membership=ctx.membership):
        raise PermissionDenied("That school is outside your organisation or scope.")

    rows = snapshots.snapshot_rows([school])
    row = rows[0]
    live_mode = request.GET.get("live") == "1"
    if live_mode or not row["has_snapshot"]:
        live_values = snapshots.compute_school_metrics(school)
        row.update(live_values)
        row["live_values"] = live_values
    totals = snapshots.totals_for(rows)
    return render(request, "results/organisation/group_school.html", {
        "organisation": organisation,
        "membership": ctx.membership,
        "role_label": ctx.membership.get_role_display(),
        "school": school,
        "row": row,
        "totals": totals,
        "modules": tenant.enabled_school_modules(school),
        "as_of": None if live_mode else row["as_of"],
        "live_mode": live_mode,
        "metric_definitions": snapshots.METRIC_DEFINITIONS,
    })


@login_required
@require_POST
def group_switch_school(request, school_id):
    school = get_object_or_404(School, pk=school_id)
    tenant.switch_school(request, school)
    messages.success(
        request,
        f"Now managing {school.name} as "
        f"{request.acting_context.membership.get_role_display() if request.acting_context.membership else 'member'}. "
        "This view is read-only.",
    )
    return redirect("group_school_overview", school_id=school.pk)


@login_required
@require_POST
def group_exit_school(request):
    tenant.clear_school_context(request)
    return redirect("group_overview")


# ==================================================================
# Release 2 — members, HR/finance, approvals, transparency, audit
# ==================================================================
def _org_context(request):
    """A live group context whose organisation is still enabled."""
    ctx = tenant.acting_context(request)
    if not ctx.is_group or ctx.membership is None:
        raise PermissionDenied("You do not manage an organisation.")
    if not ctx.organisation.features_enabled:
        raise PermissionDenied("Group features are disabled for this organisation.")
    return ctx


def _require_capability(request, capability):
    ctx = _org_context(request)
    if not ctx.allows(capability):
        raise PermissionDenied("Your group role does not include this area.")
    return ctx


def _is_ceo(request):
    return tenant.is_control_tower(request.user)


def _paginate(request, rows, per_page=20):
    return Paginator(rows, per_page).get_page(request.GET.get("page"))


# ------------------------------------------------------- member management
@login_required
def organisation_members(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    ctx = tenant.acting_context(request)
    is_ceo = _is_ceo(request)
    actor = ctx.membership if ctx.organisation_id == organisation.pk else None
    if not is_ceo and not tenant.has_capability(actor, tenant.CAP_MANAGE_MEMBERS):
        raise PermissionDenied("You cannot manage this organisation's members.")

    memberships = (
        organisation.memberships
        .select_related("user", "invited_by")
        .prefetch_related("school_scopes__school")
        .order_by("user__username")
    )
    return render(request, "results/organisation/group_members.html", {
        "organisation": organisation,
        "memberships": memberships,
        "roles": [
            (role, label) for role, label in OrganisationMembership.ROLES
            if tenant.can_assign_role(actor, role, is_ceo=is_ceo)
        ],
        "scope_modes": OrganisationMembership.SCOPE_MODES,
        "capabilities": tenant.ALL_CAPABILITIES,
        "schools": organisation.schools.order_by("name"),
        "is_ceo": is_ceo,
        "can_manage": True,
    })


@login_required
@require_POST
def organisation_member_manage(request, pk, membership_id):
    """Update role/scope, suspend, revoke or reactivate one member."""
    organisation = get_object_or_404(Organisation, pk=pk)
    membership = get_object_or_404(
        OrganisationMembership, pk=membership_id, organisation=organisation)
    ctx = tenant.acting_context(request)
    is_ceo = _is_ceo(request)
    actor = ctx.membership if ctx.organisation_id == organisation.pk else None

    if not tenant.can_manage_membership(actor, membership, is_ceo=is_ceo):
        raise PermissionDenied(
            "You cannot change this member (self-escalation, a Group Director, "
            "or a role above your own).")

    action = (request.POST.get("action") or "update").strip()
    if action in ("suspend", "revoke", "activate"):
        new_status = {"suspend": "suspended", "revoke": "revoked",
                      "activate": "active"}[action]
        before = membership.status
        membership.status = new_status
        membership.save(update_fields=["status", "updated_at"])
        _audit(request, organisation, None,
               f"Member {membership.user.username}: {before} → {new_status}")
        messages.success(
            request, f"{membership.user.username} is now {new_status}.")
        return redirect("organisation_members", pk=organisation.pk)

    role = (request.POST.get("role") or membership.role).strip()
    if role not in dict(OrganisationMembership.ROLES):
        messages.error(request, "Choose a valid role.")
        return redirect("organisation_members", pk=organisation.pk)
    if not tenant.can_assign_role(actor, role, is_ceo=is_ceo):
        raise PermissionDenied(
            "You cannot grant a role with more authority than your own.")

    custom_caps = request.POST.getlist("capabilities")
    if role == "custom" and not tenant.can_grant_capabilities(
            actor, custom_caps, is_ceo=is_ceo):
        raise PermissionDenied("A custom bundle cannot exceed your own rights.")

    # Granting/removing an admin role is a two-person action (spec §8.5).
    school = organisation.schools.first()
    pending = approvals.gate(
        request, "role_grant", school=school, obj=membership,
        summary=(f"Change {membership.user.username} from "
                 f"{membership.get_role_display()} to {role}"),
        payload={"membership_id": membership.pk, "role": role},
    )
    if pending is not None:
        messages.info(
            request,
            "Role changes need a second approver. The request is in the "
            "approvals inbox; nothing has changed yet.",
        )
        return redirect("organisation_members", pk=organisation.pk)

    scope = request.POST.get("school_scope") or membership.school_scope
    if scope not in dict(OrganisationMembership.SCOPE_MODES):
        scope = membership.school_scope
    before = {"role": membership.role, "scope": membership.school_scope}
    with transaction.atomic():
        membership.role = role
        membership.school_scope = scope
        if role == "custom":
            membership.custom_capabilities = [
                cap for cap in custom_caps if cap in tenant.ALL_CAPABILITIES]
        else:
            membership.custom_capabilities = []
        membership.save(update_fields=["role", "school_scope",
                                       "custom_capabilities", "updated_at"])
        if scope == "selected":
            wanted = request.POST.getlist("school_ids")
            OrganisationMembershipSchool.objects.filter(
                membership=membership).delete()
            for school_id in wanted:
                OrganisationMembershipSchool.objects.get_or_create(
                    membership=membership, school_id=school_id)

    _audit(request, organisation, None,
           f"Member {membership.user.username} role/scope updated",
           before=before,
           after={"role": role, "scope": scope})
    messages.success(request, f"{membership.user.username} updated.")
    return redirect("organisation_members", pk=organisation.pk)


@login_required
def organisation_member_activity(request, pk, membership_id):
    organisation = get_object_or_404(Organisation, pk=pk)
    membership = get_object_or_404(
        OrganisationMembership, pk=membership_id, organisation=organisation)
    ctx = tenant.acting_context(request)
    is_ceo = _is_ceo(request)
    actor = ctx.membership if ctx.organisation_id == organisation.pk else None
    if not is_ceo and not tenant.can_manage_membership(
            actor, membership, is_ceo=is_ceo):
        raise PermissionDenied("You cannot review this member's activity.")

    logs = (
        AuditLog.objects.filter(organisation=organisation, user=membership.user)
        .select_related("school").order_by("-timestamp")
    )
    return render(request, "results/organisation/group_member_activity.html", {
        "organisation": organisation,
        "membership": membership,
        "logs": _paginate(request, logs, 40),
        "total": logs.count(),
    })


# ------------------------------------------------------------ HR & finance
@login_required
def group_hr(request):
    """Consolidated HR view; reuses the school HR/Payroll data as-is."""
    from .models import Contract, PayrollRecord, SalaryAdvance

    ctx = _require_capability(request, tenant.CAP_VIEW_HR)
    schools = tenant.group_schools_for(request.user)
    ids = [s.pk for s in schools]
    rows = snapshots.snapshot_rows(schools)

    staff_counts = dict(
        StaffRecord.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(n=Count("id")))
    contract_counts = dict(
        Contract.objects.filter(school_id__in=ids, is_active=True)
        .values_list("school_id").annotate(n=Count("id")))
    advance_rows = {
        row["school_id"]: row for row in
        SalaryAdvance.objects.filter(school_id__in=ids, status="pending")
        .values("school_id").annotate(n=Count("id"), total=Sum("amount"))
    }
    for row in rows:
        sid = row["school"].pk
        row["staff_live"] = staff_counts.get(sid, 0)
        row["contracts_active"] = contract_counts.get(sid, 0)
        advance = advance_rows.get(sid)
        row["pending_advances"] = advance["n"] if advance else 0
        row["pending_advance_total"] = advance["total"] if advance else 0

    page = _paginate(request, rows)
    return render(request, "results/organisation/group_hr.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "as_of": max((r["as_of"] for r in rows if r["as_of"]), default=None),
        "can_manage": ctx.allows(tenant.CAP_MANAGE_HR),
    })


@login_required
def group_finance(request):
    """Consolidated finance view from stored snapshots (never live scans)."""
    from decimal import Decimal, InvalidOperation

    ctx = _require_capability(request, tenant.CAP_VIEW_FINANCE)
    schools = tenant.group_schools_for(request.user)
    rows = snapshots.snapshot_rows(schools)
    for row in rows:
        try:
            billed = Decimal(str(row.get("fees_billed") or "0"))
            collected = Decimal(str(row.get("fees_collected") or "0"))
            row["collection_rate"] = (
                round(float(collected / billed * 100), 1) if billed else None)
        except (InvalidOperation, TypeError, ValueError):
            row["collection_rate"] = None
    totals = snapshots.totals_for(rows)
    page = _paginate(request, rows)
    return render(request, "results/organisation/group_finance.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "totals": totals,
        "as_of": max((r["as_of"] for r in rows if r["as_of"]), default=None),
        "can_manage": ctx.allows(tenant.CAP_MANAGE_FINANCE),
    })


# ---------------------------------------------------------------- approvals
@login_required
def group_approvals(request):
    ctx = _org_context(request)
    if not (ctx.allows(tenant.CAP_APPROVE)
            or ctx.allows(tenant.CAP_MANAGE_MEMBERS)):
        raise PermissionDenied("Your group role cannot review approvals.")
    return render(request, "results/organisation/group_approvals.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "pending": approvals.pending_for(ctx.organisation),
        "recent": approvals.recent_for(ctx.organisation, 40),
        "can_approve": ctx.allows(tenant.CAP_APPROVE),
    })


@login_required
@require_POST
def group_approval_decide(request, approval_id):
    ctx = _org_context(request)
    approval = get_object_or_404(
        ApprovalRequest, pk=approval_id, organisation=ctx.organisation)
    decision = (request.POST.get("decision") or "").strip()
    note = (request.POST.get("note") or "").strip()
    try:
        if decision == "approve":
            approvals.approve(request, approval, note)
            messages.success(request, "Approved. The requester can now retry.")
        elif decision == "reject":
            approvals.reject(request, approval, note)
            messages.success(request, "Rejected.")
        else:
            messages.error(request, "Choose approve or reject.")
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    return redirect("group_approvals")


@control_tower_required
@require_POST
def organisation_policy_update(request, pk):
    organisation = get_object_or_404(Organisation, pk=pk)
    actions = request.POST.getlist("actions")
    raw_threshold = (request.POST.get("fee_waiver_threshold") or "").strip()
    try:
        threshold = float(raw_threshold) if raw_threshold else None
    except ValueError:
        messages.error(request, "Threshold must be a number.")
        return redirect("organisation_detail", pk=organisation.pk)
    try:
        approvals.set_policy(
            organisation,
            actions=actions,
            fee_waiver_threshold=threshold,
            user=request.user,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("organisation_detail", pk=organisation.pk)
    _audit(request, organisation, None,
           "Updated two-person approval policy", action_type="policy")
    messages.success(request, "Approval policy saved.")
    return redirect("organisation_detail", pk=organisation.pk)


# ------------------------------------------------------ transparency pages
@login_required
def school_group_access(request):
    """A school admin sees who from the group entered their school (§8.6)."""
    school = tenant.active_school(request)
    if school is None:
        raise PermissionDenied("No school is linked to this account.")
    allowed = _is_ceo(request) or SchoolAdmin.objects.filter(
        user=request.user, school=school).exists()
    if not allowed:
        raise PermissionDenied("Only this school's administrator can see this.")

    logs = (
        AuditLog.objects.filter(school=school, organisation__isnull=False)
        .select_related("user", "organisation").order_by("-timestamp")
    )
    return render(request, "results/organisation/school_group_access.html", {
        "school": school,
        "logs": _paginate(request, logs, 50),
        "total": logs.count(),
    })


def _quarter_bounds(day):
    start_month = ((day.month - 1) // 3) * 3 + 1
    start = day.replace(month=start_month, day=1)
    if start_month == 10:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start_month + 3)
    return start, end - timezone.timedelta(days=1)


@login_required
def group_access_review(request):
    """Quarterly keep/revoke review of every group member (spec §8.6)."""
    ctx = _require_capability(request, tenant.CAP_MANAGE_MEMBERS)
    organisation = ctx.organisation
    start, end = _quarter_bounds(timezone.localdate())
    label = f"Q{(start.month - 1) // 3 + 1} {start.year}"

    review, _created = AccessReview.objects.get_or_create(
        organisation=organisation, period_start=start,
        defaults={"period_end": end, "label": label,
                  "created_by": request.user},
    )
    memberships = list(
        organisation.memberships.exclude(status="revoked")
        .select_related("user").order_by("user__username"))
    existing = {item.membership_id: item for item in review.items.all()}
    items = []
    for membership in memberships:
        item = existing.get(membership.pk)
        if item is None:
            item = AccessReviewItem.objects.create(
                review=review, membership=membership)
        items.append((item, membership))

    return render(request, "results/organisation/group_access_review.html", {
        "organisation": organisation,
        "review": review,
        "items": items,
        "can_manage": True,
    })


@login_required
@require_POST
def access_review_decide(request, review_id, item_id):
    ctx = _require_capability(request, tenant.CAP_MANAGE_MEMBERS)
    review = get_object_or_404(
        AccessReview, pk=review_id, organisation=ctx.organisation)
    item = get_object_or_404(AccessReviewItem, pk=item_id, review=review)
    decision = (request.POST.get("decision") or "").strip()
    if decision not in ("keep", "revoke"):
        messages.error(request, "Choose keep or revoke.")
        return redirect("group_access_review")

    item.decision = decision
    item.note = (request.POST.get("note") or "")[:255]
    item.decided_by = request.user
    item.decided_at = timezone.now()
    item.save(update_fields=["decision", "note", "decided_by", "decided_at"])

    if decision == "revoke":
        membership = item.membership
        membership.status = "revoked"
        membership.save(update_fields=["status", "updated_at"])
    _audit(request, review.organisation, None,
           f"Access review {review.label}: {item.membership.user.username} "
           f"→ {decision}", action_type="access_review")

    if not review.items.filter(decision="").exists():
        review.status = "completed"
        review.completed_at = timezone.now()
        review.save(update_fields=["status", "completed_at"])
        messages.success(request, "Review complete; all decisions recorded.")
    else:
        messages.success(request, "Decision recorded.")
    return redirect("group_access_review")


# --------------------------------------------------------------- group audit
@login_required
def group_audit(request):
    """A Director sees their own organisation's trail only (spec §8.7)."""
    ctx = _require_capability(request, tenant.CAP_VIEW_AUDIT)
    qs = (
        AuditLog.objects.filter(organisation=ctx.organisation)
        .select_related("user", "school").order_by("-timestamp")
    )
    role = (request.GET.get("role") or "").strip()
    module = (request.GET.get("module") or "").strip()
    outcome = (request.GET.get("outcome") or "").strip()
    q = (request.GET.get("q") or "").strip()
    if role:
        qs = qs.filter(actor_role=role)
    if module:
        qs = qs.filter(module=module)
    if outcome:
        qs = qs.filter(outcome=outcome)
    if q:
        qs = qs.filter(
            Q(action__icontains=q) | Q(action_details__icontains=q)
            | Q(user__username__icontains=q))

    return render(request, "results/organisation/group_audit.html", {
        "organisation": ctx.organisation,
        "logs": _paginate(request, qs, 50),
        "total": qs.count(),
        "f_role": role, "f_module": module, "f_outcome": outcome, "f_q": q,
        "modules": sorted({row["module"] for row in
                           qs.exclude(module="").values("module")}),
    })


# ==================================================================
# Release 3 (Gate 4) — academics, store, catering, templates,
# board pack, benchmarks and the Control Tower health page
# ==================================================================
@login_required
def group_academics(request):
    """The school admin dashboard's academic cards, extended to the group."""
    from decimal import Decimal

    from django.db.models import F

    ctx = _require_capability(request, tenant.CAP_VIEW_ACADEMICS)
    schools = tenant.group_schools_for(request.user)
    ids = [s.pk for s in schools]
    rows = snapshots.snapshot_rows(schools)
    result_counts = dict(
        Result.objects.filter(student__school_id__in=ids)
        .values_list("student__school_id").annotate(n=Count("id")))
    for row in rows:
        row["results_recorded"] = result_counts.get(row["school"].pk, 0)

    page = _paginate(request, rows)
    return render(request, "results/organisation/group_academics.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "totals": snapshots.totals_for(rows),
        "as_of": max((r["as_of"] for r in rows if r["as_of"]), default=None),
        "metric_definitions": snapshots.METRIC_DEFINITIONS,
    })


@login_required
def group_store(request):
    """The store manager dashboard, extended across the group's schools."""
    from decimal import Decimal

    from django.db.models import DecimalField, ExpressionWrapper, F, Sum

    from .models import StoreItem

    ctx = _require_capability(request, tenant.CAP_VIEW_STORE)
    schools = tenant.group_schools_for(request.user)
    ids = [s.pk for s in schools]
    value_expr = ExpressionWrapper(
        F("quantity") * F("unit_value"),
        output_field=DecimalField(max_digits=16, decimal_places=2))

    values = dict(
        StoreItem.objects.filter(school_id__in=ids)
        .values_list("school_id")
        .annotate(total=Sum(value_expr)))
    item_counts = dict(
        StoreItem.objects.filter(school_id__in=ids)
        .values_list("school_id").annotate(n=Count("id")))
    low_stock = dict(
        StoreItem.objects.filter(school_id__in=ids, quantity__lte=F("reorder_level"))
        .values_list("school_id").annotate(n=Count("id")))
    kitchen_value = dict(
        StoreItem.objects.filter(school_id__in=ids, category="kitchen")
        .values_list("school_id").annotate(total=Sum(value_expr)))

    rows = []
    for school in schools:
        rows.append({
            "school": school,
            "items": item_counts.get(school.pk, 0),
            "stock_value": values.get(school.pk) or Decimal("0"),
            "kitchen_value": kitchen_value.get(school.pk) or Decimal("0"),
            "low_stock": low_stock.get(school.pk, 0),
        })
    totals = {
        "items": sum(row["items"] for row in rows),
        "stock_value": sum((row["stock_value"] for row in rows), Decimal("0")),
        "kitchen_value": sum((row["kitchen_value"] for row in rows), Decimal("0")),
        "low_stock": sum(row["low_stock"] for row in rows),
    }
    page = _paginate(request, rows)
    return render(request, "results/organisation/group_store.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "totals": totals,
        "as_of": timezone.now(),
        "can_manage": ctx.allows(tenant.CAP_MANAGE_STORE),
    })


@login_required
def group_catering(request):
    """The chef / kitchen console, extended across the group's schools."""
    from datetime import timedelta
    from decimal import Decimal

    from django.db.models import F, Sum

    from modules.erp.models import (
        KitchenBudget,
        KitchenMealService,
        KitchenRequisition,
        KitchenWasteLog,
    )

    ctx = _require_capability(request, tenant.CAP_VIEW_CATERING)
    schools = tenant.group_schools_for(request.user)
    ids = [s.pk for s in schools]
    since = timezone.localdate() - timedelta(days=30)

    meals = KitchenMealService.objects.filter(
        school_id__in=ids, date__gte=since).values("school_id").annotate(
        students=Sum("students"), staff=Sum("staff"), boarders=Sum("boarders"))
    served = {
        row["school_id"]: (row["students"] or 0) + (row["staff"] or 0)
        + (row["boarders"] or 0)
        for row in meals
    }
    requisitions = dict(
        KitchenRequisition.objects.filter(
            school_id__in=ids,
            status__in=("awaiting_approval", "ready_to_issue"))
        .values_list("school_id").annotate(n=Count("id")))
    waste = dict(
        KitchenWasteLog.objects.filter(school_id__in=ids, date__gte=since)
        .values_list("school_id").annotate(total=Sum("estimated_value")))
    budgets = {}
    for budget in KitchenBudget.objects.filter(school_id__in=ids).order_by(
            "school_id", "-academic_year", "-term"):
        budgets.setdefault(budget.school_id, budget)

    rows = []
    for school in schools:
        budget = budgets.get(school.pk)
        rows.append({
            "school": school,
            "served_30d": served.get(school.pk, 0),
            "open_requisitions": requisitions.get(school.pk, 0),
            "waste_value_30d": waste.get(school.pk) or Decimal("0"),
            "budget_amount": budget.amount if budget else None,
            "budget_period": (
                f"{budget.academic_year} {budget.term}" if budget else "—"),
        })
    totals = {
        "served_30d": sum(row["served_30d"] for row in rows),
        "open_requisitions": sum(row["open_requisitions"] for row in rows),
        "waste_value_30d": sum((row["waste_value_30d"] for row in rows),
                               Decimal("0")),
        "budget_amount": sum((row["budget_amount"] or Decimal("0")
                              for row in rows), Decimal("0")),
    }
    page = _paginate(request, rows)
    return render(request, "results/organisation/group_catering.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "totals": totals,
        "as_of": timezone.now(),
        "can_manage": ctx.allows(tenant.CAP_MANAGE_CATERING),
    })


# ----------------------------------------------------------- group templates
@login_required
def group_template_list(request):
    """The group's templates, plus the "capture from a school" form."""
    ctx = _require_capability(request, tenant.CAP_PUSH_TEMPLATES)
    organisation = ctx.organisation
    if request.method == "POST":
        kind = (request.POST.get("kind") or "").strip()
        name = (request.POST.get("name") or "").strip()
        description = (request.POST.get("description") or "").strip()
        source_id = (request.POST.get("source_school") or "").strip()
        raw_payload = (request.POST.get("payload") or "").strip()

        if kind not in dict(GroupTemplate.KINDS) or not name:
            messages.error(request, "Choose a type and give the template a name.")
            return redirect("group_template_list")

        source = None
        if source_id:
            source = organisation.schools.filter(pk=source_id).first()
        if source is not None:
            payload = group_templates.capture_from_school(kind, source)
        elif raw_payload:
            import json

            try:
                payload = json.loads(raw_payload)
            except ValueError:
                messages.error(request, "That payload is not valid JSON.")
                return redirect("group_template_list")
        else:
            messages.error(
                request,
                "Pick a source school to capture the current configuration, "
                "or paste a payload.")
            return redirect("group_template_list")

        template, created = GroupTemplate.objects.update_or_create(
            organisation=organisation, kind=kind, name=name,
            defaults={
                "description": description,
                "payload": payload,
                "source_school": source,
                "created_by": request.user,
                "status": "published",
            },
        )
        _audit(request, organisation, source,
               f"{'Created' if created else 'Updated'} group template "
               f"{template.name} ({template.get_kind_display()})",
               action_type="template")
        messages.success(request, f"Template “{name}” saved.")
        return redirect("group_template_preview", template_id=template.pk)

    templates = list(
        GroupTemplate.objects.filter(organisation=organisation)
        .select_related("source_school", "created_by"))
    push_counts = dict(
        GroupTemplatePush.objects.filter(template__organisation=organisation)
        .values_list("template_id").annotate(n=Count("id")))
    for template in templates:
        template.push_count = push_counts.get(template.pk, 0)
    return render(request, "results/organisation/group_templates.html", {
        "organisation": organisation,
        "role_label": ctx.membership.get_role_display(),
        "templates": templates,
        "kinds": GroupTemplate.KINDS,
        "kind_meta": group_templates.KIND_META,
        "schools": organisation.schools.order_by("name"),
        "recent_pushes": (
            GroupTemplatePush.objects
            .filter(template__organisation=organisation)
            .select_related("template", "school", "pushed_by")[:20]),
    })


@login_required
def group_template_preview(request, template_id):
    """Show the diff for one school, then push it after confirmation."""
    ctx = _require_capability(request, tenant.CAP_PUSH_TEMPLATES)
    organisation = ctx.organisation
    template = get_object_or_404(
        GroupTemplate, pk=template_id, organisation=organisation)
    schools = list(organisation.schools.order_by("name"))

    if request.method == "POST":
        school_ids = request.POST.getlist("school_ids")
        confirm = request.POST.get("confirm") == "yes"
        overwrite = request.POST.get("overwrite") == "yes"
        if not confirm:
            messages.error(
                request,
                "Tick the confirmation box: nothing is written without it.")
            return redirect("group_template_preview", template_id=template.pk)
        targets = [s for s in schools if str(s.pk) in school_ids]
        if not targets:
            messages.error(request, "Select at least one school.")
            return redirect("group_template_preview", template_id=template.pk)

        applied = skipped = failed = 0
        for school in targets:
            outcome = group_templates.apply_template(
                template, school, user=request.user, overwrite=overwrite)
            if outcome["result"] == "applied":
                applied += 1
            elif outcome["result"] == "skipped":
                skipped += 1
            else:
                failed += 1
                messages.error(request, f"{school.name}: {outcome['summary']}")
        _audit(request, organisation, None,
               f"Pushed {template.get_kind_display()} “{template.name}” to "
               f"{applied} school(s); {skipped} skipped; {failed} failed",
               action_type="template")
        if applied:
            messages.success(
                request,
                f"{applied} school(s) updated. "
                f"{skipped} skipped (school override).")
        return redirect("group_template_preview", template_id=template.pk)

    selected_id = request.GET.get("school") or (
        schools[0].pk if schools else None)
    selected = next(
        (s for s in schools if str(s.pk) == str(selected_id)), None)
    rows = group_templates.diff(
        template.kind, selected, template.payload) if selected else []
    overrides = {
        row.school_id: row for row in
        SchoolTemplateOverride.objects.filter(
            school__in=schools, kind=template.kind)
    }
    return render(request, "results/organisation/group_template_preview.html", {
        "organisation": organisation,
        "template": template,
        "kind_meta": group_templates.KIND_META.get(template.kind, {}),
        "schools": schools,
        "selected": selected,
        "rows": rows,
        "counts": group_templates.summarise(rows),
        "needs_attention": group_templates.needs_attention(rows),
        "overrides": overrides,
        "recent": (
            GroupTemplatePush.objects.filter(template=template)
            .select_related("school", "pushed_by")[:20]),
    })


# --------------------------------------------------------------- board pack
@login_required
def group_board_pack(request):
    """One-click PDF / Excel consolidated board pack (spec §9)."""
    ctx = _org_context(request)
    if not ctx.can_view_board_pack:
        raise PermissionDenied("Your group role cannot open the board pack.")
    organisation = ctx.organisation
    schools = tenant.group_schools_for(request.user)

    raw_date = (request.GET.get("as_of") or "").strip()
    on_date = None
    if raw_date:
        from datetime import date

        try:
            on_date = date.fromisoformat(raw_date)
        except ValueError:
            messages.error(request, "Use a date in YYYY-MM-DD form.")
            return redirect("group_board_pack")

    pack = group_reports.build_board_pack(
        organisation, schools, on_date=on_date, user=request.user)
    fmt = (request.GET.get("format") or "").lower()

    if fmt in ("pdf", "xlsx"):
        stamp = (on_date or timezone.localdate()).isoformat()
        if fmt == "pdf":
            from django.http import HttpResponse

            payload = group_reports.board_pack_pdf(pack)
            response = HttpResponse(payload, content_type="application/pdf")
            filename = f"board-pack-{stamp}.pdf"
        else:
            from django.http import HttpResponse

            payload = group_reports.board_pack_workbook(pack)
            response = HttpResponse(
                payload,
                content_type=("application/vnd.openxmlformats-officedocument"
                              ".spreadsheetml.sheet"))
            filename = f"board-pack-{stamp}.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "private, no-store"
        return response

    return render(request, "results/organisation/group_board_pack.html", {
        "organisation": organisation,
        "role_label": ctx.membership.get_role_display(),
        "pack": pack,
        "as_of": pack["as_of"],
        "rows": pack["rows"],
        "totals": pack["totals"],
    })


# --------------------------------------------------------------- benchmarks
@login_required
def group_benchmarks(request):
    ctx = _org_context(request)
    if not ctx.allows(tenant.CAP_VIEW_GROUP):
        raise PermissionDenied("Your group role cannot see benchmarks.")
    schools = tenant.group_schools_for(request.user)
    scorecard = group_reports.benchmark_scorecard(schools)
    page = _paginate(request, scorecard["rows"])
    return render(request, "results/organisation/group_benchmarks.html", {
        "organisation": ctx.organisation,
        "role_label": ctx.membership.get_role_display(),
        "rows": page,
        "page_obj": page,
        "medians": scorecard["medians"],
        "metrics": scorecard["metrics"],
        "as_of": scorecard["as_of"],
    })


# ------------------------------------------------- Control Tower health page
@control_tower_required
def organisation_health(request, pk):
    """Group health in the Control Tower: logins, freshness, approvals, jobs."""
    organisation = get_object_or_404(Organisation, pk=pk)
    health = group_reports.group_health(organisation)
    return render(request, "results/organisation/ct_health.html", {
        "organisation": organisation,
        "health": health,
        "rows": health["rows"],
        "as_of": health["as_of"],
    })
