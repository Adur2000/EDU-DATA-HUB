"""Control Tower — Tuition Management administration (platform owner only).

Reuses the existing Control Tower design system (``partials/ct_sidebar.html``,
``control_tower.css``), the existing entitlement/subscription/feature
infrastructure and the unified audit log. Nothing here fabricates data:
every metric is an aggregation over real rows, and every state change goes
through POST + CSRF + an audit entry with before/after state.

Guard policy mirrors ``ceo_school_control``: superuser or role ``ceo`` —
a school administrator never reaches these views regardless of URL.
"""

from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .audit import EVENT_TYPE_UPDATE, log_event
from .models import (
    AuditLog,
    School,
    SchoolControl,
    SchoolFeatureAccess,
    SchoolSubscription,
    TuitionEntitlement,
    TuitionRoomPayment,
    TuitionRoomStudent,
    TuitionRoomTeacher,
)
from .tuition_auth import entitlement_for, entitlement_map

_PAGE_SIZE = 25
_UPCOMING_DAYS = 30
#: "Recent tuition activity" is expandable and paginated — 15 events per page.
_ACTIVITY_PAGE = 15


# Access: every view below is wrapped with the existing
# ``control_tower_required`` decorator at the URL layer (superuser / ceo /
# super_admin) — same guard the other Control Tower pages use.


def _customer_queryset():
    """Schools that are tuition customers, with per-row aggregates.

    A customer is a school that has tuition records, an explicit entitlement
    row, or is a tuition-only tenant. All counts are computed in SQL
    (``Exists`` prefilter + ``distinct`` counts) — nothing is loaded into
    Python except the bounded page that is actually rendered.
    """
    return School.objects.annotate(
        has_students=Exists(
            TuitionRoomStudent.objects.filter(school=OuterRef("pk"))),
        has_tutors=Exists(
            TuitionRoomTeacher.objects.filter(school=OuterRef("pk"))),
        has_ent=Exists(
            TuitionEntitlement.objects.filter(school=OuterRef("pk"))),
        n_students=Count("tuition_room_students", distinct=True),
        n_tutors=Count("tuition_room_teachers", distinct=True),
        n_sessions=Count("tuition_sessions", distinct=True),
    ).filter(
        Q(has_students=True) | Q(has_tutors=True) | Q(has_ent=True)
        | Q(tenant_mode="tuition_only")
    )


def _platform_metrics(customers):
    """Aggregate metrics over the customer base (SQL-side counts plus one
    pass over the typically small entitlement table for status nuances)."""
    today = timezone.localdate()
    soon = today + timedelta(days=_UPCOMING_DAYS)

    ents = list(TuitionEntitlement.objects.filter(
        school__in=customers.values("pk")))

    active = [e for e in ents if e.allows_access() and e.status in ("active", "trial")]
    trials = [e for e in active if e.status == "trial"]
    expired = [e for e in ents if e.effective_status() == "expired"]
    suspended_rows = [e for e in ents if e.status == "suspended"]

    suspended_schools = SchoolControl.objects.filter(
        is_suspended=True, school__in=customers.values("pk")).count()
    tuition_only = customers.filter(tenant_mode="tuition_only").count()
    full_school_on = customers.filter(
        tenant_mode="full_school",
        schoolfeatureaccess__tuition=True,
    ).count()

    # Legacy grandfathered = customers with NO entitlement row that are
    # still allowed under the legacy rule (tuition_only already counted
    # separately above; here we count full-school ones).
    ent_school_ids = {e.school_id for e in ents}
    legacy_full = [
        s for s in customers.filter(tenant_mode="full_school")
        if s.pk not in ent_school_ids
    ]
    legacy_allowed = sum(
        1 for s in legacy_full if entitlement_for(s)["allowed"])

    renewals = [e for e in active
                if e.end_date and today <= e.end_date <= soon]

    return {
        "total_customers": customers.count(),
        "active_entitlements": len(active),
        "legacy_allowed": legacy_allowed,
        "trials": len(trials),
        "expired": len(expired),
        "suspended": len(suspended_rows) + suspended_schools,
        "full_school_on": full_school_on,
        "tuition_only": tuition_only,
        "students_total": TuitionRoomStudent.objects.filter(
            school__in=customers.values("pk")).count(),
        "tutors_total": TuitionRoomTeacher.objects.filter(
            school__in=customers.values("pk")).count(),
        "renewals_soon": len(renewals),
        "renewals": sorted(renewals, key=lambda e: e.end_date)[:8],
        "has_explicit_entitlements": bool(ents),
    }


