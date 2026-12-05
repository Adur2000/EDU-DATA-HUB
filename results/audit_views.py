"""
Control Tower — per-school audit analytics.

Backed entirely by AuditLog (the unified stream written by
results.middleware.AuditMiddleware + explicit log_event calls):
  * /audit/                    overview: per-school KPI table + module usage
  * /audit/school/<id>/        drill-down for one school (who did what)
  * /audit/school/<id>/csv/    CSV export honouring the current filters
  * /audit/user/<id>/          one user's full timeline
"""
import csv
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Max, Q
from django.http import HttpResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.utils import timezone

from .audit import MODULE_LABELS, EVENT_TYPE_DOWNLOAD, EVENT_TYPE_UPLOAD, EVENT_TYPE_REPORT_CARD
from .models import AuditLog, School, User

_PAGE_SIZE = 50


def _ceo(user):
    return user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")


def _range(request):
    today = timezone.localdate()
    default_start = today - timezone.timedelta(days=30)
    start = request.GET.get("start") or default_start.isoformat()
    end = request.GET.get("end") or today.isoformat()
    try:
        start_d = timezone.datetime.fromisoformat(start).date()
    except ValueError:
        start_d = default_start
    try:
        end_d = timezone.datetime.fromisoformat(end).date()
    except ValueError:
        end_d = today
    if end_d < start_d:
        start_d, end_d = end_d, start_d
    return start_d, end_d


def _range_dt(start_d, end_d):
    from django.utils.timezone import make_aware
    return (
        make_aware(timezone.datetime(start_d.year, start_d.month, start_d.day, 0, 0, 0)),
        make_aware(timezone.datetime(end_d.year, end_d.month, end_d.day, 23, 59, 59)),
    )


def _filters_qs(request, start_d, end_d, school=None, user=None):
    dt0, dt1 = _range_dt(start_d, end_d)
    qs = AuditLog.objects.filter(timestamp__range=(dt0, dt1)).select_related("user", "school")
    if school is not None:
        qs = qs.filter(school=school)
    if user is not None:
        qs = qs.filter(user=user)
    module = request.GET.get("module", "").strip()
    if module:
        qs = qs.filter(module=module)
    role = request.GET.get("role", "").strip()
    if role:
        qs = qs.filter(actor_role=role)
    # Release 2 (spec §8.7): organisation, school, user, action and outcome.
    organisation = request.GET.get("organisation", "").strip()
    if organisation.isdigit():
        qs = qs.filter(organisation_id=int(organisation))
    school_ref = request.GET.get("school", "").strip()
    if school_ref.isdigit():
        qs = qs.filter(school_id=int(school_ref))
    user_ref = request.GET.get("user", "").strip()
    if user_ref.isdigit():
        qs = qs.filter(user_id=int(user_ref))
    outcome = request.GET.get("outcome", "").strip()
    if outcome:
        qs = qs.filter(outcome=outcome)
    action_type = request.GET.get("action_type", "").strip()
    if action_type:
        qs = qs.filter(action_type=action_type)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(action__icontains=q) | Q(action_details__icontains=q)
            | Q(user__username__icontains=q) | Q(user__first_name__icontains=q)
        )
    return qs


def _google_form_stats(school, start_d, end_d):
    """Google Forms admission tracking for one school in the audit range."""
    try:
        from modules.admissions.models import (
            AdmissionFormConnection, AdmissionSubmission,
        )
    except Exception:  # pragma: no cover - module is optional
        return None
    dt0, dt1 = _range_dt(start_d, end_d)
    connections = list(
        AdmissionFormConnection.objects.filter(school=school)
        .select_related("intake").order_by("-id")
    )
    submissions = AdmissionSubmission.objects.filter(
        school=school, received_at__range=(dt0, dt1))
    status_counts = {
        row["status"]: row["c"] for row in
        submissions.values("status").annotate(c=Count("id"))
    }
    recent = list(
        submissions.select_related("connection", "application")
        .order_by("-received_at")[:12]
    )
    active = sum(1 for c in connections if c.status == "active")
    accepting = sum(1 for c in connections if c.is_accepting_applications)
    return {
        "connections": connections,
        "connection_count": len(connections),
        "active_count": active,
        "accepting_count": accepting,
        "submissions": submissions.count(),
        "processed": status_counts.get("processed", 0),
        "reconciled": status_counts.get("reconciled", 0),
        "duplicates": status_counts.get("duplicate", 0),
        "failed": status_counts.get("failed", 0),
        "ignored": status_counts.get("ignored", 0),
        "recent": recent,
        "last_submission": max(
            (c.last_submission_at for c in connections if c.last_submission_at),
            default=None,
        ),
    }