def _activity_queryset():
    """Tuition-related administrative events, newest first.

    Feeds the expandable "Recent tuition activity" card, which paginates it
    (``_ACTIVITY_PAGE`` per page) instead of dumping the whole feed on the
    overview page.
    """
    return AuditLog.objects.filter(
        Q(module="tuition")
        | Q(model_name__in=("TuitionEntitlement", "TuitionRoomPayment"))
    ).select_related("user", "school").order_by("-timestamp")


def _filtered_customers(params):
    """Filter the customer list. DB-side where possible; the final status
    filter runs on the bulk-computed entitlement map (still bounded to the
    candidate schools, one query for entitlements + three for the rest)."""
    qs = _customer_queryset().order_by("name")

    ctype = (params.get("type") or "").strip()
    if ctype in ("full_school", "tuition_only"):
        qs = qs.filter(tenant_mode=ctype)

    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))

    schools = list(qs)
    ids = [s.pk for s in schools]
    ent_rows = TuitionEntitlement.objects.filter(school_id__in=ids)
    ent_by_school = {e.school_id: e for e in ent_rows}
    states = entitlement_map(schools)
    sub_map = {s.school_id: s for s in
               SchoolSubscription.objects.filter(school_id__in=ids)}

    status_f = (params.get("status") or "").strip()
    plan_f = (params.get("plan") or "").strip()
    expiry_f = (params.get("expiry") or "").strip()
    today = timezone.localdate()

    rows = []
    for s in schools:
        state = states.get(s.pk) or {}
        status = state.get("status", "legacy")
        ent = ent_by_school.get(s.pk)
        sub = sub_map.get(s.pk)
        end_date = ent.end_date if ent else None
        plan = ent.plan if ent else (sub.plan_type if sub else "")

        if status_f and status != status_f:
            continue
        if plan_f and plan != plan_f:
            continue
        if expiry_f in ("30", "90"):
            window = int(expiry_f)
            if not (end_date and today <= end_date <= today + timedelta(days=window)):
                continue
        elif expiry_f == "none" and end_date:
            continue

        rows.append({
            "school": s,
            "ent": ent,
            "state": state,
            "status": status,
            "sub": sub,
            "plan": plan,
            "end_date": end_date,
        })
    return rows


def ct_tuition_home(request):
    """Overview + searchable customer table."""
    customers = _customer_queryset()
    metrics = _platform_metrics(customers)
    rows = _filtered_customers(request.GET)
    page = Paginator(rows, _PAGE_SIZE).get_page(request.GET.get("page"))
    # Expandable activity card: 15 events per page, its own pager so paging
    # the feed never disturbs the customer table's pager.
    activity = Paginator(_activity_queryset(), _ACTIVITY_PAGE).get_page(
        request.GET.get("act_page"))
    # Query-string prefix for the feed's pager: keep the customer filters,
    # drop both pager keys so the two lists never fight over each other.
    qp = request.GET.copy()
    qp.pop("page", None)
    qp.pop("act_page", None)
    activity_qs = qp.urlencode()

    return render(request, "results/ct_tuition.html", {
        "metrics": metrics,
        "page": page,
        "activity": activity,
        "activity_open": bool(request.GET.get("act_page")),
        "activity_qs": activity_qs,
        "filters": request.GET,
        "status_choices": TuitionEntitlement.STATUS_CHOICES,
        "plan_types": SchoolSubscription.PLAN_TYPES,
        "customer_types": (("full_school", "Full-school add-on"),
                           ("tuition_only", "Tuition-only")),
        "expiry_choices": (("30", f"Renews within {_UPCOMING_DAYS} days"),
                           ("90", "Renews within 90 days"),
                           ("none", "No expiry date")),
    })


def ct_tuition_detail(request, school_id):
    """One customer: configuration, entitlement, subscription, recent events."""
    school = get_object_or_404(School, pk=school_id)
    ent = TuitionEntitlement.objects.filter(school=school).first()
    state = entitlement_for(school)
    sub = SchoolSubscription.objects.filter(school=school).first()
    feature = SchoolFeatureAccess.objects.filter(school=school).first()
    control = SchoolControl.objects.filter(school=school).first()

    from django.db.models import Sum as _Sum

    pay = TuitionRoomPayment.objects.filter(school=school).aggregate(
        n=Count("pk"), total=_Sum("amount"))
    stats = {
        "students": school.tuition_room_students.count(),
        "tutors": school.tuition_room_teachers.count(),
        "sessions": school.tuition_sessions.count(),
        "links": school.tuition_room_students.filter(
            user_links__isnull=False).distinct().count(),
        "payments": pay["n"] or 0,
        "payments_total": pay["total"] or 0,
    }
    events = AuditLog.objects.filter(school=school).filter(
        Q(module="tuition") | Q(model_name__in=(
            "TuitionEntitlement", "TuitionRoomPayment", "SchoolFeatureAccess"))
    ).select_related("user").order_by("-timestamp")[:20]

    return render(request, "results/ct_tuition_detail.html", {
        "school": school,
        "ent": ent,
        "state": state,
        "sub": sub,
        "feature": feature,
        "feature_on": (feature.tuition if feature is not None else True),
        "control": control,
        "stats": stats,
        "events": events,
        "status_choices": TuitionEntitlement.STATUS_CHOICES,
        "plan_choices": TuitionEntitlement.PLAN_CHOICES,
    })


def ct_tuition_entitlement(request, school_id):
    """POST-only entitlement management (activation, trial, suspension…)."""
    if request.method != "POST":
        return redirect("ct_tuition_detail", school_id=school_id)

    school = get_object_or_404(School, pk=school_id)
    action = (request.POST.get("status") or "").strip()
    plan = (request.POST.get("plan") or "standard").strip()
    reason = (request.POST.get("reason") or "").strip()
    back = redirect("ct_tuition_detail", school_id=school_id)

    valid = dict(TuitionEntitlement.STATUS_CHOICES)
    if action not in valid:
        messages.error(request, "Unknown entitlement status.")
        return back

    # High-impact operations demand an explicit reason (audited below).
    if action in ("suspended", "disabled") and not reason:
        messages.error(
            request,
            "A reason is required to suspend or disable Tuition Management.",
        )
        return back

    import datetime as _dt
    start_raw = (request.POST.get("start_date") or "").strip()
    end_raw = (request.POST.get("end_date") or "").strip()

    def _parse(raw):
        if not raw:
            return None
        try:
            return _dt.date.fromisoformat(raw)
        except ValueError:
            return None

    # The row starts at its model default ("disabled") so the audit's
    # before-state is truthful for first-time activations.
    ent, _created = TuitionEntitlement.objects.get_or_create(school=school)
    before = {"status": ent.status, "plan": ent.plan,
              "start_date": str(ent.start_date), "end_date": str(ent.end_date)}

    ent.status = action
    if plan in dict(TuitionEntitlement.PLAN_CHOICES):
        ent.plan = plan
    if _parse(start_raw) is not None:
        ent.start_date = _parse(start_raw)
    elif ent.start_date is None:
        ent.start_date = timezone.localdate()
    if "end_date" in request.POST:
        ent.end_date = _parse(end_raw)
    ent.notes = reason[:255]
    ent.updated_by = request.user
    ent.save()

    after = {"status": ent.status, "plan": ent.plan,
             "start_date": str(ent.start_date), "end_date": str(ent.end_date)}

    row = log_event(
        request.user, school,
        f"Tuition entitlement → {valid[action]}"
        + (f" ({reason[:80]})" if reason else ""),
        action_type=EVENT_TYPE_UPDATE, module="tuition",
        model_name="TuitionEntitlement", object_id=ent.pk,
        details=reason[:200], request=request,
    )
    if row is not None:
        row.before = before
        row.after = after
        row.save(update_fields=["before", "after"])

    verb = {"active": "activated", "trial": "put on trial",
            "suspended": "suspended", "disabled": "disabled",
            "expired": "marked expired"}.get(action, "updated")
    messages.success(
        request,
        f"Tuition Management {verb} for {school.name}. The change is effective "
        "immediately across every tuition route, portal and background job.",
    )
    return back


def ct_tuition_feature(request, school_id):
    """POST-only toggle of the school-level Tuition module flag
    (``SchoolFeatureAccess.tuition``) — the legacy entitlement switch."""
    if request.method != "POST":
        return redirect("ct_tuition_detail", school_id=school_id)

    school = get_object_or_404(School, pk=school_id)
    wanted = request.POST.get("tuition") == "on"
    access, _created = SchoolFeatureAccess.objects.get_or_create(school=school)
    before = {"tuition": access.tuition}
    access.tuition = wanted
    access.save(update_fields=["tuition"])

    row = log_event(
        request.user, school,
        f"Tuition module {'enabled' if wanted else 'disabled'} for the school",
        action_type=EVENT_TYPE_UPDATE, module="tuition",
        model_name="SchoolFeatureAccess", object_id=access.pk, request=request,
    )
    if row is not None:
        row.before = before
        row.after = {"tuition": wanted}
        row.save(update_fields=["before", "after"])

    messages.success(
        request,
        f"Tuition module {'enabled' if wanted else 'disabled'} for {school.name}.",
    )
    return redirect("ct_tuition_detail", school_id=school_id)


def ct_tuition_branding(request, school_id):
    """Control Tower: manage one tenant's certificate branding.

    The school is resolved from the URL (an operator route already behind
    ``control_tower_required``); the tenant never posts its own school id.
    """
    from .tuition_cert_views import certificate_settings

    school = get_object_or_404(School, pk=school_id)
    return certificate_settings(request, school=school, ct=True)