def _page_url(request, **overrides):
    params = {
        k: request.GET[k] for k in request.GET.keys()
    }
    params.update(overrides)
    return "?" + urlencode(params)


@login_required
def audit_overview(request):
    if not _ceo(request.user):
        return redirect("activity_log")

    start_d, end_d = _range(request)
    qs = _filters_qs(request, start_d, end_d)

    # ── Per-school KPI rows (one annotate per metric, merged in Python) ──
    by_school = {}
    rows = (qs.values("school_id", "school__name")
            .annotate(total=Count("id")))
    for r in rows:
        if r["school_id"] is None:
            continue  # platform-level events (no school) — KPIs only
        by_school[r["school_id"]] = {
            "school_id": r["school_id"], "name": r["school__name"] or "—",
            "total": r["total"], "uploads": 0, "downloads": 0,
            "report_cards": 0, "logins": 0, "portal": 0, "actors": 0,
            "last": None,
        }
    extra = (qs.values("school_id", "action_type")
             .annotate(c=Count("id")))
    for r in extra:
        d = by_school.get(r["school_id"])
        if not d:
            continue
        at = r["action_type"]
        if at == EVENT_TYPE_UPLOAD:
            d["uploads"] = r["c"]
        elif at == EVENT_TYPE_DOWNLOAD:
            d["downloads"] = r["c"]
        elif at == EVENT_TYPE_REPORT_CARD:
            d["report_cards"] = r["c"]
        elif at == "login":
            d["logins"] = r["c"]
        elif at == "view":
            d["portal"] = r["c"] if False else d["portal"]
    portal_rows = (qs.filter(module="portal")
                   .values("school_id").annotate(c=Count("id")))
    for r in portal_rows:
        d = by_school.get(r["school_id"])
        if d:
            d["portal"] = r["c"]
    actor_rows = (qs.values("school_id").annotate(c=Count("user", distinct=True),
                                                  last=Max("timestamp")))
    for r in actor_rows:
        d = by_school.get(r["school_id"])
        if d:
            d["actors"] = r["c"]
            d["last"] = r["last"]

    school_rows = sorted(by_school.values(), key=lambda d: -d["total"])

    # ── Platform-wide module usage (all 26 sidebar modules + portal) ──
    module_rows = list(
        qs.exclude(module="").values("module").annotate(total=Count("id"))
        .order_by("-total")
    )
    for m in module_rows:
        m["label"] = MODULE_LABELS.get(m["module"], m["module"])

    # ── Platform KPIs ──
    kpis = {
        "total": qs.count(),
        "today": AuditLog.objects.filter(
            timestamp__date=timezone.localdate()).count(),
        "uploads": qs.filter(action_type=EVENT_TYPE_UPLOAD).count(),
        "downloads": qs.filter(action_type=EVENT_TYPE_DOWNLOAD).count(),
        "report_cards": qs.filter(action_type=EVENT_TYPE_REPORT_CARD).count(),
        "portal": qs.filter(module="portal").count(),
        "actors": qs.filter(user__isnull=False)
                    .values("user_id").distinct().count(),
    }

    from .models import Organisation

    schools = School.objects.all().order_by("name")
    return render(request, "results/audit/overview.html", {
        "organisations": Organisation.objects.order_by("name"),
        "kpis": kpis,
        "school_rows": school_rows,
        "module_rows": module_rows,
        "schools": schools,
        "start": start_d.isoformat(), "end": end_d.isoformat(),
        "f_module": request.GET.get("module", ""),
        "f_role": request.GET.get("role", ""),
        "f_organisation": request.GET.get("organisation", ""),
        "f_school": request.GET.get("school", ""),
        "f_outcome": request.GET.get("outcome", ""),
        "f_q": request.GET.get("q", ""),
        "roles": [c[0] for c in getattr(User, "ROLES", [])] or
                 ["admin", "teacher", "student", "parent"],
        "modules": sorted(MODULE_LABELS.items()),
    })


@login_required
def audit_school_detail(request, school_id):
    if not _ceo(request.user):
        return redirect("activity_log")
    school = get_object_or_404(School, pk=school_id)
    start_d, end_d = _range(request)
    qs = _filters_qs(request, start_d, end_d, school=school)

    # Actor summary: who did most, plus per-role split
    actors = list(
        qs.values("user_id", "user__username", "user__first_name",
                  "user__last_name", "user__role", "actor_role")
        .annotate(total=Count("id"), last=Max("timestamp"))
        .order_by("-total")[:100]
    )
    module_rows = list(
        qs.exclude(module="").values("module").annotate(total=Count("id"))
        .order_by("-total")
    )
    for m in module_rows:
        m["label"] = MODULE_LABELS.get(m["module"], m["module"])

    kpis = {
        "total": qs.count(),
        "uploads": qs.filter(action_type=EVENT_TYPE_UPLOAD).count(),
        "downloads": qs.filter(action_type=EVENT_TYPE_DOWNLOAD).count(),
        "report_cards": qs.filter(action_type=EVENT_TYPE_REPORT_CARD).count(),
        "portal": qs.filter(module="portal").count(),
        "logins": qs.filter(action_type="login").count(),
        "actors": qs.filter(user__isnull=False)
                    .values("user_id").distinct().count(),
    }

    logs_page = Paginator(qs.order_by("-timestamp"), _PAGE_SIZE).get_page(
        request.GET.get("page"))
    google_forms = _google_form_stats(school, start_d, end_d)

    base_qs = {"school": school_id, "start": start_d.isoformat(),
               "end": end_d.isoformat()}
    return render(request, "results/audit/school_detail.html", {
        "school": school,
        "kpis": kpis,
        "actors": actors,
        "module_rows": module_rows,
        "google_forms": google_forms,
        "logs": logs_page,
        "start": start_d.isoformat(), "end": end_d.isoformat(),
        "f_module": request.GET.get("module", ""),
        "f_role": request.GET.get("role", ""),
        "f_q": request.GET.get("q", ""),
        "roles": [c[0] for c in getattr(User, "ROLES", [])] or
                 ["admin", "teacher", "student", "parent"],
        "modules": sorted(MODULE_LABELS.items()),
        "csv_url": f"/audit/school/{school_id}/csv/?" + urlencode(
            {**base_qs, "module": request.GET.get("module", ""),
             "role": request.GET.get("role", ""), "q": request.GET.get("q", "")}),
    })


@login_required
def audit_school_csv(request, school_id):
    if not _ceo(request.user):
        return redirect("activity_log")
    school = get_object_or_404(School, pk=school_id)
    start_d, end_d = _range(request)
    qs = _filters_qs(request, start_d, end_d, school=school).order_by("-timestamp")

    resp = HttpResponse(content_type="text/csv")
    stamp = timezone.now().strftime("%Y%m%d_%H%M")
    resp["Content-Disposition"] = (
        f'attachment; filename="audit_{school.name.replace(" ", "_")}_{stamp}.csv"')
    w = csv.writer(resp)
    w.writerow(["Timestamp", "User", "Role", "Module", "Event", "Action",
                "Details", "IP"])
    for log in qs[:20000]:
        w.writerow([
            timezone.localtime(log.timestamp).strftime("%Y-%m-%d %H:%M:%S"),
            log.user.username if log.user else "system",
            log.actor_role or (log.user.role if log.user else ""),
            MODULE_LABELS.get(log.module, log.module),
            log.action_type or "",
            log.action,
            log.action_details or "",
            log.ip_address or "",
        ])
    return resp


@login_required
def audit_user_timeline(request, user_id):
    if not _ceo(request.user):
        return redirect("activity_log")
    user = get_object_or_404(User, pk=user_id)
    start_d, end_d = _range(request)
    dt0, dt1 = _range_dt(start_d, end_d)
    qs = (AuditLog.objects.filter(user=user, timestamp__range=(dt0, dt1))
          .select_related("school").order_by("-timestamp"))

    # Per-module + per-type mini stats for the header cards
    module_rows = list(
        qs.values("module").annotate(total=Count("id")).order_by("-total")[:12])
    for m in module_rows:
        m["label"] = MODULE_LABELS.get(m["module"], m["module"])
    type_rows = list(
        qs.values("action_type").annotate(total=Count("id")).order_by("-total"))

    logs_page = Paginator(qs, _PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "results/audit/user_timeline.html", {
        "subject": user,
        "module_rows": module_rows,
        "type_rows": type_rows,
        "logs": logs_page,
        "start": start_d.isoformat(), "end": end_d.isoformat(),
        "total": qs.count(),
    })
