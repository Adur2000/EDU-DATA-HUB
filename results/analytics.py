"""School analytics: KPI hero + decision sections + branded PDF exports.

Architecture (2026 revamp, approved):

* One section registry feeds BOTH the HTML dashboard and the PDF export, so
  what you see on screen is exactly what lands in the exported PDF — the two
  can never drift apart.
* Everything is a set-based aggregate (``values().annotate()``). The page
  never iterates raw Result/Attendance rows in Python, so it stays fast as
  data grows. The few per-learner joins (early warning, movers) run on
  grouped learner × exam aggregates, never on raw marks.
* A request computes only the ACTIVE tab plus the KPI hero, memoises shared
  aggregates for the request, and (outside tests) caches the result for a
  minute so repeat navigation is nearly free.
* Every section carries plain-language insights with real deltas — the
  dashboard answers "so what?", not just "how much?".
* Every section header has its own branded PDF export
  (``/analytics/export/pdf/?section=<key>``); without a section the same
  endpoint renders the full board pack.

URL names (unchanged): ``analytics_dashboard``, ``analytics_pdf``.
Filters (unchanged): term, exam, class, stream, compare + new tab, student.
"""
import hashlib
import json
import math
import re
import sys
import time
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection
from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import ExtractWeekDay, TruncMonth
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from urllib.parse import urlencode

from .grading import LEGACY_CBC_RULES, get_active_system
from .models import (
    AnalyticsView,
    Attendance,
    DisciplineRecord,
    Fee,
    Invoice,
    Result,
    SchoolClass,
    SchoolFeatureAccess,
    Student,
    TeacherAttendance,
)
from .report_exports import _link_callback
from .utils.school import get_school
from .views import _sidebar_perms, require_perm  # noqa: F811  (canonical gate)

#: Sections are memo-cached this long (seconds). Tests always recompute so
#: freshly-created fixtures are never masked by a warm cache.
CACHE_TTL = 60

#: The Custom-analytics preview renders at most this many table rows; the
#: catalogue itself is untouched, so exports and the live board stay complete.
PREVIEW_ROWS = 60

# ============================================================================
# Small display helpers
# ============================================================================
def _pct(num, den, nd=1):
    """Percentage with a zero-division guard."""
    if not den:
        return 0.0
    return round(num / den * 100, nd)


def _f(v, nd=1):
    return "—" if v is None else f"{v:.{nd}f}"


def _kes(v):
    """Kenyan-shilling compact money for KPI tiles/table cells."""
    v = float(v or 0)
    if abs(v) >= 1_000_000:
        return f"KES {v / 1_000_000:.1f}M"
    if abs(v) >= 1_000:
        return f"KES {v / 1_000:.0f}K"
    return f"KES {v:,.0f}"


def _cell(v, c="", bg=""):
    """One table cell: value + optional text colour / background colour."""
    return {"v": "" if v is None else str(v), "c": c or "", "bg": bg or ""}


def _delta(a, b, nd=1):
    """a − b, or None when either side is missing."""
    if a is None or b is None:
        return None
    return round(float(a) - float(b), nd)


def _chip(delta, good="up"):
    """KPI delta chip: tone is 'good'/'bad' relative to the metric direction."""
    if delta is None or delta == 0:
        return {"delta": None if delta is None else 0.0, "tone": "flat",
                "dir": "flat"}
    tone_good = (delta > 0 and good == "up") or (delta < 0 and good == "down")
    return {"delta": delta, "tone": "good" if tone_good else "bad",
            "dir": "up" if delta > 0 else "down"}


def _kpi(label, value, sub="", delta=None, good="up", raw=None):
    chip = _chip(delta, good)
    return {"label": label, "value": value, "sub": sub,
            "delta": chip["delta"], "tone": chip["tone"], "dir": chip["dir"],
            "raw": raw}


def _band(score):
    """Health-score band label + colour."""
    if score is None:
        return "No data", "#94a3b8"
    if score >= 80:
        return "Strong", "#16a34a"
    if score >= 65:
        return "Healthy", "#65a30d"
    if score >= 50:
        return "Watch", "#d97706"
    return "At Risk", "#dc2626"


def _heat(avg):
    """Discrete heat-map colours for a score cell (solid → PDF safe)."""
    if avg is None:
        return "", ""
    if avg >= 70:
        return "#dcfce7", "#166534"
    if avg >= 55:
        return "#ecfdf5", "#047857"
    if avg >= 45:
        return "#fffbeb", "#92400e"
    if avg >= 35:
        return "#ffedd5", "#9a3412"
    return "#fee2e2", "#991b1b"


def _grade_of(mark, rules):
    """Grade band for a mark using the same gap-fallback as the engine."""
    if mark is None or not rules:
        return None
    ordered = sorted(rules, key=lambda r: -r["min"])
    for r in ordered:
        if r["min"] <= mark <= r["max"]:
            return r
    below = [r for r in ordered if r["max"] <= mark]
    return max(below, key=lambda r: r["max"]) if below else None


def _rules_and_pass(school):
    """Effective grade bands: [{code,name,min,max,color,points,is_pass}].

    Uses the school's active system, falling back to the legacy CBC scale —
    the same resolution ``calculate_grade`` uses, so numbers on this page
    always match report cards.
    """
    system = get_active_system(school)
    if system is not None:
        return [
            {"code": r.grade_code, "name": r.grade_name or r.grade_code,
             "min": float(r.min_mark), "max": float(r.max_mark),
             "color": r.color or "#6b7280", "points": r.points,
             "is_pass": bool(r.is_pass)}
            for r in system.rules.order_by("-min_mark")
        ]
    return [
        {"code": code, "name": name, "min": float(mn), "max": float(mx),
         "color": color, "points": pts, "is_pass": bool(is_pass)}
        for mn, mx, code, name, pts, _remark, is_pass, color in LEGACY_CBC_RULES
    ]


def _legend(rules):
    return [
        {"grade_code": r["code"], "grade_name": r["name"],
         "min_mark": r["min"], "max_mark": r["max"],
         "range": f"{r['min']:g}–{r['max']:g}",
         "points": r["points"], "color": r["color"], "is_pass": r["is_pass"]}
        for r in rules
    ]


def _rules_map(rules):
    return {r["code"]: r["color"] for r in rules}


def _grade_cell(mark, rules):
    band = _grade_of(mark, rules)
    if band is None:
        return _cell("—")
    return _cell(band["code"], c=band["color"])


def _j(payload):
    """JSON safe for inline <script> embedding."""
    return (json.dumps(payload, allow_nan=False)
            .replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))


def _cache_enabled():
    return not (getattr(settings, "RUNNING_TESTS", False) or "test" in sys.argv)


def _cache_get(key):
    if not _cache_enabled():
        return None
    return cache.get(key)


def _cache_set(key, value):
    if _cache_enabled():
        cache.set(key, value, CACHE_TTL)


# ============================================================================
# Saved board views ("Modify Analytics")
# ============================================================================
MY_VIEW_NAME = "My view"


def _can_edit_school(user):
    """Only school leadership may change the board everyone sees."""
    return getattr(user, "role", "") in ("ceo", "super_admin", "admin")


def _clean_config(raw):
    """Coerce a saved JSON config into the three preference buckets.

    The fields can be hand-edited in the database, so every value is checked
    and bounded before it reaches a query or a template.
    """
    raw = raw if isinstance(raw, dict) else {}
    hidden = {str(k) for k in (raw.get("hidden_sections") or []) if str(k)}
    extras = {str(k) for k in (raw.get("extra_modules") or [])
              if str(k) in _EXTRA_SECTIONS}
    columns = {}
    raw_cols = raw.get("hidden_columns")
    if isinstance(raw_cols, dict):
        for key, cols in raw_cols.items():
            if not isinstance(cols, (list, tuple)):
                continue
            nums = {int(c) for c in cols
                    if isinstance(c, int) or str(c).isdigit()}
            if nums and str(key) not in _EXTRA_SECTIONS:
                columns[str(key)] = nums
    return {"hidden_sections": hidden, "hidden_columns": columns,
            "extra_modules": extras}


def _feature_config(feature):
    return _clean_config({
        "hidden_sections": getattr(feature, "analytics_hidden_sections", None),
        "hidden_columns": getattr(feature, "analytics_hidden_columns", None),
        "extra_modules": getattr(feature, "analytics_extra_modules", None),
    })


def _my_view(school, user):
    if not school or not getattr(user, "is_authenticated", False):
        return None
    return (AnalyticsView.objects
            .filter(school=school, owner=user, name=MY_VIEW_NAME)
            .first())


def _accessible_views(request, school):
    """Views the caller may open: their own plus anything shared."""
    if not school:
        return AnalyticsView.objects.none()
    return (AnalyticsView.objects.filter(school=school)
            .filter(Q(owner=request.user) | Q(is_shared=True))
            .select_related("owner"))


def _view_from_token(request, school, token):
    """Resolve a view id/`my`/`school` token to a row the caller can open."""
    token = (token or "").strip()
    if not school or token in ("", "school"):
        return None
    if token == "my":
        return _my_view(school, request.user)
    if token.isdigit():
        return _accessible_views(request, school).filter(pk=int(token)).first()
    return None


def _resolve_view(request, school):
    """(view_or_None, token) for the current request.

    ``token`` stays ``my`` even before the first save (the row is created on
    save), so the settings UI can show the user's layer immediately.
    """
    token = (request.GET.get("view") or request.POST.get("view") or "").strip()
    if not school:
        return None, "school"
    if token == "":
        # Once a user has saved a personal board, it becomes their default.
        mine = _my_view(school, request.user)
        return (mine, "my") if mine is not None else (None, "school")
    if token == "school":
        return None, "school"
    if token == "my":
        return _my_view(school, request.user), "my"
    if token.isdigit():
        view = _accessible_views(request, school).filter(pk=int(token)).first()
        if view is not None:
            return view, str(view.pk)
    return None, "school"


def _config_json(config):
    """JSON-safe copy of a config (sets are not serialisable)."""
    return {
        "hidden_sections": sorted(config.get("hidden_sections") or []),
        "hidden_columns": {str(k): sorted(v) for k, v in
                           (config.get("hidden_columns") or {}).items()},
        "extra_modules": sorted(config.get("extra_modules") or []),
    }


def _updated_label(view):
    """Short, human stamp for the Saved reports list."""
    if view is None or not getattr(view, "updated_at", None):
        return ""
    local = timezone.localtime(view.updated_at)
    if local.date() == timezone.localdate():
        return f"Updated today at {local:%H:%M}"
    return f"Updated {local.day} {local:%b %Y}"


def _owner_label(view):
    if view is None or not view.owner:
        return ""
    full = view.owner.get_full_name()
    return full or view.owner.username


def _view_options(request, school):
    """Rows for the Viewing selector (personal + shared + school default)."""
    mine = _my_view(school, request.user)
    options = [{"id": "my", "label": MY_VIEW_NAME, "kind": "my",
                "shared": False, "exists": bool(mine),
                "scope_label": "Private", "owner": "",
                "updated_label": (_updated_label(mine) if mine else
                                  "Not customised yet")},
               {"id": "school", "label": "School default", "kind": "school",
                "shared": True, "exists": True, "scope_label": "School-wide",
                "owner": "Everyone", "updated_label": "The shared starting point"}]
    for view in _accessible_views(request, school).order_by("-updated_at"):
        # The personal layer is represented by the synthetic "My view" row.
        if view.name == MY_VIEW_NAME:
            continue
        options.append({
            "id": str(view.pk),
            "label": view.name,
            "kind": "shared" if view.owner_id != getattr(request.user, "id", None) else "custom",
            "shared": view.is_shared,
            "exists": True,
            "owner": _owner_label(view),
            "scope_label": "Shared" if view.is_shared else "Private",
            "updated_label": _updated_label(view),
        })
    return options


# ============================================================================
# Scope
# ============================================================================
def _scope(request):
    """(school, results, feature, filters) — school-tenanted and filter-bound.

    Result rows are ALWAYS pinned to the caller's school before any request
    filter is applied, so a crafted ``?class=``/``?exam=`` id from another
    school can never widen the scope (it can only narrow within it).
    """
    user = request.user
    school = get_school(user)
    if school is None:
        results = Result.objects.none()
    else:
        results = Result.objects.filter(student__school=school)

    f = {
        "term": (request.GET.get("term") or "").strip()[:40],
        "exam": (request.GET.get("exam") or "").strip()[:20],
        "class": (request.GET.get("class") or "").strip()[:20],
        "stream": (request.GET.get("stream") or "").strip()[:40],
        "compare": (request.GET.get("compare") or "").strip()[:10],
        "tab": (request.GET.get("tab") or "").strip()[:24],
        "student": (request.GET.get("student") or "").strip()[:20],
    }
    if f["term"]:
        results = results.filter(exam__term__name=f["term"])
    if f["exam"]:
        results = results.filter(exam_id=f["exam"])
    if f["class"]:
        results = results.filter(student__student_class_id=f["class"])
    if f["stream"]:
        results = results.filter(student__student_class__stream__name=f["stream"])

    feature = SchoolFeatureAccess.objects.filter(school=school).first() if school else None
    return school, results, feature, f


def _build_ctx(request, school, results, feature, f):
    perms = _sidebar_perms(request.user)
    rules = _rules_and_pass(school)
    pass_marks = [r["min"] for r in rules if r["is_pass"]]
    pass_mark = min(pass_marks) if pass_marks else None

    # "Modify Analytics" preferences come from the selected saved view, or
    # from the school's feature row when no view is selected. Defensive
    # coercion: JSON could hold anything after a manual edit.
    selected_view, view_token = _resolve_view(request, school)
    config = (_clean_config(selected_view.config) if selected_view is not None
              else _feature_config(feature))

    return {
        "request": request,
        "user": request.user,
        "school": school,
        "results": results,
        "feature": feature,
        "f": f,
        "perms": perms,
        "rules": rules,
        "legend": _legend(rules),
        "rules_map": _rules_map(rules),
        "pass_mark": pass_mark,
        "hidden_sections": config["hidden_sections"],
        "hidden_columns": config["hidden_columns"],
        "extra_modules": config["extra_modules"],
        "view": selected_view,
        "view_token": view_token,
        "view_scope": ("my" if view_token == "my" else
                       "school" if selected_view is None else
                       "my" if selected_view.owner_id == request.user.id else "shared"),
        "_memo": {},
    }


# --------------------------------------------------------------- shared data
def _per_exam(ctx):
    """Latest-first per-exam aggregates for the current scope (1 query).

    Feeds the KPI hero deltas AND the exam-trend section — one pass.
    """
    if "per_exam" in ctx["_memo"]:
        return ctx["_memo"]["per_exam"]
    pm = ctx["pass_mark"]
    ann = {"avg": Avg("marks"), "marked": Count("id", filter=Q(marks__isnull=False))}
    if pm is not None:
        ann["passed"] = Count("id", filter=Q(marks__gte=pm))
    rows = list(
        ctx["results"]
        .values("exam_id", "exam__name", "exam__year", "exam__term__name")
        .annotate(**ann)
        .order_by("-exam__year", "-exam_id")
    )
    out = []
    for r in rows:
        marked = r["marked"]
        out.append({
            "exam_id": r["exam_id"],
            "name": r["exam__name"] or "Exam",
            "year": r["exam__year"],
            "term": r["exam__term__name"] or "",
            "avg": round(r["avg"], 1) if r["avg"] is not None else None,
            "marked": marked,
            "pass_rate": _pct(r.get("passed", 0), marked) if pm is not None else None,
        })
    ctx["_memo"]["per_exam"] = out
    return out


def _student_exam_avgs(ctx):
    """Learner × exam averages (1 grouped query, not raw marks)."""
    if "student_avgs" in ctx["_memo"]:
        return ctx["_memo"]["student_avgs"]
    rows = list(
        ctx["results"]
        .values("student_id", "student__name", "student__student_class__name",
                "exam_id", "exam__year")
        .annotate(avg=Avg("marks"))
    )
    exam_ids = {r["exam_id"]: (r["exam__year"] or 0) for r in rows}
    exam_order = sorted(exam_ids, key=lambda e: (-exam_ids[e], -e))
    by_student = {}
    for r in rows:
        s = by_student.setdefault(r["student_id"], {
            "name": r["student__name"] or "Learner",
            "cls": r["student__student_class__name"] or "—",
            "exams": {},
        })
        s["exams"][r["exam_id"]] = round(r["avg"], 1) if r["avg"] is not None else None
    out = {"by_student": by_student, "exam_order": exam_order}
    ctx["_memo"]["student_avgs"] = out
    return out


def _att_students(ctx, days=90):
    """Per-learner attendance rates over N days (1 grouped query)."""
    key = f"att{days}"
    if key in ctx["_memo"]:
        return ctx["_memo"][key]
    start = timezone.localdate() - timedelta(days=days)
    f = ctx["f"]
    qs = Attendance.objects.filter(student__school=ctx["school"], date__gte=start)
    if ctx["school"] is None:
        qs = Attendance.objects.none()
    if f["class"]:
        qs = qs.filter(student__student_class_id=f["class"])
    if f["stream"]:
        qs = qs.filter(student__student_class__stream__name=f["stream"])
    rows = qs.values("student_id", "student__name", "student__student_class__name").annotate(
        total=Count("id"),
        present=Count("id", filter=Q(status="Present")),
    )
    out = {
        r["student_id"]: {
            "name": r["student__name"] or "Learner",
            "cls": r["student__student_class__name"] or "—",
            "total": r["total"], "present": r["present"],
            "rate": _pct(r["present"], r["total"]),
        }
        for r in rows
    }
    ctx["_memo"][key] = out
    return out


def _base_attendance(ctx):
    qs = Attendance.objects.filter(student__school=ctx["school"])
    if ctx["school"] is None:
        return Attendance.objects.none()
    f = ctx["f"]
    if f["class"]:
        qs = qs.filter(student__student_class_id=f["class"])
    if f["stream"]:
        qs = qs.filter(student__student_class__stream__name=f["stream"])
    return qs


def _base_invoices(ctx):
    qs = Invoice.objects.filter(school=ctx["school"])
    f = ctx["f"]
    if f["term"]:
        qs = qs.filter(term=f["term"])
    if f["class"]:
        qs = qs.filter(student__student_class_id=f["class"])
    if f["stream"]:
        qs = qs.filter(student__student_class__stream__name=f["stream"])
    return qs


def _base_fees(ctx):
    qs = Fee.objects.filter(school=ctx["school"])
    f = ctx["f"]
    if f["term"]:
        qs = qs.filter(term=f["term"])
    if f["class"]:
        qs = qs.filter(student__student_class_id=f["class"])
    if f["stream"]:
        qs = qs.filter(student__student_class__stream__name=f["stream"])
    return qs


def _base_discipline(ctx):
    qs = DisciplineRecord.objects.filter(school=ctx["school"])
    if ctx["school"] is None:
        return DisciplineRecord.objects.none()
    f = ctx["f"]
    if f["class"]:
        qs = qs.filter(student__student_class_id=f["class"])
    if f["stream"]:
        qs = qs.filter(student__student_class__stream__name=f["stream"])
    return qs


# ============================================================================
# KPI hero — six headline tiles, ~5 queries
# ============================================================================
def compute_kpis(ctx):
    """([kpi...], raw_dict) — memoised; raw feeds the Health Score tab."""
    if "kpi" in ctx["_memo"]:
        return ctx["_memo"]["kpi"]
    if ctx["school"] is None:
        ctx["_memo"]["kpi"] = ([], {})
        return ctx["_memo"]["kpi"]

    rules = ctx["rules"]
    school = ctx["school"]
    today = timezone.localdate()
    raw = {}

    # 1) Mean + pass rate, with deltas vs the previous exam (1 query)
    per_exam = _per_exam(ctx)
    latest = per_exam[0] if per_exam else None
    prev = per_exam[1] if len(per_exam) > 1 else None
    mean = latest["avg"] if latest else None
    raw["mean"] = mean
    raw["mean_delta"] = _delta(latest["avg"], prev["avg"]) if latest and prev else None
    mean_chip = _chip(raw["mean_delta"], "up")
    band = _grade_of(mean, rules)
    mean_kpi = _kpi(
        "Mean Score", f"{_f(mean)}%" if mean is not None else "—",
        (f"Grade {band['code']} · " if band else "") + f"{latest['marked'] if latest else 0} marks recorded",
        delta=mean_chip["delta"], good="up", raw=mean,
    )
    mean_kpi["tone"], mean_kpi["dir"] = mean_chip["tone"], mean_chip["dir"]

    pass_rate = latest["pass_rate"] if latest else None
    pass_delta = _delta(latest["pass_rate"], prev["pass_rate"]) if latest and prev else None
    pm = ctx["pass_mark"]
    pass_kpi = _kpi(
        "Pass Rate", f"{_f(pass_rate)}%" if pass_rate is not None else "—",
        (f"cut-off ≥ {pm:g}%" if pm is not None else "no pass cut-off configured"),
        delta=pass_delta, good="up", raw=pass_rate,
    )
    raw["pass"] = pass_rate

    # 2) Attendance 30d vs prior 30d (1 query)
    d30 = today - timedelta(days=29)
    d60 = today - timedelta(days=59)
    att = _base_attendance(ctx).filter(date__gte=d60).aggregate(
        p30=Count("id", filter=Q(date__gte=d30, status="Present")),
        t30=Count("id", filter=Q(date__gte=d30)),
        pprev=Count("id", filter=Q(date__lt=d30, status="Present")),
        tprev=Count("id", filter=Q(date__lt=d30)),
    )
    att_rate = _pct(att["p30"], att["t30"]) if att["t30"] else None
    att_prev = _pct(att["pprev"], att["tprev"]) if att["tprev"] else None
    raw["att"] = att_rate
    raw["att_delta"] = _delta(att_rate, att_prev) if att_prev else None
    att_kpi = _kpi(
        "Attendance (30d)", f"{_f(att_rate)}%" if att_rate is not None else "—",
        f"{att['p30']:,} present of {att['t30']:,} registers",
        delta=raw["att_delta"], good="up", raw=att_rate,
    )

    # 3) Fee collection (1 query)
    fee_agg = _base_invoices(ctx).aggregate(
        billed=Sum("grand_total"), paid=Sum("paid_amount"))
    billed = float(fee_agg["billed"] or 0)
    paid = float(fee_agg["paid"] or 0)
    collect = _pct(paid, billed) if billed else None
    raw["fees_pct"] = collect
    fee_kpi = _kpi(
        "Fee Collection", f"{_f(collect)}%" if collect is not None else "—",
        f"{_kes(paid)} of {_kes(billed)} billed",
        good="up", raw=collect,
    )

    # 4) Learners on roll (1 query)
    enrol = Student.objects.filter(school=school).aggregate(
        total=Count("id"),
        boys=Count("id", filter=Q(gender="Male")),
        girls=Count("id", filter=Q(gender="Female")),
    )
    raw["enrol"] = enrol["total"]
    enrol_kpi = _kpi(
        "Learners On Roll", f"{enrol['total']:,}",
        f"{enrol['boys']:,} boys · {enrol['girls']:,} girls",
        good="up", raw=enrol["total"],
    )

    # 5) Discipline index per 100 learners over 90 days (1 query)
    d90 = today - timedelta(days=89)
    d180 = today - timedelta(days=179)
    disc = DisciplineRecord.objects.filter(school=school, incident_date__gte=d180).aggregate(
        total=Count("id", filter=Q(incident_date__gte=d90)),
        open_n=Count("id", filter=Q(incident_date__gte=d90, status__iexact="open")),
        prev=Count("id", filter=Q(incident_date__lt=d90)),
    )
    idx = round(disc["total"] / enrol["total"] * 100, 1) if enrol["total"] else 0.0
    prev_idx = round(disc["prev"] / enrol["total"] * 100, 1) if enrol["total"] else 0.0
    raw["disc_idx"] = idx
    raw["incidents90"] = disc["total"]
    disc_kpi = _kpi(
        "Discipline Index", f"{_f(idx)} / 100",
        f"{disc['total']} cases in 90 days · {disc['open_n']} open",
        delta=_delta(idx, prev_idx), good="down", raw=idx,
    )

    kpis = [mean_kpi, pass_kpi, att_kpi, fee_kpi, enrol_kpi, disc_kpi]
    ctx["_memo"]["kpi"] = (kpis, raw)
    return ctx["_memo"]["kpi"]


def _trend_context(ctx):
    """Plain trend dicts (grading tests read trend[0]['level'])."""
    rules = ctx["rules"]
    out = []
    for e in _per_exam(ctx):
        band = _grade_of(e["avg"], rules)
        out.append({
            "exam": e["name"], "term": e["term"], "year": e["year"] or "—",
            "avg": e["avg"],
            "avg_s": f"{e['avg']:.1f}%" if e["avg"] is not None else "—",
            "pass_s": (f"{e['pass_rate']:.1f}%"
                       if e["pass_rate"] is not None else "—"),
            "n": e["marked"],
            "level": (band or {}).get("code", "") or "—",
        })
    return out


# ============================================================================
# Section helpers
# ============================================================================
def _sec(ctx, key, title, *, subtitle="", insights=None, headers=None,
         rows=None, chart=None, empty="No data in this scope yet."):
    headers = headers or []
    rows = rows or []
    return {
        "key": key,
        "title": title,
        "subtitle": subtitle,
        "insights": [i for i in (insights or []) if i],
        "headers": headers,
        "ncols": len(headers),
        "rows": rows,
        "chart": chart,
        "empty": empty,
    }


# ========================================================== ACADEMICS SECTIONS
def sec_exam_trend(ctx):
    per_exam = _per_exam(ctx)
    if not per_exam:
        return _sec(ctx, "exam_trend", "Exam Trend",
                    empty="No exams assessed yet.")
    rules = ctx["rules"]
    rows, labels, avgs, passes = [], [], [], []
    for e in reversed(per_exam[-12:]):
        band = _grade_of(e["avg"], rules)
        rows.append([
            _cell(e["name"]), _cell(e["term"] or "—"), _cell(e["year"] or "—"),
            _cell(_f(e["avg"]) + ("%" if e["avg"] is not None else "")),
            _cell(band["code"] if band else "—", c=band["color"] if band else ""),
            _cell(_f(e["pass_rate"]) + "%" if e["pass_rate"] is not None else "—"),
            _cell(f"{e['marked']:,}"),
        ])
        labels.append(f"{e['name']} ({e['year']})" if e["year"] else e["name"])
        avgs.append(e["avg"] or 0)
        passes.append(e["pass_rate"] or 0)
    insights = []
    if len(per_exam) >= 2:
        d = _delta(per_exam[0]["avg"], per_exam[-1]["avg"])
        if d is not None:
            verb = "climbed" if d >= 0 else "slid"
            insights.append(
                f"School average {verb} {abs(d):.1f} pts from "
                f"{per_exam[-1]['name']} ({_f(per_exam[-1]['avg'])}%) to "
                f"{per_exam[0]['name']} ({_f(per_exam[0]['avg'])}%).")
        pd = _delta(per_exam[0]["pass_rate"], per_exam[-1]["pass_rate"])
        if pd is not None:
            insights.append(
                f"Pass rate moved {pd:+.1f} pts across {len(per_exam)} exams on record.")
    else:
        insights.append("First exam on record — the trend line fills in as soon as the next exam is captured.")
    return _sec(
        ctx, "exam_trend", "Exam Trend",
        subtitle=f"{len(per_exam)} exams in scope",
        insights=insights,
        headers=["Exam", "Term", "Year", "Avg", "Grade", "Pass %", "Results"],
        rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Average %", "data": avgs, "color": "#4f46e5"},
            {"label": "Pass %", "data": passes, "type": "line", "color": "#10b981"},
        ]},
    )


def _grade_buckets(ctx, exam_ids):
    """Conditional counts per grade band per exam (1 query, no Python scan)."""
    rules = sorted(ctx["rules"], key=lambda r: r["min"])  # ascending
    ann = {}
    for ei, exid in enumerate(exam_ids):
        for i, b in enumerate(rules):
            q = Q(exam_id=exid, marks__gte=b["min"])
            if i < len(rules) - 1:
                q &= Q(marks__lt=rules[i + 1]["min"])
            ann[f"e{ei}_{i}"] = Count("id", filter=q)
    if not ann:
        return [], [], []
    agg = ctx["results"].filter(exam_id__in=exam_ids).aggregate(**ann)
    latest = [agg.get(f"e0_{i}", 0) for i in range(len(rules))]
    prev = [agg.get(f"e1_{i}", 0) for i in range(len(rules))] if len(exam_ids) > 1 else None
    return rules, latest, prev


def sec_grade_distribution(ctx):
    per_exam = _per_exam(ctx)
    exam_ids = [e["exam_id"] for e in per_exam[:2]]
    if not exam_ids:
        return _sec(ctx, "grade_distribution", "Grade Distribution",
                    empty="No marks captured yet.")
    rules, latest, prev = _grade_buckets(ctx, exam_ids)
    total = sum(latest) or 1
    total_prev = sum(prev) if prev else 0
    rows, labels, data_latest, data_prev = [], [], [], []
    passing_share = 0.0
    for i, b in enumerate(reversed(range(len(rules)))):  # display high → low
        b = len(rules) - 1 - i
        band = rules[b]
        share = _pct(latest[b], total)
        if band["is_pass"]:
            passing_share += share
        rows.append([
            _cell(f"{band['code']}  ({band['min']:g}–{band['max']:g})", c=band["color"]),
            _cell(f"{latest[b]:,}"),
            _cell(f"{share:.1f}%"),
            _cell(f"{_pct(prev[b], total_prev):.1f}%" if prev else "—"),
        ])
        labels.append(band["code"])
        data_latest.append(latest[b])
        data_prev.append(_pct(prev[b], total_prev) if prev and total_prev else 0)
    insights = [
        f"{passing_share:.0f}% of recorded marks sit in passing grades "
        f"(cut-off ≥ {ctx['pass_mark']:g}%)." if ctx["pass_mark"] is not None else "",
    ]
    if prev and total_prev:
        top_i = max(range(len(rules)), key=lambda i: latest[i])
        insights.append(
            f"{rules[top_i]['code']} is the most-awarded band with "
            f"{latest[top_i]:,} results ({_pct(latest[top_i], total):.0f}%).")
        prev_share = sum(_pct(prev[i], total_prev) for i in range(len(rules)) if rules[i]["is_pass"])
        insights.append(f"Passing-band share moved {passing_share - prev_share:+.1f} pts vs {per_exam[1]['name']}." if len(per_exam) > 1 else "")
    chart = {"type": "bar", "labels": labels, "datasets": [
        {"label": "Results", "data": data_latest, "color": "#4f46e5"}]}
    if prev:
        chart["datasets"].append(
            {"label": "Previous exam %", "data": data_prev, "type": "line", "color": "#f59e0b", "unit": "%"})
    return _sec(
        ctx, "grade_distribution", "Grade Distribution",
        subtitle=f"{per_exam[0]['name']} ({per_exam[0]['year']}) vs previous exam"
                 if len(per_exam) > 1 else per_exam[0]["name"],
        insights=insights,
        headers=["Grade", "Results", "Share", "Previous"],
        rows=rows, chart=chart,
        empty="No marks captured yet.",
    )


def _class_pivot(ctx):
    """{class: {latest, prev}} averages for the two latest exams (1 query)."""
    if "class_pivot" in ctx["_memo"]:
        return ctx["_memo"]["class_pivot"]
    ids = [e["exam_id"] for e in _per_exam(ctx)[:2]]
    pivot = {}
    if ids:
        rows = ctx["results"].filter(exam_id__in=ids).values(
            "student__student_class__name", "exam_id").annotate(
            avg=Avg("marks"), n=Count("id"))
        for r in rows:
            cls = r["student__student_class__name"] or "Unassigned"
            slot = pivot.setdefault(cls, {"latest": None, "prev": None, "n": 0})
            target = "latest" if r["exam_id"] == ids[0] else "prev"
            slot[target] = round(r["avg"], 1) if r["avg"] is not None else None
            if target == "latest":
                slot["n"] = r["n"]
    ctx["_memo"]["class_pivot"] = pivot
    return pivot


def sec_class_league(ctx):
    pivot = _class_pivot(ctx)
    if not pivot:
        return _sec(ctx, "class_league", "Class League Table",
                    empty="No class results in scope yet.")
    rules = ctx["rules"]
    ranked = sorted(
        [(c, v) for c, v in pivot.items() if v["latest"] is not None],
        key=lambda kv: -kv[1]["latest"])
    prev_sorted = sorted(
        [(c, v["prev"]) for c, v in pivot.items() if v["prev"] is not None],
        key=lambda kv: -kv[1])
    prev_rank = {c: i + 1 for i, (c, _v) in enumerate(prev_sorted)}
    rows, labels, data = [], [], []
    improved = 0
    for rank, (cls, v) in enumerate(ranked, start=1):
        pr = prev_rank.get(cls)
        if pr is not None:
            move = pr - rank
            if move > 0:
                improved += 1
            move_cell = _cell(f"▲ {move}" if move > 0 else (f"▼ {abs(move)}" if move < 0 else "—"),
                              c="#15803d" if move > 0 else ("#b91c1c" if move < 0 else ""))
        else:
            move_cell = _cell("new")
        rows.append([
            _cell(f"#{rank}"), _cell(cls), _cell(_f(v["latest"]) + "%"),
            _grade_cell(v["latest"], rules), _cell(f"{v['n']:,}"),
            _cell(f"#{pr}" if pr else "—"), move_cell,
        ])
        labels.append(cls)
        data.append(v["latest"])
    insights = []
    if ranked:
        gap = ranked[0][1]["latest"] - ranked[-1][1]["latest"]
        insights.append(
            f"{ranked[0][0]} leads at {_f(ranked[0][1]['latest'])}% — "
            f"{gap:.1f} pts ahead of {ranked[-1][0]}.")
        both = [c for c, v in pivot.items() if v["latest"] is not None and v["prev"] is not None]
        if both:
            up = sum(1 for c in both if pivot[c]["latest"] > (pivot[c]["prev"] or 0))
            insights.append(f"{up} of {len(both)} classes improved against the previous exam.")
    return _sec(
        ctx, "class_league", "Class League Table",
        subtitle="Ranked by average · movement vs previous exam",
        insights=insights,
        headers=["Rank", "Class", "Average", "Grade", "Results", "Prev", "Movement"],
        rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Average %", "data": data, "color": "#4f46e5"}],
            "options": {"indexAxis": "y", "unit": "%"}},
        empty="No class results in scope yet.",
    )


def _subject_stats_latest(ctx):
    """Per-subject avg/spread for the latest exam (1 query)."""
    if "subject_stats" in ctx["_memo"]:
        return ctx["_memo"]["subject_stats"]
    per_exam = _per_exam(ctx)
    stats = {}
    if per_exam:
        rows = ctx["results"].filter(exam_id=per_exam[0]["exam_id"]).values(
            "subject__name").annotate(
            avg=Avg("marks"), n=Count("id"),
            sumsq=Sum(F("marks") * F("marks")))
        for r in rows:
            name = r["subject__name"] or "Subject"
            avg = r["avg"] or 0
            var = max((r["sumsq"] or 0) / r["n"] - avg * avg, 0) if r["n"] else 0
            stats[name] = {"avg": round(avg, 1), "n": r["n"],
                           "spread": round(math.sqrt(var), 1)}
    ctx["_memo"]["subject_stats"] = stats
    return stats


def sec_subject_matrix(ctx):
    per_exam = _per_exam(ctx)
    if not per_exam:
        return _sec(ctx, "subject_matrix", "Subject × Class Heat Map",
                    empty="No subject results yet.")
    stats = _subject_stats_latest(ctx)
    top_subjects = sorted(stats, key=lambda s: -stats[s]["n"])[:8]
    rows_q = ctx["results"].filter(exam_id=per_exam[0]["exam_id"]).values(
        "student__student_class__name", "subject__name").annotate(avg=Avg("marks"))
    cells = {}
    classes = set()
    for r in rows_q:
        cls = r["student__student_class__name"] or "Unassigned"
        classes.add(cls)
        cells[(cls, r["subject__name"] or "Subject")] = r["avg"]
    if not classes:
        return _sec(ctx, "subject_matrix", "Subject × Class Heat Map",
                    empty="No subject results yet.")

    def cls_avg(c):
        vals = [cells.get((c, s)) for s in top_subjects if cells.get((c, s)) is not None]
        return sum(vals) / len(vals) if vals else -1

    ordered = sorted(classes, key=lambda c: -cls_avg(c))
    rows = []
    for c in ordered:
        row = [_cell(c)]
        for s in top_subjects:
            avg = cells.get((c, s))
            if avg is None:
                row.append(_cell("—"))
            else:
                bg, fg = _heat(avg)
                row.append(_cell(f"{avg:.0f}", c=fg, bg=bg))
        rows.append(row)
    insights = []
    if stats:
        best = max(stats, key=lambda s: stats[s]["avg"])
        worst = min(stats, key=lambda s: stats[s]["avg"])
        insights.append(f"Strongest subject: {best} ({_f(stats[best]['avg'])}%); weakest: {worst} ({_f(stats[worst]['avg'])}%).")
        if ordered and len(ordered) > 1:
            insights.append(f"{ordered[0]} consistently outperforms {ordered[-1]} across the common subjects shown.")
    return _sec(
        ctx, "subject_matrix", "Subject × Class Heat Map",
        subtitle=f"Latest exam · top {len(top_subjects)} subjects by entries",
        insights=insights,
        headers=["Class"] + top_subjects,
        rows=rows,
        empty="No subject results yet.",
    )


def sec_subject_strength(ctx):
    stats = _subject_stats_latest(ctx)
    if not stats:
        return _sec(ctx, "subject_strength", "Subject Strength & Consistency",
                    empty="No subject results yet.")
    rules = ctx["rules"]
    rows, labels, data = [], [], []
    for name in sorted(stats, key=lambda s: -stats[s]["avg"]):
        s = stats[name]
        spread = s["spread"]
        tag = "Tight" if spread < 8 else ("Steady" if spread <= 14 else "Uneven")
        tag_color = "#15803d" if tag == "Tight" else ("#b45309" if tag == "Steady" else "#b91c1c")
        rows.append([
            _cell(name), _cell(_f(s["avg"]) + "%"), _grade_cell(s["avg"], rules),
            _cell(f"±{spread:.1f}"), _cell(tag, c=tag_color), _cell(f"{s['n']:,}"),
        ])
        labels.append(name)
        data.append(s["avg"])
    ordered = sorted(stats, key=lambda s: -stats[s]["avg"])
    tight = min(stats, key=lambda s: stats[s]["spread"])
    insights = [
        f"{ordered[0]} is the strongest subject at {_f(stats[ordered[0]]['avg'])}%; "
        f"{ordered[-1]} trails at {_f(stats[ordered[-1]]['avg'])}%.",
        f"Most consistent teaching: {tight} (spread ±{stats[tight]['spread']:.1f} marks).",
    ]
    return _sec(
        ctx, "subject_strength", "Subject Strength & Consistency",
        subtitle="Average, grade and mark spread per subject (latest exam)",
        insights=insights,
        headers=["Subject", "Average", "Grade", "Spread", "Consistency", "Results"],
        rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Average %", "data": data, "color": "#0ea5e9"}],
            "options": {"indexAxis": "y", "unit": "%"}},
        empty="No subject results yet.",
    )


def sec_parity(ctx):
    per_exam = _per_exam(ctx)
    if not per_exam:
        return _sec(ctx, "parity", "Gender & Subject Parity",
                    empty="No results to compare yet.")
    rows_q = ctx["results"].filter(exam_id=per_exam[0]["exam_id"]).values(
        "subject__name", "student__gender").annotate(avg=Avg("marks"))
    pivot, genders = {}, set()
    for r in rows_q:
        s = r["subject__name"] or "Subject"
        g = r["student__gender"] or "Unspecified"
        genders.add(g)
        pivot.setdefault(s, {})[g] = round(r["avg"], 1) if r["avg"] is not None else None
    if not pivot:
        return _sec(ctx, "parity", "Gender & Subject Parity",
                    empty="No results to compare yet.")
    g_order = sorted(genders)
    labels_map = {"Male": "Boys", "Female": "Girls", "M": "Boys", "F": "Girls"}
    g_label = lambda g: labels_map.get(g, g)  # noqa: E731
    rows, headers, chart = [], ["Subject"] + [g_label(g) for g in g_order] + ["Gap"], {
        "type": "bar",
        "labels": sorted(pivot),
        "datasets": [],
    }
    for gi, g in enumerate(g_order):
        chart["datasets"].append({
            "label": g_label(g),
            "data": [pivot[s].get(g) or 0 for s in sorted(pivot)],
            "color": ["#4f46e5", "#f59e0b", "#10b981", "#94a3b8"][gi % 4],
            "unit": "%",
        })
    widest, worst_s, worst_gap = 0.0, "", 0.0
    for s in sorted(pivot):
        vals = [pivot[s][g] for g in g_order if pivot[s].get(g) is not None]
        row = [_cell(s)]
        for g in g_order:
            v = pivot[s].get(g)
            row.append(_cell(_f(v) + ("%" if v is not None else "")))
        if len(vals) >= 2:
            gap = round(max(vals) - min(vals), 1)
            col = "#15803d" if gap <= 3 else ("#b45309" if gap <= 8 else "#b91c1c")
            row.append(_cell(f"{gap:.1f}", c=col))
            if gap > widest:
                widest, worst_s, worst_gap = gap, s, gap
        else:
            row.append(_cell("—"))
        rows.append(row)
    insights = []
    overall = ctx["results"].filter(exam_id=per_exam[0]["exam_id"]).values(
        "student__gender").annotate(avg=Avg("marks"))
    ov = {r["student__gender"] or "Unspecified": round(r["avg"], 1)
          for r in overall if r["avg"] is not None}
    if len(ov) >= 2:
        hi, lo = max(ov.values()), min(ov.values())
        insights.append(f"School-wide average spans {hi - lo:.1f} pts between gender groups ({', '.join(f'{k} {v}%' for k, v in sorted(ov.items()))}).")
    if worst_s:
        insights.append(f"Widest subject gap: {worst_s} ({worst_gap:.1f} pts) — worth a look at teaching balance.")
    return _sec(
        ctx, "parity", "Gender & Subject Parity",
        subtitle="Per subject, latest exam · gap ≤ 3 pts is healthy",
        insights=insights, headers=headers, rows=rows, chart=chart,
        empty="No results to compare yet.",
    )


def _latest_student_rows(ctx):
    data = _student_exam_avgs(ctx)
    if not data["exam_order"]:
        return data, None, []
    latest = data["exam_order"][0]
    rows = [
        (sid, s, s["exams"].get(latest))
        for sid, s in data["by_student"].items()
        if s["exams"].get(latest) is not None
    ]
    rows.sort(key=lambda t: -(t[2] or 0))
    return data, latest, rows


def sec_top_performers(ctx):
    data, latest, rows = _latest_student_rows(ctx)
    if not rows:
        return _sec(ctx, "top_performers", "Top 10 Learners",
                    empty="No learner has results in the latest exam yet.")
    rules = ctx["rules"]
    table = []
    for i, (sid, s, avg) in enumerate(rows[:10], start=1):
        table.append([
            _cell(f"#{i}"), _cell(s["name"]), _cell(s["cls"]),
            _cell(_f(avg) + "%"), _grade_cell(avg, rules),
        ])
    top = rows[0]
    insights = [
        f"{top[1]['name']} tops the latest exam at {_f(top[2])}% "
        f"({top[1]['cls']}).",
        f"{len(rows)} learners sat the latest exam; the top 10 average "
        f"{_f(sum(r[2] for r in rows[:10]) / len(rows[:10]))}%.",
    ]
    return _sec(
        ctx, "top_performers", "Top 10 Learners",
        subtitle="Latest exam in scope", insights=insights,
        headers=["Rank", "Learner", "Class", "Average", "Grade"],
        rows=table, empty="No learner has results in the latest exam yet.",
    )


def sec_needs_attention(ctx):
    data, latest, rows = _latest_student_rows(ctx)
    if not rows:
        return _sec(ctx, "needs_attention", "Learners Needing Attention",
                    empty="No learner has results in the latest exam yet.")
    rules = ctx["rules"]
    pm = ctx["pass_mark"]
    table = []
    bottom = rows[-10:][::-1]
    for i, (sid, s, avg) in enumerate(bottom, start=1):
        col = "#b91c1c" if pm is not None and avg < pm else ""
        table.append([
            _cell(f"#{i}"), _cell(s["name"]), _cell(s["cls"]),
            _cell(_f(avg) + "%", c=col), _grade_cell(avg, rules),
        ])
    below = [r for r in rows if pm is not None and r[2] < pm]
    insights = [
        f"{len(below)} of {len(rows)} learners sit below the {pm:g}% pass cut-off."
        if pm is not None else f"{len(rows)} learners in the latest exam.",
        f"{bottom[0][1]['name']} ({_f(bottom[0][2])}%) should be first on the follow-up list."
        if bottom else "",
    ]
    return _sec(
        ctx, "needs_attention", "Learners Needing Attention",
        subtitle="Bottom 10 of the latest exam", insights=insights,
        headers=["#", "Learner", "Class", "Average", "Grade"],
        rows=table, empty="No learner has results in the latest exam yet.",
    )


def sec_movers(ctx):
    data = _student_exam_avgs(ctx)
    order = data["exam_order"]
    if len(order) < 2:
        return _sec(ctx, "movers", "Biggest Movers",
                    empty="Movers appear once a second exam exists.",
                    insights=[])
    latest, prev = order[0], order[1]
    changes = []
    for sid, s in data["by_student"].items():
        a, b = s["exams"].get(latest), s["exams"].get(prev)
        if a is not None and b is not None:
            changes.append((sid, s, round(a - b, 1), b, a))
    if not changes:
        return _sec(ctx, "movers", "Biggest Movers",
                    empty="No learner sat both of the two latest exams.")
    up = sorted(changes, key=lambda t: -t[2])[:10]
    down = sorted(changes, key=lambda t: t[2])[:10]
    rows = []
    for block in (up, down):
        for sid, s, d, b, a in block:
            col = "#15803d" if d >= 0 else "#b91c1c"
            rows.append([
                _cell(s["name"]), _cell(s["cls"]),
                _cell(_f(b) + "%"), _cell(_f(a) + "%"),
                _cell(f"{d:+.1f}", c=col),
            ])
    improved = sum(1 for t in changes if t[2] > 0)
    insights = [
        f"{improved} of {len(changes)} learners improved between "
        f"{[e['name'] for e in _per_exam(ctx)][1] if len(_per_exam(ctx)) > 1 else 'exams'} and the latest exam.",
        f"Best recovery: {up[0][1]['name']} ({up[0][2]:+.1f} pts); steepest fall: "
        f"{down[-1][1]['name']} ({down[-1][2]:+.1f} pts)." if up and down else "",
    ]
    return _sec(
        ctx, "movers", "Biggest Movers",
        subtitle="Change in average between the two latest exams",
        insights=insights,
        headers=["Learner", "Class", "Previous", "Latest", "Change"],
        rows=rows,
        chart={"type": "bar",
               "labels": [f"{t[1]['name']}" for t in up + down],
               "datasets": [{"label": "Change (pts)", "data": [t[2] for t in up + down],
                             "colorBySign": True}]},
        empty="No learner sat both of the two latest exams.",
    )


def sec_at_risk(ctx):
    data = _student_exam_avgs(ctx)
    att = _att_students(ctx, 90)
    order = data["exam_order"]
    pm = ctx["pass_mark"]
    flagged = []
    for sid, s in data["by_student"].items():
        series = [s["exams"][e] for e in order if s["exams"].get(e) is not None]
        if not series:
            continue
        latest = series[-1]
        reasons = []
        if len(series) >= 3 and series[-1] < series[-2] < series[-3]:
            reasons.append("Declining")
        a = att.get(sid)
        att_rate = a["rate"] if a else None
        if att_rate is not None and att_rate < 75:
            reasons.append("Attendance <75%")
        if pm is not None and latest is not None and latest < pm:
            reasons.append(f"Below {pm:g}% cut-off")
        if reasons:
            flagged.append((sid, s, latest, att_rate, series[-3:], reasons))
    if not flagged:
        return _sec(ctx, "at_risk", "Early-Warning Watchlist",
                    insights=["No learner is currently flagged — no declining streaks, "
                              "sub-75% attendance or below-cut-off averages."],
                    empty="")
    flagged.sort(key=lambda t: (t[2] if t[2] is not None else 999))
    rows = []
    for sid, s, latest, att_rate, series, reasons in flagged[:15]:
        trend = " → ".join(_f(v) for v in series)
        rows.append([
            _cell(s["name"]), _cell(s["cls"]),
            _cell(_f(latest) + "%", c="#b91c1c" if pm is not None and latest is not None and latest < pm else ""),
            _cell(_f(att_rate) + "%", c="#b91c1c" if att_rate is not None and att_rate < 75 else ""),
            _cell(trend), _cell("; ".join(reasons)),
        ])
    n_dec = sum(1 for t in flagged if "Declining" in t[5])
    n_att = sum(1 for t in flagged if "Attendance <75%" in t[5])
    n_pass = sum(1 for t in flagged if any("cut-off" in r for r in t[5]))
    insights = [
        f"{len(flagged)} learners flagged: {n_dec} on a two-exam decline, "
        f"{n_att} below 75% attendance, {n_pass} below the pass cut-off.",
        "Flags combine trend, attendance and attainment — review them in weekly "
        "grade meetings before they become end-of-term surprises.",
    ]
    return _sec(
        ctx, "at_risk", "Early-Warning Watchlist",
        subtitle="Worst 15 · decline streak OR attendance <75% OR below cut-off",
        insights=insights,
        headers=["Learner", "Class", "Latest", "Att. 90d", "Trend", "Why flagged"],
        rows=rows, empty="",
    )


def sec_value_added(ctx):
    pivot = _class_pivot(ctx)
    both = [(c, v) for c, v in pivot.items()
            if v["latest"] is not None and v["prev"] is not None]
    if not both:
        return _sec(ctx, "value_added", "Value-Added by Class",
                    empty="Appears once two exams are captured per class.")
    deltas = sorted(
        ((c, v["prev"], v["latest"], round(v["latest"] - v["prev"], 1)) for c, v in both),
        key=lambda t: -t[3])
    rows = []
    for c, prev_v, lat_v, d in deltas:
        col = "#15803d" if d >= 0 else "#b91c1c"
        rows.append([
            _cell(c), _cell(_f(prev_v) + "%"), _cell(_f(lat_v) + "%"),
            _cell(f"{d:+.1f}", c=col),
        ])
    up = sum(1 for t in deltas if t[3] > 0)
    insights = [
        f"{up} of {len(deltas)} classes added value between the two latest exams.",
        f"Most improved: {deltas[0][0]} ({deltas[0][3]:+.1f} pts); "
        f"needs a plan: {deltas[-1][0]} ({deltas[-1][3]:+.1f} pts).",
    ]
    return _sec(
        ctx, "value_added", "Value-Added by Class",
        subtitle="Progress between the two latest exams — growth, not just level",
        insights=insights,
        headers=["Class", "Previous", "Latest", "Change"],
        rows=rows,
        chart={"type": "bar", "labels": [t[0] for t in deltas],
               "datasets": [{"label": "Change (pts)", "data": [t[3] for t in deltas],
                             "colorBySign": True}]},
        empty="Appears once two exams are captured per class.",
    )


def sec_promotion(ctx):
    data = _student_exam_avgs(ctx)
    order = data["exam_order"]
    pm = ctx["pass_mark"]
    if not order or pm is None:
        return _sec(ctx, "promotion", "Promotion Readiness",
                    empty="Needs at least one exam (and a pass cut-off).")
    latest = order[0]
    by_class = {}
    for sid, s in data["by_student"].items():
        avg = s["exams"].get(latest)
        if avg is None:
            continue
        slot = by_class.setdefault(s["cls"], {"n": 0, "on": 0, "sum": 0.0})
        slot["n"] += 1
        slot["sum"] += avg
        if avg >= pm:
            slot["on"] += 1
    if not by_class:
        return _sec(ctx, "promotion", "Promotion Readiness",
                    empty="Needs at least one exam (and a pass cut-off).")
    rows, labels, data_pts = [], [], []
    tot_n = tot_on = 0
    ordered = sorted(by_class.items(), key=lambda kv: -_pct(kv[1]["on"], kv[1]["n"]))
    for cls, v in ordered:
        rate = _pct(v["on"], v["n"])
        col = "#15803d" if rate >= 80 else ("#b45309" if rate >= 60 else "#b91c1c")
        rows.append([
            _cell(cls), _cell(f"{v['n']:,}"), _cell(f"{v['on']:,}"),
            _cell(f"{rate:.0f}%", c=col),
            _cell(_f(v["sum"] / v["n"]) + "%"),
        ])
        labels.append(cls)
        data_pts.append(rate)
        tot_n += v["n"]
        tot_on += v["on"]
    overall = _pct(tot_on, tot_n)
    rows.append([
        _cell("Whole school", c="#16324f"), _cell(f"{tot_n:,}", c="#16324f"),
        _cell(f"{tot_on:,}", c="#16324f"), _cell(f"{overall:.0f}%", c="#16324f"),
        _cell("—", c="#16324f"),
    ])
    at_risk_classes = [c for c, v in ordered if _pct(v["on"], v["n"]) < 60]
    insights = [
        f"{tot_on} of {tot_n} learners ({overall:.0f}%) are on track at the "
        f"{pm:g}% cut-off in the latest exam.",
        (f"Classes under 60% on-track: {', '.join(at_risk_classes)}." if at_risk_classes
         else "Every class is above the 60% on-track threshold."),
    ]
    return _sec(
        ctx, "promotion", "Promotion Readiness",
        subtitle=f"Learners averaging ≥ {pm:g}% in the latest exam",
        insights=insights,
        headers=["Class", "Learners", "On track", "Rate", "Class Avg"],
        rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "On track %", "data": data_pts, "color": "#10b981", "unit": "%"}]},
        empty="Needs at least one exam (and a pass cut-off).",
    )


def sec_grading_legend(ctx):
    rows = [
        [_cell(r["code"], c=r["color"]),
         _cell(f"{r['min']:g} – {r['max']:g}"),
         _cell(str(r["points"])),
         _cell("Pass" if r["is_pass"] else "Fail",
               c="#15803d" if r["is_pass"] else "#b91c1c")]
        for r in ctx["rules"]
    ]
    return _sec(
        ctx, "grading_legend", "Grading Scale In Use",
        subtitle="Same bands shown on report cards",
        headers=["Grade", "Marks", "Points", "Status"], rows=rows,
        empty="No grading system configured.")


# ============================================================= LEARNERS SECTIONS
def _selected_student(ctx):
    sid = ctx["f"]["student"]
    if not sid or not sid.isdigit():
        return None
    qs = Student.objects.filter(school=ctx["school"], pk=int(sid)).only("id", "name")
    return qs.first() if ctx["school"] else None


def sec_learner_all(ctx):
    data, latest, rows = _latest_student_rows(ctx)
    att = _att_students(ctx, 90)
    if not rows:
        return _sec(ctx, "learner_all", "All Learners",
                    empty="No results captured yet.")
    rules = ctx["rules"]
    pm = ctx["pass_mark"]
    table = []
    for sid, s, avg in rows[:50]:
        a = att.get(sid)
        rate = a["rate"] if a else None
        flags = []
        if pm is not None and avg < pm:
            flags.append("below cut-off")
        if rate is not None and rate < 75:
            flags.append("attendance")
        table.append([
            _cell(s["name"]), _cell(s["cls"]),
            _cell(_f(avg) + "%"), _grade_cell(avg, rules),
            _cell(_f(rate) + "%" if rate is not None else "—",
                  c="#b91c1c" if rate is not None and rate < 75 else ""),
            _cell(", ".join(flags) or "OK",
                  c="#b91c1c" if flags else "#15803d"),
        ])
    n_flag = sum(1 for t in table if t[5]["v"] != "OK")
    insights = [
        f"{len(rows)} learners listed ({min(50, len(rows))} shown) with attendance "
        f"over the last 90 days alongside the latest average.",
        f"{n_flag} of the learners shown carry at least one follow-up flag.",
    ]
    return _sec(
        ctx, "learner_all", "All Learners",
        subtitle="Pick a learner above for their individual breakdown",
        insights=insights,
        headers=["Learner", "Class", "Latest Avg", "Grade", "Att. 90d", "Flags"],
        rows=table, empty="No results captured yet.",
    )


def sec_learner_subjects(ctx):
    student = _selected_student(ctx)
    if student is None:
        return _sec(ctx, "learner_subjects", "Subject Progress",
                    empty="Pick a learner to see their subject-by-subject journey.")
    data = _student_exam_avgs(ctx)
    me = data["by_student"].get(student.pk)
    if not me:
        return _sec(ctx, "learner_subjects", "Subject Progress",
                    empty=f"{student.name} has no results in this scope yet.")
    rules = ctx["rules"]
    # Oldest → latest left-to-right so progress reads naturally.
    order = list(reversed(data["exam_order"]))
    rows_q = ctx["results"].filter(student_id=student.pk).values(
        "subject__name", "exam_id").annotate(avg=Avg("marks"))
    pivot = {}
    for r in rows_q:
        pivot.setdefault(r["subject__name"] or "Subject", {})[r["exam_id"]] = r["avg"]
    subjects = sorted(pivot)
    headers = ["Subject"] + [
        next((f"{e['name']}" for e in _per_exam(ctx) if e["exam_id"] == ex), str(ex))
        for ex in order
    ]
    rows = []
    for s in subjects:
        row = [_cell(s)]
        for ex in order:
            v = pivot[s].get(ex)
            if v is None:
                row.append(_cell("—"))
            else:
                bg, fg = _heat(v)
                row.append(_cell(_f(v), c=fg, bg=bg))
        rows.append(row)
    latest = data["exam_order"][0] if data["exam_order"] else None
    latest_vals = [pivot[s].get(latest) for s in subjects if latest and pivot[s].get(latest) is not None]
    best = max(subjects, key=lambda s: pivot[s].get(latest) or -1) if subjects else ""
    worst = min(subjects, key=lambda s: pivot[s].get(latest) or 999) if subjects else ""
    insights = [
        f"{student.name} ({me['cls']}) averages {_f(me['exams'].get(latest) if latest else None)}% in the latest exam."
        if latest else "",
        f"Strongest: {best} · focus area: {worst}." if subjects else "",
    ]
    return _sec(
        ctx, "learner_subjects", "Subject Progress",
        subtitle=student.name, insights=insights,
        headers=headers, rows=rows,
        empty=f"{student.name} has no results in this scope yet.",
    )


def sec_learner_attendance(ctx):
    student = _selected_student(ctx)
    if student is None:
        return _sec(ctx, "learner_attendance", "Learner Attendance",
                    empty="Pick a learner to see their attendance record.")
    start = timezone.localdate() - timedelta(days=89)
    qs = Attendance.objects.filter(student_id=student.pk, date__gte=start)
    agg = qs.aggregate(total=Count("id"),
                       present=Count("id", filter=Q(status="Present")))
    monthly = qs.annotate(m=TruncMonth("date")).values("m", "status").annotate(
        n=Count("id"))
    months = {}
    for r in monthly:
        slot = months.setdefault(r["m"], {"Present": 0, "Absent": 0, "Late": 0, "t": 0})
        slot[r["status"]] = slot.get(r["status"], 0) + r["n"]
        slot["t"] += r["n"]
    rows, labels, data_pts = [], [], []
    for m in sorted(months):
        v = months[m]
        rate = _pct(v["Present"], v["t"])
        rows.append([
            _cell(m.strftime("%b %Y") if m else "—"),
            _cell(f"{v['Present']}"), _cell(f"{v['Absent']}"), _cell(f"{v['Late']}"),
            _cell(f"{rate:.0f}%", c="#b91c1c" if rate < 75 else ""),
        ])
        labels.append(m.strftime("%b %Y") if m else "—")
        data_pts.append(rate)
    rate = _pct(agg["present"], agg["total"])
    insights = [
        f"Present {agg['present']} of {agg['total']} registers in the last 90 days ({rate:.0f}%)."
        if agg["total"] else "No attendance records in the last 90 days.",
        ("Below the 75% follow-up threshold — contact the guardian." if agg["total"] and rate < 75
         else "Attendance is within a healthy range."),
    ]
    return _sec(
        ctx, "learner_attendance", "Learner Attendance",
        subtitle=f"{student.name} · last 90 days", insights=insights,
        headers=["Month", "Present", "Absent", "Late", "Rate"],
        rows=rows,
        chart={"type": "line", "labels": labels, "datasets": [
            {"label": "Attendance %", "data": data_pts, "color": "#4f46e5", "unit": "%"}]},
        empty="No attendance records in the last 90 days.",
    )


def sec_learner_discipline(ctx):
    student = _selected_student(ctx)
    if student is None:
        return _sec(ctx, "learner_discipline", "Learner Conduct",
                    empty="Pick a learner to see their conduct record.")
    since = timezone.localdate() - timedelta(days=364)
    rows_q = DisciplineRecord.objects.filter(
        student_id=student.pk, incident_date__gte=since).values(
        "incident_date", "offence", "severity", "action_taken", "status").order_by("-incident_date")
    rows = [
        [_cell(r["incident_date"].strftime("%d %b %Y") if r["incident_date"] else "—"),
         _cell(r["offence"] or "—"), _cell(r["severity"] or "—"),
         _cell(r["action_taken"] or "—"),
         _cell(r["status"] or "—",
               c="#b91c1c" if (r["status"] or "").lower() == "open" else "#15803d")]
        for r in rows_q[:20]
    ]
    n = len(rows)
    insights = [
        f"{n} conduct record{'s' if n != 1 else ''} in the last 12 months."
        if n else "No conduct records in the last 12 months — keep it that way.",
    ]
    return _sec(
        ctx, "learner_discipline", "Learner Conduct",
        subtitle=f"{student.name} · last 12 months", insights=insights,
        headers=["Date", "Incident", "Severity", "Action", "Status"],
        rows=rows, empty="No conduct records in the last 12 months.",
    )


# ============================================================= ATTENDANCE SECTIONS
def sec_att_trend(ctx):
    since = timezone.localdate() - timedelta(days=364)
    rows_q = _base_attendance(ctx).filter(date__gte=since).annotate(
        m=TruncMonth("date")).values("m", "status").annotate(n=Count("id"))
    months = {}
    for r in rows_q:
        slot = months.setdefault(r["m"], {"Present": 0, "Late": 0, "Absent": 0, "t": 0})
        slot[r["status"]] = slot.get(r["status"], 0) + r["n"]
        slot["t"] += r["n"]
    if not months:
        return _sec(ctx, "att_trend", "Attendance Trend",
                    empty="No attendance registers in the last 12 months.")
    rows, labels, rates, presents = [], [], [], []
    for m in sorted(months):
        v = months[m]
        rate = _pct(v["Present"], v["t"])
        rows.append([
            _cell(m.strftime("%b %Y") if m else "—"),
            _cell(f"{v['Present']:,}"), _cell(f"{v['Late']:,}"),
            _cell(f"{v['Absent']:,}"),
            _cell(f"{rate:.1f}%", c="#b91c1c" if rate < 75 else ("#b45309" if rate < 90 else "#15803d")),
        ])
        labels.append(m.strftime("%b %Y") if m else "—")
        rates.append(rate)
        presents.append(v["Present"])
    ordered_months = sorted(months)
    insights = []
    if len(ordered_months) >= 2:
        a, b = ordered_months[-2], ordered_months[-1]
        ra = _pct(months[a]["Present"], months[a]["t"])
        rb = _pct(months[b]["Present"], months[b]["t"])
        insights.append(f"Latest month {b.strftime('%b')} at {rb:.1f}% — {rb - ra:+.1f} pts vs {a.strftime('%b')}.")
    worst_m = min(months, key=lambda m: _pct(months[m]["Present"], months[m]["t"]))
    insights.append(f"Lowest month: {worst_m.strftime('%b %Y')} at {_pct(months[worst_m]['Present'], months[worst_m]['t']):.1f}%.")
    return _sec(
        ctx, "att_trend", "Attendance Trend",
        subtitle="Monthly present-rate, last 12 months", insights=insights,
        headers=["Month", "Present", "Late", "Absent", "Rate"],
        rows=rows,
        chart={"type": "line", "labels": labels, "datasets": [
            {"label": "Present %", "data": rates, "color": "#4f46e5", "unit": "%"}]},
        empty="No attendance registers in the last 12 months.",
    )


def sec_att_classes(ctx):
    d30 = timezone.localdate() - timedelta(days=29)
    rows_q = _base_attendance(ctx).filter(date__gte=d30).values(
        "student__student_class__name", "status").annotate(n=Count("id"))
    classes = {}
    for r in rows_q:
        c = r["student__student_class__name"] or "Unassigned"
        slot = classes.setdefault(c, {"Present": 0, "Late": 0, "Absent": 0, "t": 0})
        slot[r["status"]] = slot.get(r["status"], 0) + r["n"]
        slot["t"] += r["n"]
    if not classes:
        return _sec(ctx, "att_classes", "Attendance by Class",
                    empty="No registers in the last 30 days.")
    ordered = sorted(classes.items(), key=lambda kv: -_pct(kv[1]["Present"], kv[1]["t"]))
    rows, labels, data = [], [], []
    for c, v in ordered:
        rate = _pct(v["Present"], v["t"])
        col = "#b91c1c" if rate < 75 else ("#b45309" if rate < 90 else "#15803d")
        rows.append([
            _cell(c), _cell(f"{v['Present']:,}"), _cell(f"{v['Late']:,}"),
            _cell(f"{v['Absent']:,}"), _cell(f"{rate:.1f}%", c=col),
        ])
        labels.append(c)
        data.append(rate)
    below = [c for c, v in ordered if _pct(v["Present"], v["t"]) < 75]
    insights = [
        f"{ordered[0][0]} leads at {_pct(ordered[0][1]['Present'], ordered[0][1]['t']):.1f}% over the last 30 days."
        if ordered else "",
        (f"Below 75%: {', '.join(below)}." if below else "Every class is above the 75% follow-up threshold."),
    ]
    return _sec(
        ctx, "att_classes", "Attendance by Class",
        subtitle="Last 30 days", insights=insights,
        headers=["Class", "Present", "Late", "Absent", "Rate"],
        rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Present %", "data": data, "color": "#10b981", "unit": "%"}],
            "options": {"indexAxis": "y", "unit": "%"}},
        empty="No registers in the last 30 days.",
    )


def sec_att_chronic(ctx):
    att = _att_students(ctx, 90)
    if not att:
        return _sec(ctx, "att_chronic", "Chronic Absenteeism",
                    empty="No attendance registers in the last 90 days.")
    late = sorted(
        [(sid, v) for sid, v in att.items() if v["rate"] < 75 and v["total"] >= 5],
        key=lambda kv: kv[1]["rate"])
    rows = [
        [_cell(v["name"]), _cell(v["cls"]),
         _cell(f"{v['present']}/{v['total']}"),
         _cell(f"{v['rate']:.1f}%",
               c="#b91c1c" if v["rate"] < 60 else "#b45309")]
        for _sid, v in late[:15]
    ]
    total_flagged = len(late)
    insights = [
        f"{total_flagged} learners attended under 75% of registers in 90 days."
        if total_flagged else "No learner is below the 75% attendance threshold.",
        (f"Worst case: {late[0][1]['name']} at {late[0][1]['rate']:.0f}%." if late else ""),
    ]
    return _sec(
        ctx, "att_chronic", "Chronic Absenteeism",
        subtitle="Learners below 75% attendance · worst 15", insights=insights,
        headers=["Learner", "Class", "Present/Records", "Rate"],
        rows=rows, empty="No attendance registers in the last 90 days.",
    )


def sec_att_weekdays(ctx):
    since = timezone.localdate() - timedelta(days=89)
    rows_q = _base_attendance(ctx).filter(
        date__gte=since, status__in=["Late", "Absent"]).annotate(
        wd=ExtractWeekDay("date")).values("wd", "status").annotate(n=Count("id"))
    # ExtractWeekDay: 1 = Sunday … 7 = Saturday → display Mon-first.
    wd_map = {2: "Monday", 3: "Tuesday", 4: "Wednesday", 5: "Thursday",
              6: "Friday", 7: "Saturday", 1: "Sunday"}
    order = [2, 3, 4, 5, 6, 7, 1]
    data = {r["wd"]: {"Late": 0, "Absent": 0} for r in rows_q}
    for r in rows_q:
        data[r["wd"]][r["status"]] = r["n"]
    if not data:
        return _sec(ctx, "att_weekdays", "Weekday Patterns",
                    empty="No late/absent records in the last 90 days.")
    rows, labels, late_s, abs_s = [], [], [], []
    for wd in order:
        if wd not in data:
            continue
        v = data[wd]
        rows.append([_cell(wd_map[wd]), _cell(f"{v['Late']}"), _cell(f"{v['Absent']}")])
        labels.append(wd_map[wd])
        late_s.append(v["Late"])
        abs_s.append(v["Absent"])
    # Peak must be chosen from weekdays that actually have rows — `data`
    # only contains days present in the queryset, while `order` lists all 7
    # (indexing data[peak] for a day with no rows raises KeyError).
    peak_late = max(data, key=lambda wd: data[wd].get("Late", 0)) if data else None
    peak_n = data.get(peak_late, {}).get("Late", 0) if peak_late else 0
    insights = [
        (f"{wd_map[peak_late]} is the late-arrival peak ({peak_n} cases)."
         if peak_n else "No dominant late day detected."),
        "Patterns like this are what gate/transport conversations should start from.",
    ]
    return _sec(
        ctx, "att_weekdays", "Weekday Patterns",
        subtitle="Late arrivals & absences by weekday · last 90 days",
        insights=insights,
        headers=["Day", "Late", "Absent"], rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Late", "data": late_s, "color": "#f59e0b"},
            {"label": "Absent", "data": abs_s, "color": "#ef4444"}]},
        empty="No late/absent records in the last 90 days.",
    )


def _median(values):
    vals = sorted(values)
    n = len(vals)
    if not n:
        return None
    mid = n // 2
    if n % 2:
        return float(vals[mid])
    return (vals[mid - 1] + vals[mid]) / 2.0


def _stdev(values):
    """Population standard deviation (spread of the cohort itself)."""
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    return math.sqrt(sum((v - mean) ** 2 for v in values) / n)


def _quartiles(values):
    """(Q1, median, Q3) using the median-of-halves method."""
    vals = sorted(values)
    if not vals:
        return None, None, None
    med = _median(vals)
    mid = len(vals) // 2
    lower = vals[:mid]
    upper = vals[mid + 1:] if len(vals) % 2 else vals[mid:]
    return _median(lower), med, _median(upper)


def _pearson(pairs):
    n = len(pairs)
    if n < 3:
        return None
    mx = sum(p[0] for p in pairs) / n
    my = sum(p[1] for p in pairs) / n
    num = sum((x - mx) * (y - my) for x, y in pairs)
    dx = math.sqrt(sum((x - mx) ** 2 for x, _ in pairs))
    dy = math.sqrt(sum((y - my) ** 2 for _, y in pairs))
    if not dx or not dy:
        return None
    return round(num / (dx * dy), 3)


def sec_att_correlation(ctx):
    att = _att_students(ctx, 90)
    data, latest, rows = _latest_student_rows(ctx)
    if not att or latest is None:
        return _sec(ctx, "att_correlation", "Attendance ↔ Achievement",
                    empty="Needs both attendance registers and exam results.")
    pairs = []
    points = []
    for sid, s, avg in rows:
        a = att.get(sid)
        if not a or not a["total"]:
            continue
        pairs.append((a["rate"], avg))
        points.append({"x": a["rate"], "y": avg, "label": s["name"]})
    r = _pearson(pairs)
    if r is None:
        interp = "not enough paired data"
    elif abs(r) < 0.2:
        interp = "negligible link"
    elif abs(r) < 0.4:
        interp = "weak link"
    elif abs(r) < 0.6:
        interp = "moderate link"
    else:
        interp = "strong link"
    table_rows = [
        [_cell("Learners paired"), _cell(f"{len(pairs)}")],
        [_cell("Correlation (r)"), _cell(f"{r:+.2f}" if r is not None else "—")],
        [_cell("Interpretation"), _cell(interp.title())],
        [_cell("Variance explained (r²)"),
         _cell(f"{(r * r) * 100:.0f}%" if r is not None else "—")],
    ]
    # Thin the scatter so the chart stays light with big cohorts.
    step = max(1, math.ceil(len(points) / 300))
    chart_points = [{"x": p["x"], "y": p["y"]} for p in points[::step]]
    insights = [
        (f"Attendance and achievement show a {interp} (r = {r:+.2f})."
         if r is not None else "Attendance and achievement show no measurable link yet."),
        "A positive r means attendance campaigns pay back in marks — use the "
        "chronic-absenteeism list to target them.",
    ]
    return _sec(
        ctx, "att_correlation", "Attendance ↔ Achievement",
        subtitle="Every learner with both records · last 90 days vs latest exam",
        insights=insights,
        headers=["Metric", "Value"], rows=table_rows,
        chart={"type": "scatter", "datasets": [
            {"label": "Learner", "data": chart_points, "color": "#4f46e5",
             "x_unit": "%", "y_unit": "%"}]},
        empty="Needs both attendance registers and exam results.",
    )


# ================================================================ FINANCE SECTIONS
def sec_fin_collection(ctx):
    agg = _base_invoices(ctx).aggregate(billed=Sum("grand_total"), paid=Sum("paid_amount"))
    billed = float(agg["billed"] or 0)
    paid = float(agg["paid"] or 0)
    outstanding = max(billed - paid, 0.0)
    if not billed:
        return _sec(ctx, "fin_collection", "Fee Collection",
                    empty="No invoices raised in this scope yet.")
    rate = _pct(paid, billed)
    rows = [
        [_cell("Billed", c="#16324f"), _cell(_kes(billed)), _cell("100%")],
        [_cell("Collected", c="#15803d"), _cell(_kes(paid)), _cell(f"{rate:.1f}%")],
        [_cell("Outstanding", c="#b91c1c"), _cell(_kes(outstanding)),
         _cell(f"{_pct(outstanding, billed):.1f}%")],
    ]
    insights = [
        f"{rate:.1f}% of billed fees collected ({_kes(paid)} of {_kes(billed)}).",
        f"{_kes(outstanding)} still outstanding — {_pct(outstanding, billed):.0f}% of the bill book.",
    ]
    return _sec(
        ctx, "fin_collection", "Fee Collection",
        subtitle="All invoices in scope", insights=insights,
        headers=["Metric", "Amount", "Share"], rows=rows,
        chart={"type": "doughnut", "labels": ["Collected", "Outstanding"],
               "datasets": [{"label": "Fees", "data": [paid, outstanding],
                             "colors": ["#10b981", "#ef4444"]}]},
        empty="No invoices raised in this scope yet.",
    )


def sec_fin_aging(ctx):
    now = timezone.now()
    cut = [now - timedelta(days=30 * i) for i in range(4)]
    agg = _base_invoices(ctx).filter(balance__gt=0).aggregate(
        c0=Count("id", filter=Q(created_at__gte=cut[1])),
        b0=Sum("balance", filter=Q(created_at__gte=cut[1])),
        c1=Count("id", filter=Q(created_at__lt=cut[1], created_at__gte=cut[2])),
        b1=Sum("balance", filter=Q(created_at__lt=cut[1], created_at__gte=cut[2])),
        c2=Count("id", filter=Q(created_at__lt=cut[2], created_at__gte=cut[3])),
        b2=Sum("balance", filter=Q(created_at__lt=cut[2], created_at__gte=cut[3])),
        c3=Count("id", filter=Q(created_at__lt=cut[3])),
        b3=Sum("balance", filter=Q(created_at__lt=cut[3])),
    )
    buckets = [
        ("0–30 days", agg["c0"], float(agg["b0"] or 0), "#10b981"),
        ("31–60 days", agg["c1"], float(agg["b1"] or 0), "#84cc16"),
        ("61–90 days", agg["c2"], float(agg["b2"] or 0), "#f59e0b"),
        ("90+ days", agg["c3"], float(agg["b3"] or 0), "#ef4444"),
    ]
    total = sum(b[2] for b in buckets)
    if total <= 0:
        return _sec(ctx, "fin_aging", "Receivables Ageing",
                    insights=["Every invoice in this scope is fully settled — nothing to chase."],
                    empty="No outstanding balances.")
    rows = [
        [_cell(name), _cell(f"{cnt}"), _cell(_kes(amt), c=col),
         _cell(f"{_pct(amt, total):.1f}%")]
        for name, cnt, amt, col in buckets
    ]
    aged = sum(b[2] for b in buckets[1:])
    insights = [
        f"{_kes(total)} outstanding across {sum(b[1] for b in buckets)} invoices.",
        f"{_pct(aged, total):.0f}% of the debt is over 30 days old — ageing, not a cash-flow blip."
        if aged else "All outstanding debt is still inside the 30-day window.",
    ]
    return _sec(
        ctx, "fin_aging", "Receivables Ageing",
        subtitle="Unpaid balances by invoice age", insights=insights,
        headers=["Age band", "Invoices", "Balance", "Share"], rows=rows,
        chart={"type": "bar", "labels": [b[0] for b in buckets], "datasets": [
            {"label": "Balance", "data": [b[2] for b in buckets],
             "colors": [b[3] for b in buckets]}]},
        empty="No outstanding balances.",
    )


def sec_fin_monthly(ctx):
    since = timezone.now() - timedelta(days=364)
    rows_q = _base_fees(ctx).filter(date_paid__gte=since).annotate(
        m=TruncMonth("date_paid")).values("m").annotate(
        total=Sum("amount"), n=Count("id")).order_by("m")
    if not rows_q:
        return _sec(ctx, "fin_monthly", "Monthly Collections",
                    empty="No payments recorded in the last 12 months.")
    months = list(rows_q)
    rows = [
        [_cell(m["m"].strftime("%b %Y") if m["m"] else "—"),
         _cell(_kes(m["total"])), _cell(f"{m['n']:,}")]
        for m in months
    ]
    best = max(months, key=lambda m: float(m["total"] or 0))
    avg_m = sum(float(m["total"] or 0) for m in months) / len(months)
    insights = [
        f"Best month: {best['m'].strftime('%b %Y')} at {_kes(best['total'])} "
        f"({_kes(avg_m)} monthly average).",
        f"{sum(m['n'] for m in months):,} payment transactions over 12 months.",
    ]
    return _sec(
        ctx, "fin_monthly", "Monthly Collections",
        subtitle="Money received, last 12 months", insights=insights,
        headers=["Month", "Collected", "Transactions"], rows=rows,
        chart={"type": "bar",
               "labels": [m["m"].strftime("%b %Y") if m["m"] else "—" for m in months],
               "datasets": [{"label": "Collected", "data": [float(m["total"] or 0) for m in months],
                             "color": "#4f46e5"}]},
        empty="No payments recorded in the last 12 months.",
    )


def sec_fin_methods(ctx):
    since = timezone.now() - timedelta(days=364)
    rows_q = _base_fees(ctx).filter(date_paid__gte=since).values(
        "payment_method").annotate(total=Sum("amount"), n=Count("id")).order_by("-total")
    if not rows_q:
        return _sec(ctx, "fin_methods", "Payment Methods",
                    empty="No payments recorded in the last 12 months.")
    total = sum(float(r["total"] or 0) for r in rows_q) or 1
    palette = ["#10b981", "#4f46e5", "#f59e0b", "#0ea5e9", "#94a3b8", "#ef4444"]
    rows = [
        [_cell(r["payment_method"] or "Other"),
         _cell(_kes(r["total"])),
         _cell(f"{_pct(float(r['total'] or 0), total):.1f}%"),
         _cell(f"{r['n']:,}")]
        for r in rows_q
    ]
    top = rows_q[0]
    insights = [
        f"{top['payment_method'] or 'Other'} handles "
        f"{_pct(float(top['total'] or 0), total):.0f}% of collections "
        f"({_kes(top['total'])} in 12 months).",
        "Method mix tells you where reconciliation effort actually goes.",
    ]
    return _sec(
        ctx, "fin_methods", "Payment Methods",
        subtitle="Last 12 months", insights=insights,
        headers=["Method", "Amount", "Share", "Transactions"], rows=rows,
        chart={"type": "doughnut",
               "labels": [r["payment_method"] or "Other" for r in rows_q],
               "datasets": [{"label": "Methods",
                             "data": [float(r["total"] or 0) for r in rows_q],
                             "colors": palette}]},
        empty="No payments recorded in the last 12 months.",
    )


def sec_fin_categories(ctx):
    since = timezone.now() - timedelta(days=364)
    rows_q = list(_base_fees(ctx).filter(date_paid__gte=since).values(
        "category").annotate(total=Sum("amount"), n=Count("id")).order_by("-total"))
    if not rows_q:
        return _sec(ctx, "fin_categories", "Income by Category",
                    empty="No payments recorded in the last 12 months.")
    top = rows_q[:8]
    rest = rows_q[8:]
    if rest:
        top.append({"category": "Other",
                    "total": sum(float(r["total"] or 0) for r in rest),
                    "n": sum(r["n"] for r in rest)})
    total = sum(float(r["total"] or 0) for r in rows_q) or 1
    rows = [
        [_cell(r["category"] or "Other"), _cell(_kes(r["total"])),
         _cell(f"{_pct(float(r['total'] or 0), total):.1f}%")]
        for r in top
    ]
    insights = [
        f"{top[0]['category'] or 'Other'} is the largest income line at "
        f"{_pct(float(top[0]['total'] or 0), total):.0f}% of 12-month collections.",
        "Category concentration highlights which income line a fee change would move most.",
    ]
    return _sec(
        ctx, "fin_categories", "Income by Category",
        subtitle="Last 12 months", insights=insights,
        headers=["Category", "Amount", "Share"], rows=rows,
        chart={"type": "bar", "labels": [r["category"] or "Other" for r in top],
               "datasets": [{"label": "Collected", "data": [float(r["total"] or 0) for r in top],
                             "color": "#0ea5e9"}],
               "options": {"indexAxis": "y"}},
        empty="No payments recorded in the last 12 months.",
    )


def sec_fin_by_class(ctx):
    rows_q = _base_invoices(ctx).values(
        "student__student_class__name").annotate(
        billed=Sum("grand_total"), paid=Sum("paid_amount")).order_by("-billed")
    rows_q = [r for r in rows_q if r["billed"]]
    if not rows_q:
        return _sec(ctx, "fin_by_class", "Collection by Class",
                    empty="No invoices in this scope yet.")
    rows, labels, billed_s, paid_s = [], [], [], []
    worst = None
    for r in rows_q:
        cls = r["student__student_class__name"] or "Unassigned"
        billed, paid = float(r["billed"] or 0), float(r["paid"] or 0)
        rate = _pct(paid, billed)
        col = "#15803d" if rate >= 80 else ("#b45309" if rate >= 60 else "#b91c1c")
        rows.append([_cell(cls), _cell(_kes(billed)), _cell(_kes(paid)),
                     _cell(f"{rate:.0f}%", c=col)])
        labels.append(cls)
        billed_s.append(billed)
        paid_s.append(paid)
        if billed >= max(float(r["billed"] or 0) for r in rows_q) * 0.1:
            if worst is None or rate < worst[1]:
                worst = (cls, rate)
    insights = [
        f"Strongest collection: {rows[0][0]['v']} at {rows[0][3]['v']}." if rows else "",
        (f"{worst[0]} is the weakest collector at {worst[1]:.0f}% — target the follow-up there."
         if worst else ""),
    ]
    return _sec(
        ctx, "fin_by_class", "Collection by Class",
        subtitle="Billed vs collected per class", insights=insights,
        headers=["Class", "Billed", "Collected", "Rate"], rows=rows,
        chart={"type": "bar", "labels": labels, "datasets": [
            {"label": "Billed", "data": billed_s, "color": "#94a3b8"},
            {"label": "Collected", "data": paid_s, "color": "#10b981"}]},
        empty="No invoices in this scope yet.",
    )


# ============================================================= DISCIPLINE SECTIONS
def sec_disc_trend(ctx):
    since = timezone.localdate() - timedelta(days=364)
    rows_q = _base_discipline(ctx).filter(incident_date__gte=since).annotate(
        m=TruncMonth("incident_date")).values("m", "status").annotate(n=Count("id"))
    months = {}
    for r in rows_q:
        slot = months.setdefault(r["m"], {"total": 0, "open": 0})
        slot["total"] += r["n"]
        if (r["status"] or "").lower() == "open":
            slot["open"] += r["n"]
    if not months:
        return _sec(ctx, "disc_trend", "Discipline Trend",
                    empty="No incidents recorded in the last 12 months.")
    ordered = sorted(months)
    rows = [
        [_cell(m.strftime("%b %Y") if m else "—"),
         _cell(f"{months[m]['total']}"),
         _cell(f"{months[m]['open']}", c="#b91c1c" if months[m]["open"] else "")]
        for m in ordered
    ]
    peak = max(ordered, key=lambda m: months[m]["total"])
    total = sum(months[m]["total"] for m in ordered)
    insights = [
        f"{total} incidents in 12 months; peak month {peak.strftime('%b %Y')} ({months[peak]['total']}).",
        f"{sum(months[m]['open'] for m in ordered)} cases still open across the year."
        if sum(months[m]["open"] for m in ordered) else "All recorded cases are resolved.",
    ]
    return _sec(
        ctx, "disc_trend", "Discipline Trend",
        subtitle="Monthly incidents · last 12 months", insights=insights,
        headers=["Month", "Incidents", "Open"], rows=rows,
        chart={"type": "line", "labels": [m.strftime("%b %Y") if m else "—" for m in ordered],
               "datasets": [
                   {"label": "Incidents", "data": [months[m]["total"] for m in ordered], "color": "#4f46e5"},
                   {"label": "Open", "data": [months[m]["open"] for m in ordered], "color": "#ef4444"}]},
        empty="No incidents recorded in the last 12 months.",
    )


def sec_disc_severity(ctx):
    since = timezone.localdate() - timedelta(days=364)
    rows_q = _base_discipline(ctx).filter(incident_date__gte=since).values(
        "severity").annotate(n=Count("id")).order_by("-n")
    if not rows_q:
        return _sec(ctx, "disc_severity", "Severity Mix",
                    empty="No incidents recorded in the last 12 months.")
    total = sum(r["n"] for r in rows_q) or 1
    palette = ["#ef4444", "#f59e0b", "#facc15", "#94a3b8", "#10b981"]
    rows = [
        [_cell(r["severity"] or "Unspecified"), _cell(f"{r['n']}"),
         _cell(f"{_pct(r['n'], total):.1f}%")]
        for r in rows_q
    ]
    serious = sum(r["n"] for r in rows_q
                  if (r["severity"] or "").lower() in ("major", "critical", "severe", "high"))
    insights = [
        f"{serious} major/critical cases ({_pct(serious, total):.0f}%) in 12 months."
        if serious else "No major/critical cases recorded in 12 months.",
        f"Most common severity: {rows_q[0]['severity'] or 'Unspecified'} ({rows_q[0]['n']}).",
    ]
    return _sec(
        ctx, "disc_severity", "Severity Mix",
        subtitle="Last 12 months", insights=insights,
        headers=["Severity", "Cases", "Share"], rows=rows,
        chart={"type": "doughnut", "labels": [r["severity"] or "Unspecified" for r in rows_q],
               "datasets": [{"label": "Severity", "data": [r["n"] for r in rows_q],
                             "colors": palette}]},
        empty="No incidents recorded in the last 12 months.",
    )


def sec_disc_resolution(ctx):
    since = timezone.localdate() - timedelta(days=364)
    base = _base_discipline(ctx).filter(incident_date__gte=since)
    rows_q = base.values("severity", "status").annotate(n=Count("id"))
    extra = base.aggregate(
        contacted=Count("id", filter=Q(parent_contacted=True)), total=Count("id"))
    if not rows_q:
        return _sec(ctx, "disc_resolution", "Resolution & Engagement",
                    empty="No incidents recorded in the last 12 months.")
    severities, statuses = [], []
    pivot = {}
    for r in rows_q:
        sev = r["severity"] or "Unspecified"
        st = r["status"] or "unknown"
        if sev not in severities:
            severities.append(sev)
        if st not in statuses:
            statuses.append(st)
        pivot[(sev, st)] = r["n"]
    status_order = sorted(
        statuses, key=lambda s: (0 if s.lower() == "open"
                                else (2 if s.lower() in ("closed", "resolved")
                                      else 1)))
    rows = []
    for sev in severities:
        row = [_cell(sev)]
        for st in status_order:
            n = pivot.get((sev, st), 0)
            low = st.lower()
            col = ("#b91c1c" if low == "open" and n else
                   ("#15803d" if low in ("closed", "resolved") and n else ""))
            row.append(_cell(f"{n}", c=col))
        row.append(_cell(f"{sum(pivot.get((sev, st), 0) for st in statuses)}"))
        rows.append(row)
    open_total = sum(n for (sev, st), n in pivot.items() if st.lower() == "open")
    pct_contacted = _pct(extra["contacted"], extra["total"])
    insights = [
        (f"{open_total} cases open right now — clear them before the next review."
         if open_total else "No open cases — resolution is keeping pace."),
        f"Guardians informed in {pct_contacted:.0f}% of cases "
        f"({extra['contacted']} of {extra['total']}).",
    ]
    return _sec(
        ctx, "disc_resolution", "Resolution & Engagement",
        subtitle="Cases by severity × status · last 12 months", insights=insights,
        headers=["Severity"] + [s.title() for s in status_order] + ["Total"],
        rows=rows, empty="No incidents recorded in the last 12 months.",
    )


def sec_disc_repeat(ctx):
    since = timezone.localdate() - timedelta(days=364)
    rows_q = _base_discipline(ctx).filter(incident_date__gte=since).values(
        "student_id", "student__name", "student__student_class__name").annotate(
        n=Count("id")).filter(n__gte=2).order_by("-n")[:10]
    all_n = _base_discipline(ctx).filter(incident_date__gte=since).count()
    if not rows_q:
        return _sec(ctx, "disc_repeat", "Repeat Cases",
                    insights=["No learner has more than one recorded case in 12 months."],
                    empty="No repeat cases — good.")
    rows = [
        [_cell(r["student__name"] or "Learner"),
         _cell(r["student__student_class__name"] or "—"),
         _cell(f"{r['n']}", c="#b91c1c" if r["n"] >= 4 else "#b45309")]
        for r in rows_q
    ]
    repeat_sum = sum(r["n"] for r in rows_q)
    insights = [
        f"{len(rows_q)} learners account for {repeat_sum} of {all_n} cases "
        f"({_pct(repeat_sum, all_n):.0f}%) — a small group driving most of the load.",
        f"Worst: {rows[0][0]['v']} with {rows[0][2]['v']} cases — behaviour plan worth a call home.",
    ]
    return _sec(
        ctx, "disc_repeat", "Repeat Cases",
        subtitle="Learners with 2+ cases · last 12 months", insights=insights,
        headers=["Learner", "Class", "Cases"], rows=rows,
        empty="No repeat cases — good.",
    )


# ============================================================== OPERATIONS SECTIONS
def sec_ops_staff(ctx):
    if not ctx["perms"].get("teacher_attendance") or ctx["school"] is None:
        return None
    d30 = timezone.localdate() - timedelta(days=29)
    rows_q = TeacherAttendance.objects.filter(
        teacher__school=ctx["school"], date__gte=d30).values(
        "status").annotate(n=Count("id"))
    by = {r["status"]: r["n"] for r in rows_q}
    if not by:
        return _sec(ctx, "ops_staff", "Staff Attendance",
                    empty="No staff sign-ins recorded in the last 30 days.")
    total = sum(by.values()) or 1
    order = ["Present", "Absent", "OffDuty"]
    rows = [
        [_cell(s), _cell(f"{by.get(s, 0):,}"),
         _cell(f"{_pct(by.get(s, 0), total):.1f}%")]
        for s in order if by.get(s) or s in ("Present", "Absent")
    ]
    rate = _pct(by.get("Present", 0), total)
    insights = [
        f"Staff present {rate:.1f}% of the time over the last 30 days "
        f"({by.get('Present', 0):,} of {total:,} sign-ins).",
        (f"{by.get('Absent', 0)} absence records — cross-check against the "
         f"learner attendance dips above." if by.get("Absent") else
         "No staff absences recorded in the window."),
    ]
    return _sec(
        ctx, "ops_staff", "Staff Attendance",
        subtitle="Last 30 days", insights=insights,
        headers=["Status", "Sign-ins", "Share"], rows=rows,
        chart={"type": "doughnut", "labels": [s for s in order if by.get(s)],
               "datasets": [{"label": "Staff",
                             "data": [by.get(s, 0) for s in order if by.get(s)],
                             "colors": ["#10b981", "#ef4444", "#94a3b8"]}]},
        empty="No staff sign-ins recorded in the last 30 days.",
    )


def sec_ops_library(ctx):
    if not ctx["perms"].get("library"):
        return None
    from modules.library.models import Book, BookCopy, BookLoan  # lazy: module dep

    if ctx["school"] is None:
        return None
    d90 = timezone.localdate() - timedelta(days=89)
    loans = BookLoan.objects.filter(school=ctx["school"]).aggregate(
        n90=Count("id", filter=Q(borrowed_at__gte=d90)),
        out_now=Count("id", filter=Q(status="borrowed")),
        overdue=Count("id", filter=Q(status="borrowed", due_date__lt=timezone.localdate())),
    )
    copies = BookCopy.objects.filter(book__school=ctx["school"]).aggregate(
        copies=Count("id"), available=Count("id", filter=Q(status="available")))
    titles = Book.objects.filter(school=ctx["school"]).count()
    top = (BookLoan.objects.filter(
               school=ctx["school"], student__isnull=False,
               borrowed_at__gte=timezone.localdate() - timedelta(days=364))
           .values("student__name").annotate(n=Count("id")).order_by("-n").first())
    rows = [
        [_cell("Titles"), _cell(f"{titles:,}")],
        [_cell("Copies (available)"), _cell(f"{copies['copies']:,} ({copies['available']:,})")],
        [_cell("Loans · 90 days"), _cell(f"{loans['n90']:,}")],
        [_cell("On loan now"), _cell(f"{loans['out_now']:,}")],
        [_cell("Overdue", c="#b91c1c" if loans["overdue"] else "#15803d"),
         _cell(f"{loans['overdue']:,}", c="#b91c1c" if loans["overdue"] else "")],
    ]
    insights = [
        (f"{loans['overdue']} loans overdue — chase list first."
         if loans["overdue"] else "Nothing overdue — the circulation desk is on top of it."),
        (f"Most active reader this year: {top['student__name']} ({top['n']} loans)."
         if top else "No circulation recorded in the last 12 months."),
    ]
    return _sec(
        ctx, "ops_library", "Library Circulation",
        subtitle="Collection & loans", insights=insights,
        headers=["Metric", "Value"], rows=rows,
        empty="No library records yet.",
    )


def sec_ops_transport(ctx):
    if not ctx["perms"].get("transport"):
        return None
    from modules.transport.models import Vehicle  # lazy

    if ctx["school"] is None:
        return None
    rows_q = Vehicle.objects.filter(school=ctx["school"]).values(
        "status").annotate(n=Count("id"))
    if not rows_q:
        return _sec(ctx, "ops_transport", "Fleet Status",
                    empty="No vehicles registered yet.")
    total = sum(r["n"] for r in rows_q) or 1
    palette = ["#10b981", "#f59e0b", "#94a3b8", "#ef4444"]
    rows = [
        [_cell((r["status"] or "Unknown").title()), _cell(f"{r['n']}"),
         _cell(f"{_pct(r['n'], total):.0f}%")]
        for r in rows_q
    ]
    active = next((r["n"] for r in rows_q if r["status"] == "active"), 0)
    insights = [
        f"{active} of {total} vehicles are in active service.",
        (f"{total - active} vehicles are off the road (maintenance/grounded/retired) — "
         f"route capacity check worth running." if total - active else
         "Entire fleet is in service."),
    ]
    return _sec(
        ctx, "ops_transport", "Fleet Status",
        subtitle="Vehicles by operating status", insights=insights,
        headers=["Status", "Vehicles", "Share"], rows=rows,
        chart={"type": "doughnut",
               "labels": [(r["status"] or "Unknown").title() for r in rows_q],
               "datasets": [{"label": "Fleet", "data": [r["n"] for r in rows_q],
                             "colors": palette}]},
        empty="No vehicles registered yet.",
    )


def sec_ops_health(ctx):
    if not ctx["perms"].get("health"):
        return None
    from modules.health.models import ClinicVisit  # lazy

    if ctx["school"] is None:
        return None
    since = timezone.now() - timedelta(days=89)
    rows_q = ClinicVisit.objects.filter(school=ctx["school"], visit_datetime__gte=since).values(
        "urgency").annotate(n=Count("id"))
    if not rows_q:
        return _sec(ctx, "ops_health", "Sickbay Visits",
                    empty="No clinic visits in the last 90 days.")
    by = {r["urgency"]: r["n"] for r in rows_q}
    total = sum(by.values()) or 1
    order = ["non_urgent", "urgent", "emergency"]
    labels = {"non_urgent": "Non-urgent", "urgent": "Urgent", "emergency": "Emergency"}
    rows = [
        [_cell(labels.get(k, k.title())), _cell(f"{by.get(k, 0):,}"),
         _cell(f"{_pct(by.get(k, 0), total):.1f}%")]
        for k in order if by.get(k)
    ]
    serious = by.get("urgent", 0) + by.get("emergency", 0)
    insights = [
        f"{total} sickbay visits in 90 days; {serious} needed urgent attention.",
        (f"Emergency cases: {by.get('emergency', 0)} — ensure referral contacts are current."
         if by.get("emergency") else "No emergencies recorded in the window."),
    ]
    return _sec(
        ctx, "ops_health", "Sickbay Visits",
        subtitle="Last 90 days by urgency", insights=insights,
        headers=["Urgency", "Visits", "Share"], rows=rows,
        chart={"type": "doughnut",
               "labels": [labels.get(k, k.title()) for k in order if by.get(k)],
               "datasets": [{"label": "Visits", "data": [by.get(k, 0) for k in order if by.get(k)],
                             "colors": ["#10b981", "#f59e0b", "#ef4444"]}]},
        empty="No clinic visits in the last 90 days.",
    )


# ============================================================= HEALTH SCORE SECTION
def sec_health_score(ctx):
    kpis, raw = compute_kpis(ctx)
    if ctx["school"] is None:
        return _sec(ctx, "health_score", "School Health Score",
                    empty="No school linked to this account.")
    pillars = []

    def add(name, value):
        if value is None:
            return
        score = max(0.0, min(100.0, float(value)))
        label, color = _band(score)
        pillars.append({"name": name, "score": round(score, 1),
                        "band": label, "color": color})

    add("Academics", raw.get("mean"))
    add("Attendance", raw.get("att"))
    add("Finance", raw.get("fees_pct"))
    if ctx["perms"].get("teacher_attendance"):
        d30 = timezone.localdate() - timedelta(days=29)
        ta = TeacherAttendance.objects.filter(
            teacher__school=ctx["school"], date__gte=d30).values(
            "status").annotate(n=Count("id"))
        by = {r["status"]: r["n"] for r in ta}
        total = sum(by.values())
        add("Staff", _pct(by.get("Present", 0), total) if total else None)
    if raw.get("enrol"):
        # 100 minus the per-100 case load, floored at 0.
        add("Discipline", max(0.0, 100.0 - raw.get("disc_idx", 0) * 5))

    if not pillars:
        return _sec(ctx, "health_score", "School Health Score",
                    empty="Not enough data to score yet.")
    overall = round(sum(p["score"] for p in pillars) / len(pillars), 1)
    o_band, o_color = _band(overall)
    rows = [
        [_cell(p["name"]), _cell(f"{p['score']:.1f}"),
         _cell(p["band"], c=p["color"])]
        for p in pillars
    ]
    rows.append([_cell("Overall", c="#16324f"), _cell(f"{overall:.1f}", c=o_color),
                 _cell(o_band, c=o_color)])
    weakest = min(pillars, key=lambda p: p["score"])
    strongest = max(pillars, key=lambda p: p["score"])
    insights = [
        f"Overall health score {overall:.1f}/100 — {o_band}.",
        f"Strongest pillar: {strongest['name']} ({strongest['score']:.0f}). "
        f"Weakest: {weakest['name']} ({weakest['score']:.0f}) — that is where next term's "
        f"improvement plan should start.",
    ]
    return _sec(
        ctx, "health_score", "School Health Score",
        subtitle="Five weighted pillars, 0–100 · board-ready snapshot",
        insights=insights,
        headers=["Pillar", "Score", "Status"], rows=rows,
        chart={"type": "radar", "labels": [p["name"] for p in pillars],
               "datasets": [{"label": "Score", "data": [p["score"] for p in pillars],
                             "color": "#4f46e5", "unit": ""}],
               "options": {"max": 100}},
        empty="Not enough data to score yet.",
    )


# ==================================================== STATISTICAL ADD-ON SECTIONS
# Optional modules a school switches on from "Modify Analytics". They answer
# decision questions the descriptive cards cannot: how spread out is each
# subject, which class is internally uneven, which subjects move together, and
# which learners sit statistically far from the cohort.

def _latest_exam_marks(ctx):
    """(exam_name, [rows]) for the newest exam in scope (1 query)."""
    if "latest_marks" in ctx["_memo"]:
        return ctx["_memo"]["latest_marks"]
    per_exam = _per_exam(ctx)
    if not per_exam:
        return None, []
    exam_id = per_exam[0]["exam_id"]
    rows = list(
        ctx["results"].filter(exam_id=exam_id, marks__isnull=False).values(
            "subject__name", "student_id",
            "student__student_class__name", "marks"))
    ctx["_memo"]["latest_marks"] = (per_exam[0]["name"], rows)
    return ctx["_memo"]["latest_marks"]


def sec_stat_descriptives(ctx):
    exam_name, rows = _latest_exam_marks(ctx)
    if not rows:
        return _sec(ctx, "stat_descriptives", "Descriptive Statistics by Subject",
                    empty="No marks in the current scope yet.")
    by_subject = {}
    for r in rows:
        by_subject.setdefault(r["subject__name"] or "—", []).append(float(r["marks"]))
    pm = ctx["pass_mark"]
    out = []
    for subject, marks in by_subject.items():
        mean = sum(marks) / len(marks)
        sd = _stdev(marks)
        med = _median(marks)
        passed = sum(1 for m in marks if pm is not None and m >= pm)
        out.append({
            "subject": subject, "n": len(marks), "mean": mean, "sd": sd,
            "med": med, "min": min(marks), "max": max(marks),
            "pass": _pct(passed, len(marks)) if pm is not None else None,
        })
    out.sort(key=lambda r: r["mean"], reverse=True)
    table = [[
        _cell(r["subject"]),
        _cell(r["n"]),
        _cell(f"{r['mean']:.1f}", c="#15803d" if r["mean"] >= (pm or 0) else "#b91c1c"),
        _cell(f"{r['med']:.1f}"),
        _cell(f"{r['sd']:.1f}" if r["sd"] is not None else "—"),
        _cell(f"{r['min']:.0f}"), _cell(f"{r['max']:.0f}"),
        _cell(f"{r['pass']:.1f}%" if r["pass"] is not None else "—"),
    ] for r in out]
    spread = max((r for r in out if r["sd"] is not None),
                 key=lambda r: r["sd"], default=None)
    insights = [
        f"Highest mean: {out[0]['subject']} ({out[0]['mean']:.1f}%). "
        f"Lowest: {out[-1]['subject']} ({out[-1]['mean']:.1f}%).",
        (f"{spread['subject']} has the widest spread (SD {spread['sd']:.1f}) — "
         f"the average hides a divided class; pair strong and weak learners there."
         if spread and spread["sd"] >= 10 else
         "Spread is tight across subjects (SD under 10) — teaching is consistent."),
        "Standard deviation is population SD: roughly two-thirds of marks sit within one SD of the mean.",
    ]
    return _sec(
        ctx, "stat_descriptives", "Descriptive Statistics by Subject",
        subtitle=f"Mean · median · SD · range · pass rate · {exam_name or 'latest exam'}",
        insights=insights,
        headers=["Subject", "N", "Mean", "Median", "Std dev", "Min", "Max", "Pass %"],
        rows=table,
        chart={"type": "bar", "labels": [r["subject"] for r in out],
               "datasets": [{"label": "Mean %", "data": [round(r["mean"], 1) for r in out],
                             "color": "#155eef"}]},
        empty="No marks in the current scope yet.",
    )


def sec_stat_quartiles(ctx):
    exam_name, rows = _latest_exam_marks(ctx)
    if not rows:
        return _sec(ctx, "stat_quartiles", "Quartile Bands by Class",
                    empty="No marks in the current scope yet.")
    by_class = {}
    for r in rows:
        by_class.setdefault(r["student__student_class__name"] or "—", []).append(
            float(r["marks"]))
    out = []
    for klass, marks in by_class.items():
        q1, med, q3 = _quartiles(marks)
        out.append({"cls": klass, "n": len(marks), "q1": q1, "med": med,
                    "q3": q3, "iqr": (q3 - q1) if None not in (q1, q3) else None})
    out.sort(key=lambda r: (r["med"] is None, -(r["med"] or 0)))
    table = [[
        _cell(r["cls"]), _cell(r["n"]),
        _cell(f"{r['q1']:.1f}" if r["q1"] is not None else "—"),
        _cell(f"{r['med']:.1f}" if r["med"] is not None else "—"),
        _cell(f"{r['q3']:.1f}" if r["q3"] is not None else "—"),
        _cell(f"{r['iqr']:.1f}" if r["iqr"] is not None else "—"),
    ] for r in out]
    widest = max((r for r in out if r["iqr"] is not None),
                 key=lambda r: r["iqr"], default=None)
    insights = [
        "Half of each class sits between Q1 and Q3; the IQR is the width of that middle half.",
        (f"{widest['cls']} has the widest middle half (IQR {widest['iqr']:.1f} marks) — "
         f"differentiated teaching pays off most there." if widest else
         "Not enough marks per class to compare spread yet."),
    ]
    return _sec(
        ctx, "stat_quartiles", "Quartile Bands by Class",
        subtitle=f"Q1 · median · Q3 · IQR · {exam_name or 'latest exam'}",
        insights=insights,
        headers=["Class", "N", "Q1", "Median", "Q3", "IQR"],
        rows=table,
        chart={"type": "bar", "labels": [r["cls"] for r in out],
               "datasets": [
                   {"label": "Q1", "data": [round(r["q1"], 1) if r["q1"] is not None else None for r in out], "color": "#94a3b8"},
                   {"label": "Median", "data": [round(r["med"], 1) if r["med"] is not None else None for r in out], "color": "#155eef"},
                   {"label": "Q3", "data": [round(r["q3"], 1) if r["q3"] is not None else None for r in out], "color": "#087f5b"},
               ]},
        empty="No marks in the current scope yet.",
    )


def sec_stat_correlation(ctx):
    rows_q = list(
        ctx["results"].filter(marks__isnull=False)
        .values("student_id", "subject__name")
        .annotate(avg=Avg("marks"), n=Count("id")))
    if not rows_q:
        return _sec(ctx, "stat_correlation", "Subject Correlation Matrix",
                    empty="No marks to correlate yet.")
    per_subject = {}
    for r in rows_q:
        per_subject.setdefault(r["subject__name"] or "—", {})[r["student_id"]] = float(r["avg"])
    # Correlation needs a few shared learners to mean anything.
    subjects = [s for s, marks in per_subject.items() if len(marks) >= 3]
    subjects.sort(key=lambda s: len(per_subject[s]), reverse=True)
    subjects = subjects[:6]
    if len(subjects) < 2:
        return _sec(ctx, "stat_correlation", "Subject Correlation Matrix",
                    empty="At least two subjects with three or more learners are needed.")

    pairs_found = []
    headers = ["Subject"] + [s[:12] for s in subjects]
    table = []
    for s1 in subjects:
        cells = [_cell(s1)]
        for s2 in subjects:
            if s1 == s2:
                cells.append(_cell("1.00", c="#94a3b8"))
                continue
            shared = set(per_subject[s1]).intersection(per_subject[s2])
            r = _pearson([(per_subject[s1][sid], per_subject[s2][sid]) for sid in shared])
            if r is None:
                cells.append(_cell("—"))
                continue
            if s1 < s2:
                pairs_found.append((s1, s2, r))
            colour = "#15803d" if r >= 0.4 else "#b91c1c" if r <= -0.2 else ""
            cells.append(_cell(f"{r:+.2f}", c=colour))
        table.append(cells)

    strongest = max(pairs_found, key=lambda p: p[2], default=None)
    weakest = min(pairs_found, key=lambda p: p[2], default=None)
    insights = [
        "Pearson r: +1 means two subjects rise and fall together, 0 means unrelated, negative means they trade off.",
        (f"Strongest link: {strongest[0]} ↔ {strongest[1]} (r = {strongest[2]:+.2f}) — "
         f"a weakness in one usually shows in the other; plan interventions together."
         if strongest and strongest[2] >= 0.4 else
         "No strong positive link yet — subject performance is largely independent."),
    ]
    if weakest and weakest[2] <= -0.2:
        insights.append(
            f"Watch {weakest[0]} ↔ {weakest[1]} (r = {weakest[2]:+.2f}): learners who do "
            f"well in one tend to do poorly in the other.")
    return _sec(
        ctx, "stat_correlation", "Subject Correlation Matrix",
        subtitle="Pearson correlation between subjects · shared learners, all exams in scope",
        insights=insights, headers=headers, rows=table,
        empty="No marks to correlate yet.",
    )


def sec_stat_outliers(ctx):
    rows_q = list(
        ctx["results"].filter(marks__isnull=False)
        .values("student_id", "student__name", "student__student_class__name")
        .annotate(avg=Avg("marks"), n=Count("id")))
    averages = [float(r["avg"]) for r in rows_q if r["avg"] is not None]
    if len(averages) < 3:
        return _sec(ctx, "stat_outliers", "Statistical Outliers",
                    empty="At least three learners with marks are needed.")
    mean = sum(averages) / len(averages)
    sd = _stdev(averages)
    if not sd:
        return _sec(ctx, "stat_outliers", "Statistical Outliers",
                    empty="Every learner has the same average — nothing stands out.")
    flagged = []
    for r in rows_q:
        if r["avg"] is None:
            continue
        z = (float(r["avg"]) - mean) / sd
        if abs(z) >= 2:
            flagged.append({"name": r["student__name"] or "Learner",
                            "cls": r["student__student_class__name"] or "—",
                            "avg": float(r["avg"]), "z": z, "n": r["n"]})
    flagged.sort(key=lambda r: r["z"])
    table = [[
        _cell(r["name"]), _cell(r["cls"]),
        _cell(f"{r['avg']:.1f}%"),
        _cell(f"{r['z']:+.2f}", c="#15803d" if r["z"] > 0 else "#b91c1c"),
        _cell(r["n"]),
    ] for r in flagged]
    insights = [
        f"School mean {mean:.1f}%, SD {sd:.1f}. A |z| ≥ 2 is a genuine statistical outlier, not noise.",
        (f"{len(flagged)} learner(s) sit two SDs from the mean — verify the marks, then "
         f"plan enrichment or support rather than waiting for the next exam." if flagged else
         "No learner is more than two SDs from the mean — results are evenly distributed."),
    ]
    return _sec(
        ctx, "stat_outliers", "Statistical Outliers",
        subtitle="Learners ≥ 2 standard deviations from the school mean · all exams in scope",
        insights=insights,
        headers=["Learner", "Class", "Average", "z-score", "Marks"],
        rows=table, empty="No statistical outliers in this scope.",
    )


def _wilson_interval(passed, total, z=1.96):
    """95% Wilson score interval for a proportion (stable at small n)."""
    if not total:
        return None, None
    p = passed / total
    denom = 1 + (z * z) / total
    centre = (p + (z * z) / (2 * total)) / denom
    half = (z * math.sqrt((p * (1 - p) + (z * z) / (4 * total)) / total)
            / denom)
    return max(0.0, centre - half), min(1.0, centre + half)


def sec_stat_confidence(ctx):
    """Pass-rate confidence intervals: is a class gap real or sampling noise?"""
    pm = ctx["pass_mark"]
    if pm is None:
        return _sec(ctx, "stat_pass_ci", "Pass-Rate Confidence Intervals",
                    empty="No pass mark is configured for the active grading system.")
    rows_q = list(
        ctx["results"].filter(marks__isnull=False)
        .values("student__student_class__name")
        .annotate(
            marked=Count("id"),
            learners=Count("student_id", distinct=True),
            passed=Count("id", filter=Q(marks__gte=pm)))
        .order_by("student__student_class__name"))
    rows_q = [r for r in rows_q if r["marked"] >= 5]
    if not rows_q:
        return _sec(ctx, "stat_pass_ci", "Pass-Rate Confidence Intervals",
                    empty="At least one class with five or more marks is needed.")
    total_marked = sum(r["marked"] for r in rows_q)
    total_passed = sum(r["passed"] for r in rows_q)
    school_pct = _pct(total_passed, total_marked)

    table = []
    verdicts = {"above": [], "below": [], "noise": []}
    for r in rows_q:
        low, high = _wilson_interval(r["passed"], r["marked"])
        pct = _pct(r["passed"], r["marked"])
        if low is None:
            continue
        if low * 100 > school_pct + 0.5:
            verdict, tone = "Above school", "#15803d"
            verdicts["above"].append(r["student__student_class__name"] or "—")
        elif high * 100 < school_pct - 0.5:
            verdict, tone = "Below school", "#b91c1c"
            verdicts["below"].append(r["student__student_class__name"] or "—")
        else:
            verdict, tone = "Within noise", "#64748b"
            verdicts["noise"].append(r["student__student_class__name"] or "—")
        table.append([
            _cell(r["student__student_class__name"] or "—"),
            _cell(r["learners"]),
            _cell(r["marked"]),
            _cell(f"{pct:.1f}%"),
            _cell(f"{low * 100:.1f}–{high * 100:.1f}%"),
            _cell(verdict, c=tone),
        ])

    insights = [
        f"School pass rate is {school_pct:.1f}%. The 95% interval is the range the "
        f"true pass rate could plausibly sit in at this sample size.",
        ("Overlapping intervals mean a gap can be noise; only a non-overlapping "
         "interval is safe to act on."),
    ]
    if verdicts["below"]:
        insights.append(
            "Genuinely below the school: " + ", ".join(verdicts["below"][:4]) +
            " — investigate teaching, attendance and entry patterns there first.")
    if verdicts["above"]:
        insights.append(
            "Genuinely above the school: " + ", ".join(verdicts["above"][:4]) +
            " — capture what they do differently.")
    return _sec(
        ctx, "stat_pass_ci", "Pass-Rate Confidence Intervals",
        subtitle="Wilson 95% intervals per class · marks in scope · classes with 5+ marks",
        insights=insights,
        headers=["Class", "Learners", "Marks", "Pass %", "95% CI", "Verdict"],
        rows=table, empty="At least one class with five or more marks is needed.",
    )


def _variance(values):
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return sum((v - mean) ** 2 for v in values) / (len(values) - 1)


def sec_stat_effect(ctx):
    """Cohen's d: how large is each class's gap against the rest of the school?"""
    rows_q = list(
        ctx["results"].filter(marks__isnull=False)
        .values("student_id", "student__student_class__name")
        .annotate(avg=Avg("marks")))
    by_class = {}
    for r in rows_q:
        if r["avg"] is None:
            continue
        by_class.setdefault(r["student__student_class__name"] or "—", []).append(
            float(r["avg"]))
    groups = {k: v for k, v in by_class.items() if len(v) >= 3}
    if len(groups) < 2:
        return _sec(ctx, "stat_effect", "Effect Size Between Classes",
                    empty="At least two classes with three or more learners are needed.")
    every = [v for values in groups.values() for v in values]
    school_mean = sum(every) / len(every)

    table = []
    effects = []
    for name, values in groups.items():
        rest = [v for other, vals in groups.items() if other != name for v in vals]
        var_a, var_b = _variance(values), _variance(rest)
        if not var_a or not var_b or len(rest) < 2:
            continue
        pooled = math.sqrt(
            ((len(values) - 1) * var_a + (len(rest) - 1) * var_b)
            / (len(values) + len(rest) - 2))
        if not pooled:
            continue
        mean = sum(values) / len(values)
        d = (mean - (sum(rest) / len(rest))) / pooled
        size = ("Negligible" if abs(d) < 0.2 else "Small" if abs(d) < 0.5
                else "Medium" if abs(d) < 0.8 else "Large")
        colour = "#15803d" if d >= 0.5 else "#b91c1c" if d <= -0.5 else ""
        table.append([
            _cell(name), _cell(len(values)), _cell(f"{mean:.1f}%"),
            _cell(f"{school_mean:.1f}%"),
            _cell(f"{mean - school_mean:+.1f}", c=colour),
            _cell(f"{d:+.2f}", c=colour), _cell(size, c=colour),
        ])
        effects.append((name, d, mean))
    if not table:
        return _sec(ctx, "stat_effect", "Effect Size Between Classes",
                    empty="Not enough spread between classes to estimate an effect size.")
    table.sort(key=lambda row: float(row[5]["v"]), reverse=True)
    effects.sort(key=lambda e: e[1], reverse=True)
    strongest = effects[0]
    insights = [
        "Cohen's d compares a class average with the rest of the school in standard "
        "deviation units: 0.2 is small, 0.5 medium, 0.8 large.",
        (f"Largest gap: {strongest[0]} is {strongest[1]:+.2f} SD from the rest "
         f"(mean {strongest[2]:.1f}%). A medium/large gap is a teaching or intake "
         f"difference worth investigating, not random noise.")
        if abs(strongest[1]) >= 0.2 else
        "Every class sits within a negligible distance of the school mean — no "
        "class-level intervention is indicated by results alone.",
    ]
    return _sec(
        ctx, "stat_effect", "Effect Size Between Classes",
        subtitle="Cohen's d of each class against the rest · learner averages",
        insights=insights,
        headers=["Class", "Learners", "Mean", "School mean", "Gap", "Cohen's d", "Size"],
        rows=table, empty="At least two classes with three or more learners are needed.",
    )


def sec_stat_difficulty(ctx):
    """Subject difficulty index: subject mean against the school mean."""
    rows_q = list(
        ctx["results"].filter(marks__isnull=False)
        .values("subject__name")
        .annotate(avg=Avg("marks"), n=Count("id"),
                  learners=Count("student_id", distinct=True))
        .order_by("avg"))
    rows_q = [r for r in rows_q if r["avg"] is not None and r["n"] >= 3]
    if len(rows_q) < 2:
        return _sec(ctx, "stat_difficulty", "Subject Difficulty Index",
                    empty="At least two subjects with three or more marks are needed.")
    school_mean = sum(float(r["avg"]) * r["n"] for r in rows_q) / sum(r["n"] for r in rows_q)

    table = []
    for r in rows_q:
        mean = float(r["avg"])
        index = mean - school_mean
        if index <= -5:
            band, tone = "Harder", "#b91c1c"
        elif index >= 5:
            band, tone = "Easier", "#15803d"
        else:
            band, tone = "In line", "#64748b"
        table.append([
            _cell(r["subject__name"] or "—"), _cell(r["n"]),
            _cell(r["learners"]), _cell(f"{mean:.1f}%"),
            _cell(f"{school_mean:.1f}%"),
            _cell(f"{index:+.1f}", c=tone), _cell(band, c=tone),
        ])
    hardest = rows_q[0]
    easiest = rows_q[-1]
    insights = [
        f"School mean across these subjects is {school_mean:.1f}%; the index is the "
        f"subject mean minus that. ±5 points is the practical signal band.",
        (f"Hardest: {hardest['subject__name']} at {float(hardest['avg']):.1f}% "
         f"({float(hardest['avg']) - school_mean:+.1f}). Check marking rigour, "
         f"teacher coverage and timetabling before assuming learner weakness."),
        (f"Easiest: {easiest['subject__name']} at {float(easiest['avg']):.1f}% "
         f"({float(easiest['avg']) - school_mean:+.1f}). A very easy subject can "
         f"inflate the school mean — review its assessment demand."),
    ]
    return _sec(
        ctx, "stat_difficulty", "Subject Difficulty Index",
        subtitle="Subject mean against the school mean · marks in scope",
        insights=insights,
        headers=["Subject", "Marks", "Learners", "Mean", "School mean", "Index", "Band"],
        rows=table, empty="At least two subjects with three or more marks are needed.",
    )


# ============================================================================
# Registry
# ============================================================================
_TAB_SECTIONS = {
    "academics": [
        sec_exam_trend, sec_grade_distribution, sec_class_league,
        sec_subject_matrix, sec_subject_strength, sec_parity,
        sec_top_performers, sec_needs_attention, sec_movers,
        sec_value_added, sec_at_risk, sec_promotion,
    ],
    "learners": [
        sec_learner_all, sec_learner_subjects, sec_learner_attendance,
        sec_learner_discipline,
    ],
    "attendance": [
        sec_att_trend, sec_att_classes, sec_att_chronic, sec_att_weekdays,
        sec_att_correlation,
    ],
    "finance": [
        sec_fin_collection, sec_fin_aging, sec_fin_monthly, sec_fin_methods,
        sec_fin_categories, sec_fin_by_class,
    ],
    "discipline": [
        sec_disc_trend, sec_disc_severity, sec_disc_resolution, sec_disc_repeat,
    ],
    "operations": [
        sec_ops_staff, sec_ops_library, sec_ops_transport, sec_ops_health,
    ],
    "health": [sec_health_score],
    "modify": [],
}

# Statistical add-ons: OFF until a school enables them in Modify Analytics.
_EXTRA_SECTIONS = {
    "stat_descriptives": sec_stat_descriptives,
    "stat_quartiles": sec_stat_quartiles,
    "stat_correlation": sec_stat_correlation,
    "stat_outliers": sec_stat_outliers,
    "stat_pass_ci": sec_stat_confidence,
    "stat_effect": sec_stat_effect,
    "stat_difficulty": sec_stat_difficulty,
}
_EXTRA_META = {
    "stat_descriptives": {
        "title": "Descriptive Statistics by Subject",
        "desc": "Mean, median, standard deviation, range and pass rate per subject — shows whether an average hides a divided class.",
        "tab": "academics"},
    "stat_quartiles": {
        "title": "Quartile Bands by Class",
        "desc": "Q1, median, Q3 and IQR per class — identifies classes that need differentiated teaching.",
        "tab": "academics"},
    "stat_correlation": {
        "title": "Subject Correlation Matrix",
        "desc": "Pearson correlation between subjects — reveals which subjects rise and fall together.",
        "tab": "academics"},
    "stat_outliers": {
        "title": "Statistical Outliers",
        "desc": "Learners two standard deviations from the school mean — catches both exceptional talent and hidden struggle.",
        "tab": "academics"},
    "stat_pass_ci": {
        "title": "Pass-Rate Confidence Intervals",
        "desc": "Is a gap between classes real or noise? Wilson 95% intervals per class, so you only act on genuine differences.",
        "tab": "academics", "is_new": True},
    "stat_effect": {
        "title": "Effect Size Between Classes",
        "desc": "How big is the gap (Cohen's d)? Separates a meaningful class difference from ordinary variation.",
        "tab": "academics", "is_new": True},
    "stat_difficulty": {
        "title": "Subject Difficulty Index",
        "desc": "Subject mean against school mean — flags subjects that are genuinely harder, or marking that is too generous.",
        "tab": "academics", "is_new": True},
}

_TAB_BLURB = {
    "academics": "Results, grade bands and the learners who need a decision this week.",
    "learners": "Every learner's subject journey, attendance and conduct in one place.",
    "attendance": "Patterns, chronic absence and the link between presence and achievement.",
    "finance": "Collection, ageing and where the school's fee book is exposed.",
    "discipline": "Trends, severity and repeat cases that need follow-up.",
    "operations": "Staff, library, fleet and clinic signals that affect learning.",
    "health": "One composite score across academics, attendance and finance.",
    "modify": "Build the board: pick the cards, trim their columns, add statistical "
              "tests and watch the report preview update before you save.",
}

_TABS = [
    ("academics", "Academics"),
    ("learners", "Learners"),
    ("attendance", "Attendance"),
    ("finance", "Finance"),
    ("discipline", "Discipline"),
    ("operations", "Operations"),
    ("health", "Health Score"),
    ("modify", "Custom analytics"),
]

#: Tabs that carry a "New" badge in the tab strip.
_NEW_TABS = {"modify"}


def _apply_column_prefs(spec, hidden_map):
    """Drop the columns a school hid from the settings tab."""
    drop = {i for i in hidden_map.get(spec["key"], set())
            if 0 <= i < len(spec["headers"])}
    if not drop:
        return spec
    spec["headers"] = [h for i, h in enumerate(spec["headers"]) if i not in drop]
    spec["rows"] = [[c for i, c in enumerate(row) if i not in drop]
                    for row in spec["rows"]]
    spec["ncols"] = len(spec["headers"])
    return spec


def _build_sections(ctx, tabs, include_hidden=False, apply_columns=True):
    """Build the requested tabs' sections.

    ``include_hidden`` powers the Modify Analytics catalogue: it returns every
    section (including removed ones and every statistical add-on) so the
    settings form can list their columns. Normal renders obey the school's
    saved preferences.
    """
    hidden = set() if include_hidden else ctx.get("hidden_sections", set())
    extras = set(_EXTRA_SECTIONS) if include_hidden else ctx.get("extra_modules", set())
    hidden_columns = {} if not apply_columns else ctx.get("hidden_columns", {})
    out = []
    for tab in tabs:
        for fn in _TAB_SECTIONS.get(tab, []):
            spec = fn(ctx)
            if spec is None or spec["key"] in hidden:
                continue
            spec["tab"] = tab
            out.append(_apply_column_prefs(spec, hidden_columns))
        for key, fn in _EXTRA_SECTIONS.items():
            if _EXTRA_META[key]["tab"] != tab or key not in extras:
                continue
            spec = fn(ctx)
            if spec is None or spec["key"] in hidden:
                continue
            if apply_columns:
                spec = _apply_column_prefs(spec, hidden_columns)
            spec["tab"] = tab
            spec["extra"] = True
            out.append(spec)
    return out


def _catalog_from_sections(ctx, built):
    """Group already-built specs into the Custom-analytics catalogue."""
    hidden = ctx.get("hidden_sections", set())
    extras_on = ctx.get("extra_modules", set())
    groups = []
    for tab_key, tab_label in _TABS:
        if tab_key == "modify":
            continue
        cards = []
        for spec in built:
            if spec["tab"] != tab_key:
                continue
            meta = _EXTRA_META.get(spec["key"], {})
            cards.append({
                "key": spec["key"],
                "title": spec["title"],
                "subtitle": spec.get("subtitle", ""),
                "headers": spec["headers"],
                "hidden": spec["key"] in hidden,
                "hidden_cols": sorted(ctx.get("hidden_columns", {}).get(spec["key"], [])),
                "extra": spec["key"] in _EXTRA_SECTIONS,
                "enabled": spec["key"] in extras_on,
                "desc": meta.get("desc", ""),
                "is_new": bool(meta.get("is_new")),
            })
        if cards:
            builtins = [c for c in cards if not c["extra"]]
            groups.append({
                "key": tab_key, "label": tab_label, "cards": cards,
                "total": len(builtins),
                "shown": sum(1 for c in builtins if not c["hidden"]),
            })
    return groups


def _analytics_catalog(ctx):
    """Every card the school could show, grouped by tab, for the settings UI."""
    return _catalog_from_sections(ctx, _build_sections(
        ctx, [k for k, _ in _TABS if k != "modify"],
        include_hidden=True, apply_columns=False))


def _perm_fingerprint(ctx):
    """Ops cards are permission-gated, so caches must key on the callers' grants."""
    return "".join("1" if ctx["perms"].get(k) else "0" for k in
                   ("library", "transport", "health", "teacher_attendance"))


def _pref_signature(ctx):
    """Changes the moment a saved view changes — keeps board caches honest."""
    return hashlib.md5(json.dumps([
        sorted(ctx["hidden_sections"]),
        {k: sorted(v) for k, v in sorted(ctx["hidden_columns"].items())},
        sorted(ctx["extra_modules"]),
    ], sort_keys=True).encode()).hexdigest()[:10]


def _modify_specs(ctx):
    """Build (or reuse) every card spec for the Custom-analytics tab.

    The page needs the whole catalogue once: titles and columns for the
    builder, plus real rows for the live preview. The build is independent of
    the saved view (hidden cards and columns are applied when the catalogue
    and preview are assembled), so one cache entry serves every view and
    saving a view does not force a rebuild.
    """
    fph = hashlib.md5(_base_qs(ctx["f"], ctx["view_token"]).encode()).hexdigest()[:16]
    key = (f"analytics:v4:cat:{ctx['school'].pk}:{fph}:"
           f"{_perm_fingerprint(ctx)}")
    built = _cache_get(key)
    if built is None:
        built = _build_sections(
            ctx, [k for k, _ in _TABS if k != "modify"],
            include_hidden=True, apply_columns=False)
        _cache_set(key, built)
    return built


_NON_SUMMABLE = ("%", "rate", "avg", "average", "mean", "median", "ratio",
                 "share", "index", "grade", "band", "rank", "position",
                 # Labels: a column of class, subject or month names is a
                 # grouping key, never a measure to add up.
                 "class", "stream", "name", "subject", "learner", "student",
                 "teacher", "term", "exam", "month", "week", "day", "date",
                 "year", "prev", "movement", "code", "status", "gender",
                 "category", "type", "label", "title", "period")


def _preview_number(text):
    """A number we can safely add up, or None for labels, ranges and percentages."""
    value = str(text).strip()
    if not value or any(ch in value for ch in ("%", "/", "–", "—")):
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", value)
    if not cleaned or cleaned in ("-", ".", "-."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _fmt_num(value):
    return (f"{value:,.0f}" if abs(value - round(value)) < 0.05
            else f"{value:,.1f}")


def _preview_totals(headers, rows):
    """Column totals (and the three summary tiles) for the preview table.

    The first column is the row label (class, subject, age band), so it is
    never summed; averages, rates and percentages are skipped too, because a
    total of averages would be a lie.
    """
    sums, tiles = {}, []
    if not rows:
        return sums, tiles
    for index, header in enumerate(headers):
        if index == 0:
            continue
        label = (header or "").strip()
        if any(word in label.lower() for word in _NON_SUMMABLE):
            continue
        values, currency, usable = [], False, True
        for row in rows:
            cell = row[index] if index < len(row) else ""
            raw = cell.get("v") if isinstance(cell, dict) else cell
            text = str(raw if raw is not None else "").strip()
            if text in ("", "—", "-", "–"):
                continue
            if "KES" in text or "KSh" in text:
                currency = True
            number = _preview_number(text)
            if number is None:
                usable = False
                break
            values.append(number)
        if not usable or not values:
            continue
        prefix = "KES " if currency else ""
        sums[index] = prefix + _fmt_num(sum(values))
        if len(tiles) < 3:
            tiles.append({"i": index, "label": label or f"Column {index + 1}",
                          "value": sums[index]})
    return sums, tiles


def _preview_from_spec(ctx, spec):
    """One card as the preview pane needs it: trimmed columns, capped rows."""
    headers = spec.get("headers") or []
    rows = spec.get("rows") or []
    drop = {i for i in ctx.get("hidden_columns", {}).get(spec["key"], ())
            if 0 <= i < len(headers)}
    if drop and len(drop) >= len(headers):
        drop = set()
    kept = [i for i in range(len(headers)) if i not in drop]

    preview_rows = []
    for row in rows[:PREVIEW_ROWS]:
        cells = []
        for index in kept:
            cell = row[index] if index < len(row) else {}
            if not isinstance(cell, dict):
                cell = {"v": cell}
            cells.append({"i": index, "v": cell.get("v", ""),
                          "c": cell.get("c", ""), "bg": cell.get("bg", "")})
        preview_rows.append(cells)

    sums, tiles = _preview_totals(headers, rows)
    totals = []
    if headers and rows:
        for index in kept:
            value = (f"Total ({len(rows)} row{'s' if len(rows) != 1 else ''})"
                     if index == 0 else sums.get(index, "—"))
            totals.append({"i": index, "v": value})

    return {
        "empty": False,
        "key": spec["key"],
        "title": spec["title"],
        "subtitle": spec.get("subtitle", ""),
        "tab": spec.get("tab", ""),
        "tab_label": dict(_TABS).get(spec.get("tab"), "Cards"),
        "headers": [{"i": i, "v": headers[i]} for i in kept],
        "rows": preview_rows,
        "ncols": len(kept),
        "totals": totals,
        "tiles": tiles,
        "insights": (spec.get("insights") or [])[:2],
        "included": spec["key"] not in ctx.get("hidden_sections", set()),
        "total_rows": len(rows),
        "truncated": len(rows) > PREVIEW_ROWS,
        "chart": bool(spec.get("chart")),
        "chart_json": _j(spec["chart"]) if spec.get("chart") else "{}",
        "empty_text": spec.get("empty", ""),
    }


def _preview_payload(ctx, built, focus=""):
    """Pick the card to preview: the requested one, else the first in the view."""
    cards = [spec for spec in built if not spec.get("extra")]
    hidden = ctx.get("hidden_sections", set())
    focus = (focus or "").strip()[:60]
    spec = next((card for card in cards if card["key"] == focus), None)
    if spec is None:
        spec = next((card for card in cards if card["key"] not in hidden), None)
    if spec is None and cards:
        spec = cards[0]
    if spec is None:
        return {
            "empty": True, "key": "", "title": "Nothing to preview yet",
            "subtitle": "", "tab": "", "tab_label": "", "headers": [],
            "rows": [], "ncols": 0, "totals": [], "tiles": [],
            "insights": [], "included": False, "total_rows": 0,
            "truncated": False, "chart": False, "chart_json": "{}",
            "empty_text": "Capture some results, attendance or fees and the "
                           "first card will appear here automatically.",
        }
    return _preview_from_spec(ctx, spec)


def _filter_options(school, base_results):
    """Dropdown data for the filter bar (4 small queries, cached)."""
    classes = list(SchoolClass.objects.filter(school=school).order_by("name")
                   .values_list("id", "name")) if school else []
    exams = [
        {"id": r["exam_id"], "name": r["exam__name"] or "Exam",
         "year": r["exam__year"], "term": r["exam__term__name"] or ""}
        for r in base_results.values("exam_id", "exam__name", "exam__year",
                                     "exam__term__name")
        .order_by("-exam__year", "-exam_id").distinct()[:12]
    ]
    terms = sorted({t for t in base_results.values_list("exam__term__name", flat=True).distinct() if t})
    streams = sorted({s for s in base_results.values_list("student__student_class__stream__name", flat=True).distinct() if s})
    students = [
        {"id": r["student_id"], "name": r["student__name"] or "Learner",
         "cls": r["student__student_class__name"] or "—"}
        for r in base_results.values(
            "student_id", "student__name", "student__student_class__name")
        .distinct().order_by("student__name")[:400]
    ]
    return {"classes": classes, "exams": exams, "terms": terms,
            "streams": streams, "students": students}


def _scope_label(f, options, school):
    bits = []
    if f["term"]:
        bits.append(f"Term: {f['term']}")
    if f["exam"]:
        name = next((e["name"] for e in options["exams"] if str(e["id"]) == f["exam"]), None)
        bits.append(f"Exam: {name or f['exam']}")
    if f["class"]:
        name = next((n for i, n in options["classes"] if str(i) == f["class"]), None)
        bits.append(f"Class: {name or f['class']}")
    if f["stream"]:
        bits.append(f"Stream: {f['stream']}")
    if f["student"]:
        st = Student.objects.filter(pk=f["student"]).only("name").first()
        if st:
            bits.append(f"Learner: {st.name}")
    return " · ".join(bits) if bits else "All classes · all terms"


def _base_qs(f, view=""):
    q = {k: f[k] for k in ("term", "exam", "class", "stream", "compare", "student") if f.get(k)}
    if view and view != "school":
        q["view"] = view
    return urlencode(q)


def _config_from_post(request, cards):
    """Read the Modify-Analytics form into a saved-view config."""
    # Built-in cards are visible unless unticked. Statistical add-ons are the
    # opposite: absent until a school ticks them on.
    shown = set(request.POST.getlist("show_section"))
    hidden = sorted(card["key"] for card in cards
                    if not card["extra"] and card["key"] not in shown)
    extras_on = sorted(key for key in _EXTRA_SECTIONS
                       if request.POST.get(f"extra_{key}") == "on")

    hidden_columns = {}
    for card in cards:
        # Statistical modules live in the right rail and have no column
        # controls, so their tables always render in full.
        if card["extra"]:
            continue
        n = len(card["headers"])
        if n <= 1:
            continue
        visible = {int(v) for v in request.POST.getlist(f"col_{card['key']}")
                   if str(v).isdigit()}
        drop = [i for i in range(n) if i not in visible]
        if len(drop) == n:      # never hide every column of a card
            drop = drop[1:]
        if drop:
            hidden_columns[card["key"]] = drop
    # Drop stale column prefs for statistical modules saved by older builds.
    hidden_columns = {k: v for k, v in hidden_columns.items()
                      if k not in _EXTRA_SECTIONS}
    return {"hidden_sections": hidden, "hidden_columns": hidden_columns,
            "extra_modules": extras_on}


# ============================================================================
# Views
# ============================================================================
@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_dashboard(request):
    """Tabbed analytics dashboard — computes only the active tab."""
    t0 = time.monotonic()
    school, results, feature, f = _scope(request)
    feature_on = bool(feature and feature.analytics)
    ctx = _build_ctx(request, school, results, feature, f)

    # Always present (grading tests + export footer read them): 2 queries.
    rules, legend = ctx["rules"], ctx["legend"]
    trend = _trend_context(ctx)
    view_token = ctx["view_token"]

    tab = f["tab"] if f["tab"] in _TAB_SECTIONS else "academics"
    tab_qs = {**f, "tab": ""}
    if view_token != "school":
        tab_qs["view"] = view_token
    tabs = []
    for key, label in _TABS:
        tab_qs["tab"] = key
        tabs.append({"key": key, "label": label, "is_new": key in _NEW_TABS,
                     "url": reverse("analytics_dashboard") + "?" + urlencode(
                         {k2: v for k2, v in tab_qs.items() if v})})
    base_qs = _base_qs(f, view_token)

    kpis, sections, catalog, options, scope_label = [], [], [], {
        "classes": [], "exams": [], "terms": [], "streams": [], "students": []}, ""
    preview = None
    perf = {"ms": 0, "queries": 0}

    if feature_on and school is not None:
        fph = hashlib.md5(base_qs.encode()).hexdigest()[:16]
        ck_a = f"analytics:v3:a:{school.pk}:{fph}"
        # Ops sections are permission-gated: the fingerprint must include the
        # caller's ops permissions or one user's cached cards could render for
        # another user without them.
        pf = _perm_fingerprint(ctx)
        # Saved Custom-analytics choices must invalidate the section cache the
        # moment an admin saves, not 60 seconds later.
        pref_sig = _pref_signature(ctx)
        ck_b = f"analytics:v3:b:{school.pk}:{fph}:{tab}:{pf}:{pref_sig}"
        cached_a, cached_b = _cache_get(ck_a), _cache_get(ck_b)
        if cached_a:
            kpis, raw, options, scope_label = cached_a
        else:
            kpis, raw = compute_kpis(ctx)
            options = _filter_options(
                school, Result.objects.filter(student__school=school))
            scope_label = _scope_label(f, options, school)
            _cache_set(ck_a, (kpis, raw, options, scope_label))
        if tab == "modify":
            built = _modify_specs(ctx)
            catalog = _catalog_from_sections(ctx, built)
            preview = _preview_payload(ctx, built, request.GET.get("preview"))
        elif cached_b:
            sections = cached_b
        else:
            sections = _build_sections(ctx, [tab])
            _cache_set(ck_b, sections)
    else:
        scope_label = "Analytics module is off for this school"

    charts = {s["key"]: s["chart"] for s in sections if s.get("chart")}
    perf["ms"] = int((time.monotonic() - t0) * 1000)
    try:
        perf["queries"] = len(connection.queries)
    except Exception:
        perf["queries"] = 0

    stat_cards = [card for group in catalog for card in group["cards"]
                  if card["extra"]]
    # The settings screen keeps the board compact: the three smaller tabs
    # share one group, exactly like a meeting agenda.
    modify_groups, other = [], None
    for group in catalog:
        if group["key"] in ("discipline", "operations", "health"):
            if other is None:
                other = {"key": "other", "label": "Discipline, Operations, Health",
                         "cards": [], "total": 0, "shown": 0}
                modify_groups.append(other)
            other["cards"].extend(group["cards"])
            other["total"] += group["total"]
            other["shown"] += group["shown"]
        else:
            modify_groups.append(group)
    selected_view = ctx["view"]
    views = _view_options(request, school) if school else []

    return render(request, "analytics/analytics_dashboard.html", {
        "title": f"Analytics · {(school.name if school else 'EduData Hub')}",
        "school": school,
        "feature": feature,
        "feature_on": feature_on,
        "kpis": kpis,
        "sections": sections,
        "catalog": catalog,
        "modify_groups": modify_groups,
        "stat_cards": stat_cards,
        "views": views,
        "active_view": view_token,
        "active_view_obj": selected_view,
        "view_scope": ctx["view_scope"],
        "view_shared": bool(selected_view and selected_view.is_shared),
        "view_name": (selected_view.name if selected_view else
                      (MY_VIEW_NAME if view_token == "my" else "School default")),
        "can_edit_school": _can_edit_school(request.user),
        "can_share": bool(selected_view is not None and
                          selected_view.name != MY_VIEW_NAME and
                          (selected_view.owner_id == request.user.id or
                           _can_edit_school(request.user))),
        "can_delete": bool(selected_view is not None and
                           selected_view.name != MY_VIEW_NAME and
                           (selected_view.owner_id == request.user.id or
                            _can_edit_school(request.user))),
        "can_save": (bool(feature_on and school) and
                     (view_token == "my" or
                      (selected_view is not None and
                       (selected_view.owner_id == request.user.id or
                        _can_edit_school(request.user))) or
                      (selected_view is None and _can_edit_school(request.user)))),
        "cards_shown": sum(g["shown"] for g in catalog),
        "cards_total": sum(g["total"] for g in catalog),
        "stats_on": sum(1 for card in stat_cards if card["enabled"]),
        "tab_blurb": _TAB_BLURB.get(tab, ""),
        "tabs": tabs,
        "active_tab": tab,
        "preview": preview,
        "today": timezone.localdate(),
        "charts_json": _j(charts),
        "grading_legend": legend,
        "grading_rules": rules,
        "trend": trend,
        "term_options": options["terms"],
        "exam_options": options["exams"],
        "class_options": options["classes"],
        "stream_options": options["streams"],
        "student_options": options.get("students", []),
        "f": f,
        "compare": f["compare"],
        "scope_label": scope_label,
        "base_qs": base_qs,
        "perf": perf,
    })


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_preview(request):
    """A single card's preview markup for the Custom-analytics builder.

    Fetching one card keeps selection changes instant without re-rendering the
    whole catalogue (or re-running every aggregate).
    """
    school, results, feature, f = _scope(request)
    if school is None or not (feature and feature.analytics):
        return JsonResponse(
            {"error": "Analytics is not available for this school."}, status=403)
    ctx = _build_ctx(request, school, results, feature, f)
    payload = _preview_payload(ctx, _modify_specs(ctx), request.GET.get("card"))
    html = render_to_string("analytics/_preview.html",
                            {"preview": payload}, request=request)
    return JsonResponse({"html": html,
                         "key": payload.get("key") or "",
                         "title": payload.get("title") or ""})


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_preferences(request):
    """Save the selected board view (school default, My view or a custom one)."""
    target = (request.POST.get("view") or "school").strip()
    back = reverse("analytics_dashboard") + "?tab=modify"
    if request.method != "POST":
        return redirect(back)

    school, results, feature, f = _scope(request)
    if school is None or feature is None:
        messages.error(request, "No school is linked to this account yet.")
        return redirect("analytics_dashboard")

    ctx = _build_ctx(request, school, results, feature, f)
    cards = [card for group in _analytics_catalog(ctx) for card in group["cards"]]
    config = _config_from_post(request, cards)

    if target in ("", "school"):
        if not _can_edit_school(request.user):
            messages.error(
                request,
                "Only a school admin can change the school-wide analytics board.")
            return redirect(back + "&view=school")
        stored = _config_json(config)
        feature.analytics_hidden_sections = stored["hidden_sections"]
        feature.analytics_hidden_columns = stored["hidden_columns"]
        feature.analytics_extra_modules = stored["extra_modules"]
        feature.save(update_fields=["analytics_hidden_sections",
                                    "analytics_hidden_columns",
                                    "analytics_extra_modules"])
        redirect_view = "school"
    elif target == "my":
        view = _my_view(school, request.user)
        if view is None:
            view = AnalyticsView.objects.create(
                school=school, owner=request.user, name=MY_VIEW_NAME,
                config=_config_json(config))
        else:
            view.config = _config_json(config)
            view.save(update_fields=["config", "updated_at"])
        redirect_view = "my"
    elif target.isdigit():
        view = _accessible_views(request, school).filter(pk=int(target)).first()
        if view is None:
            return HttpResponse("Unknown analytics view.", status=404)
        if view.owner_id != request.user.id and not _can_edit_school(request.user):
            return HttpResponse("You cannot edit this view.", status=403)
        view.config = _config_json(config)
        view.save(update_fields=["config", "updated_at"])
        redirect_view = str(view.pk)
    else:
        return HttpResponse("Unknown analytics view.", status=404)

    messages.success(
        request,
        "Analytics board updated. Removed cards stay available here so you can "
        "bring them back at any time.",
    )
    return redirect(back + f"&view={redirect_view}&saved=1")


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_view_create(request):
    """Create a private view as a copy of the one currently on screen."""
    back = reverse("analytics_dashboard") + "?tab=modify"
    if request.method != "POST":
        return redirect(back)
    school, results, feature, f = _scope(request)
    if school is None or feature is None:
        messages.error(request, "No school is linked to this account yet.")
        return redirect("analytics_dashboard")

    name = " ".join((request.POST.get("name") or "").split())[:80]
    if not name:
        messages.error(request, "Give the view a name first.")
        return redirect(back)
    if name.lower() == MY_VIEW_NAME.lower():
        name = f"{MY_VIEW_NAME} copy"

    source = (request.POST.get("source") or "school").strip()
    source_view = _view_from_token(request, school, source)
    config = (_clean_config(source_view.config) if source_view is not None
              else _feature_config(feature))

    # Names are unique per owner so repeated clicks do not spawn clones.
    existing = AnalyticsView.objects.filter(
        school=school, owner=request.user, name=name).first()
    if existing is not None:
        messages.error(request, f"You already have a view called “{name}”.")
        return redirect(back + f"&view={existing.pk}")
    view = AnalyticsView.objects.create(
        school=school, owner=request.user, name=name,
        config=_config_json(config))
    messages.success(request, f"“{name}” created. It is private until you share it.")
    return redirect(back + f"&view={view.pk}&created=1")


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_view_share(request):
    """Share/unshare one of the caller's saved views with the school."""
    back = reverse("analytics_dashboard") + "?tab=modify"
    if request.method != "POST":
        return redirect(back)
    school, _results, _feature, _f = _scope(request)
    if school is None:
        return redirect("analytics_dashboard")
    raw = (request.POST.get("view") or "").strip()
    if not raw.isdigit():
        return HttpResponse("Unknown analytics view.", status=404)
    view = _accessible_views(request, school).filter(pk=int(raw)).first()
    if view is None:
        return HttpResponse("Unknown analytics view.", status=404)
    if view.owner_id != request.user.id and not _can_edit_school(request.user):
        return HttpResponse("You cannot share this view.", status=403)
    if view.name == MY_VIEW_NAME:
        messages.error(
            request,
            "My view is your private layer. Create a named view to share it.")
        return redirect(back + "&view=my")
    view.is_shared = not view.is_shared
    view.save(update_fields=["is_shared", "updated_at"])
    messages.success(
        request,
        (f"“{view.name}” is now shared with everyone who can view results."
         if view.is_shared else f"“{view.name}” is private again."))
    return redirect(back + f"&view={view.pk}")


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_view_delete(request):
    """Delete a personal/shared view (never the school default)."""
    back = reverse("analytics_dashboard") + "?tab=modify"
    if request.method != "POST":
        return redirect(back)
    school, _results, _feature, _f = _scope(request)
    if school is None:
        return redirect("analytics_dashboard")
    raw = (request.POST.get("view") or "").strip()
    if not raw.isdigit():
        return HttpResponse("Unknown analytics view.", status=404)
    view = _accessible_views(request, school).filter(pk=int(raw)).first()
    if view is None:
        return HttpResponse("Unknown analytics view.", status=404)
    if view.owner_id != request.user.id and not _can_edit_school(request.user):
        return HttpResponse("You cannot delete this view.", status=403)
    name = view.name
    view.delete()
    messages.success(request, f"“{name}” deleted. The school default is unchanged.")
    return redirect(back)


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_pdf(request):
    """Branded PDF export: ``?section=<key>`` = one card, else board pack."""
    school, results, feature, f = _scope(request)
    if school is None:
        return HttpResponse("No school linked to your account.", status=403)
    ctx = _build_ctx(request, school, results, feature, f)
    feature_on = bool(feature and feature.analytics)

    kpis, _raw = compute_kpis(ctx) if feature_on else ([], {})
    trend = _trend_context(ctx)
    options = _filter_options(school, Result.objects.filter(student__school=school))
    scope_label = _scope_label(f, options, school)

    section_key = (request.GET.get("section") or "").strip()[:40]

    all_sections, groups = [], []
    if feature_on:
        # Build the cards first. Rendering the chart PNG of every card before
        # filtering to one made a single-card export do the whole board's work
        # (dozens of images), which is what users felt as a stalled download.
        built = _build_sections(ctx, [k for k, _ in _TABS])
        if section_key:
            match = next((s for s in built if s["key"] == section_key), None)
            if match is None:
                raise Http404("Unknown analytics section")
            match = dict(match, chart_png=_chart_data_uri(match))
            tab_label = dict(_TABS).get(match["tab"], "Analytics")
            groups = [{"tab_label": f"{tab_label} · {match['title']}",
                       "sections": [match]}]
            report_heading = match["title"]
            insights = match["insights"][:]
        else:
            # The board pack carries every card, each with its own chart.
            all_sections = [dict(spec, chart_png=_chart_data_uri(spec))
                            for spec in built]
            per_tab = {k: [] for k, _ in _TABS}
            for s in all_sections:
                per_tab[s["tab"]].append(s)
            groups = [
                {"tab_label": label, "sections": per_tab[key]}
                for key, label in _TABS if per_tab[key]
            ]
            # Board pack closes with the grading scale actually used. A board
            # with every card removed still gets a valid (legend-only) pack.
            if groups:
                groups[0]["sections"].append(sec_grading_legend(ctx))
            else:
                groups = [{"tab_label": "Grading scale",
                           "sections": [sec_grading_legend(ctx)]}]
            report_heading = "Analytics Board Pack"
            insights = [
                f"Headline: {_f(next((k['raw'] for k in kpis if k['label'] == 'Mean Score'), None))}% "
                f"school mean, {_f(next((k['raw'] for k in kpis if k['label'] == 'Pass Rate'), None))}% pass rate, "
                f"{_f(next((k['raw'] for k in kpis if k['label'] == 'Attendance (30d)'), None))}% attendance.",
                f"Sections below cover academics, learners, attendance, finance, "
                f"discipline, operations and the composite health score.",
            ]
    else:
        report_heading = "Analytics Board Pack"
        groups = []
        insights = ["The analytics module is switched off for this school — "
                    "enable it from Control Tower → School Governance."]

    kpi_band = [
        {"label": k["label"], "value": k["value"]} for k in kpis[:6]
    ] or [{"label": "Learners on roll", "value": "—"},
          {"label": "Mean score", "value": "—"},
          {"label": "Pass rate", "value": "—"},
          {"label": "Attendance", "value": "—"}]
    kpi_w = max(10, int(100 / max(len(kpi_band), 1)))

    html_content = render(request, "results/analytics_pdf.html", {
        "title": report_heading,
        "school_logo_url": (school.logo.url if getattr(school, "logo", None) else ""),
        "school_name": school.name,
        "report_heading": report_heading,
        "subtitle": scope_label if feature_on else "Module disabled",
        "today": timezone.localdate(),
        "watermark": (school.name[:14].upper() if school else ""),
        "kpi_band": kpi_band,
        "kpi_w": kpi_w,
        "insights": insights,
        "groups": groups,
        "feature_on": feature_on,
        "section_key": section_key,
        "grading_legend": ctx["legend"],
        "trend": trend,
    }).content.decode()

    from xhtml2pdf import pisa
    response = HttpResponse(content_type="application/pdf")
    status = pisa.CreatePDF(html_content, dest=response,
                            link_callback=_link_callback)
    if status.err:
        return HttpResponse("Could not generate the PDF.", status=500)
    filename = f"{section_key or 'analytics_board_pack'}.pdf"
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


def _export_pack(request):
    """Shared setup for file exports (filters + saved view + optional card)."""
    school, results, feature, f = _scope(request)
    if school is None:
        return None
    ctx = _build_ctx(request, school, results, feature, f)
    feature_on = bool(feature and feature.analytics)
    kpis, _raw = compute_kpis(ctx) if feature_on else ([], {})
    sections = _build_sections(ctx, [k for k, _ in _TABS]) if feature_on else []
    section_key = (request.GET.get("section") or "").strip()[:40]
    if section_key:
        sections = [s for s in sections if s["key"] == section_key]
        if not sections:
            raise Http404("Unknown analytics section")
    options = _filter_options(school, Result.objects.filter(student__school=school))
    return {
        "school": school, "ctx": ctx, "feature_on": feature_on,
        "kpis": kpis, "sections": sections, "section_key": section_key,
        "scope_label": _scope_label(f, options, school),
        "view_name": (ctx["view"].name if ctx["view"] is not None else
                      (MY_VIEW_NAME if ctx["view_token"] == "my"
                       else "School default")),
    }


def _sheet_title(title, used):
    """Excel-safe, unique worksheet title (31 chars, no []:*?/\\)."""
    clean = "".join(ch for ch in (title or "Sheet")
                    if ch not in "[]:*?/\\")[:31] or "Sheet"
    base, n = clean, 2
    while clean in used:
        suffix = f" ({n})"
        clean = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(clean)
    return clean


def _cell_text(cell):
    if isinstance(cell, dict):
        return cell.get("v", "")
    return "" if cell is None else cell


# --------------------------------------------------------------- chart images
_CHART_COLORS = ((21, 94, 239), (8, 127, 91), (201, 162, 39),
                 (37, 99, 235), (15, 118, 110))

#: Numbers that identify a row rather than measure it — charting a year or an
#: ID against real counts flattens every other bar to nothing.
_CHART_NON_SERIES = ("year", "id", "code", "no", "#", "rank", "position",
                     "term", "month", "week", "day", "date", "index")


def _chart_data(section, max_rows=10, max_series=2):
    """(labels, [(series name, [numbers])]) for a section table, or None.

    Only columns whose cells all parse as numbers (counts, money, hours) are
    charted; labels, grades and percentages stay in the table.
    """
    headers = [_cell_text(h) for h in (section.get("headers") or [])]
    rows = section.get("rows") or []
    if len(headers) < 2 or len(rows) < 2:
        return None
    series = []
    for column in range(1, len(headers)):
        name = (headers[column] or "").strip().lower()
        if any(word in name for word in _CHART_NON_SERIES):
            continue
        values = []
        for row in rows[:max_rows]:
            text = _cell_text(row[column]) if column < len(row) else ""
            number = _preview_number(text)
            if number is None:
                values = []
                break
            values.append(number)
        if values and any(v != 0 for v in values):
            series.append((headers[column] or f"Column {column + 1}", values))
        if len(series) >= max_series:
            break
    if not series:
        return None
    labels = []
    for row in rows[:max_rows]:
        text = str(_cell_text(row[0]) if row else "").strip() or "—"
        labels.append(text if len(text) <= 14 else text[:13] + "…")
    return labels, series


def _chart_font(size, bold=False):
    from PIL import ImageFont
    names = ("DejaVuSans-Bold.ttf",) if bold else ("DejaVuSans.ttf",)
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:      # Pillow < 10 has no size argument
        return ImageFont.load_default()


def _rgb(color, index=0):
    """``#rrggbb``/``#rgb`` as an (r, g, b) tuple, with the palette fallback."""
    text = str(color or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, TypeError):
        return _CHART_COLORS[index % len(_CHART_COLORS)]


def _tint(rgb, amount=0.78):
    """A pale version of a colour, used for area fills."""
    return tuple(int(value + (255 - value) * amount) for value in rgb)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _spec_series(section):
    """The card's own chart as (labels, datasets), or None.

    Datasets keep their own ``type`` so a mixed card (bars plus a trend line)
    exports exactly as drawn, and ``colorBySign`` keeps green/red moves.
    """
    spec = section.get("chart") or {}
    labels = [str(label) for label in (spec.get("labels") or [])]
    datasets = spec.get("datasets") or []
    if not labels or not datasets:
        return None
    series = []
    for index, dataset in enumerate(datasets):
        values = dataset.get("data") or []
        if values and isinstance(values[0], dict):
            return None            # scatter points are rendered separately
        series.append({
            "label": str(dataset.get("label") or ""),
            "values": [_num(value) for value in values],
            "color": _rgb(dataset.get("color"), index),
            "kind": str(dataset.get("type") or spec.get("type") or "bar").lower(),
            "color_by_sign": bool(dataset.get("colorBySign")),
        })
    return labels, series


#: Tables whose first column is a period read as a trend, not a comparison.
_TREND_HEADERS = ("date", "month", "week", "term", "year", "day", "period",
                  "exam", "time")


def _table_series(section):
    """Fallback for chart-less tables (finance reports): chart the numbers.

    The shape follows the report: a register ordered by date is a trend line,
    a breakdown of categories is a bar comparison, so an export no longer
    turns every report into a bar chart by default.
    """
    data = _chart_data(section)
    if data is None:
        return None
    labels, rows = data
    kind = str(section.get("type") or "").lower()
    if kind not in ("bar", "line", "area"):
        headers = section.get("headers") or []
        first = str(_cell_text(headers[0])).strip().lower() if headers else ""
        kind = "line" if any(word in first for word in _TREND_HEADERS) else "bar"
    series = [
        {
            "label": str(name or ""),
            "values": [_num(value) for value in values],
            "color": _CHART_COLORS[index % len(_CHART_COLORS)],
            "kind": kind,
            "color_by_sign": False,
        }
        for index, (name, values) in enumerate(rows)
    ]
    return labels, series


def _axis_chart(section, labels, series, width, height):
    """Bar / line / area charts, including mixed bar+line series."""
    import io

    from PIL import Image, ImageDraw

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title_font = _chart_font(15, bold=True)
    label_font = _chart_font(11)
    small_font = _chart_font(10)

    left, right, top, bottom = 58, 20, 46, 46
    x0, y0, x1, y1 = left, top, width - right, height - bottom

    values = [value for s in series for value in s["values"]] or [0.0]
    high, low = max(max(values), 0.0), min(min(values), 0.0)
    span = (high - low) or 1.0
    high += span * 0.12
    if low < 0:
        low -= span * 0.08
    axis_span = (high - low) or 1.0

    def ypos(value):
        return y1 - (y1 - y0) * (value - low) / axis_span

    draw.text((left, 14), str(section.get("title") or "")[:64],
              fill=(18, 48, 90), font=title_font)
    legend_x = x1
    for item in reversed(series):
        name = item["label"][:18]
        name_w = draw.textlength(name, font=small_font)
        legend_x -= name_w
        draw.text((legend_x, 16), name, fill=(71, 85, 105), font=small_font)
        legend_x -= 14
        draw.rectangle([legend_x, 19, legend_x + 9, 28], fill=item["color"])
        legend_x -= 14

    for step in range(5):
        value = low + (high - low) * step / 4
        y = ypos(value)
        draw.line([x0, y, x1, y], fill=(226, 232, 240), width=1)
        text = _fmt_num(value) if abs(high) >= 4 else f"{value:.1f}"
        text_w = draw.textlength(text, font=small_font)
        draw.text((x0 - 7 - text_w, y - 6), text, fill=(100, 116, 139),
                  font=small_font)

    bars = [s for s in series if s["kind"] not in ("line", "area")]
    group_w = (x1 - x0) / max(len(labels), 1)
    bar_w = max(4.0, group_w * 0.62 / max(len(bars), 1)) if bars else 0.0
    zero_y = ypos(0)

    for group, label in enumerate(labels):
        centre = x0 + group_w * (group + 0.5)
        start = centre - (bar_w * len(bars)) / 2
        for index, item in enumerate(bars):
            value = item["values"][group] if group < len(item["values"]) else 0.0
            bx = start + index * bar_w
            top_y, bottom_y = ypos(value), zero_y
            if bottom_y < top_y:
                top_y, bottom_y = bottom_y, top_y
            if item["color_by_sign"]:
                colour = (21, 128, 61) if value >= 0 else (185, 28, 28)
            else:
                colour = item["color"]
            draw.rectangle([bx, top_y, bx + bar_w * 0.86, bottom_y], fill=colour)
        if group % 2 == 0 or len(labels) <= 7:
            label_w = draw.textlength(label, font=label_font)
            draw.text((centre - label_w / 2, y1 + 9), label,
                      fill=(71, 85, 105), font=label_font)

    for item in series:
        if item["kind"] not in ("line", "area"):
            continue
        points = [(x0 + group_w * (i + 0.5), ypos(value))
                  for i, value in enumerate(item["values"])]
        if item["kind"] == "area" and len(points) > 1:
            baseline = min(max(zero_y, y0), y1)
            draw.polygon(points + [(points[-1][0], baseline),
                                   (points[0][0], baseline)],
                         fill=_tint(item["color"]))
        if len(points) > 1:
            draw.line(points, fill=item["color"], width=3, joint="curve")
        for px, py in points:
            draw.ellipse([px - 3, py - 3, px + 3, py + 3],
                         fill=(255, 255, 255), outline=item["color"], width=2)

    draw.line([x0, y1, x1, y1], fill=(148, 163, 184), width=1)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _pie_chart(section, width, height, doughnut=True):
    """Doughnut / pie chart of a card whose own chart is a ring."""
    import io

    from PIL import Image, ImageDraw

    spec = section.get("chart") or {}
    labels = [str(label or "—") for label in (spec.get("labels") or [])]
    dataset = (spec.get("datasets") or [{}])[0]
    values = [_num(value) for value in (dataset.get("data") or [])]
    colours = dataset.get("colors") or []
    if not labels or not values:
        return None

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title_font = _chart_font(15, bold=True)
    small_font = _chart_font(11)

    draw.text((58, 14), str(section.get("title") or "")[:64],
              fill=(18, 48, 90), font=title_font)

    total = sum(max(value, 0.0) for value in values) or 1.0
    size = min(height - 84, width * 0.44)
    cx, cy = 58 + size / 2, 50 + size / 2
    box = [cx - size / 2, cy - size / 2, cx + size / 2, cy + size / 2]
    angle = -90.0
    for index, value in enumerate(values):
        sweep = 360.0 * max(value, 0.0) / total
        colour = _rgb(colours[index] if index < len(colours) else None, index)
        draw.pieslice(box, angle, angle + sweep, fill=colour, outline=(255, 255, 255))
        angle += sweep
    if doughnut:
        hole = size * 0.44
        draw.ellipse([cx - hole, cy - hole, cx + hole, cy + hole], fill=(255, 255, 255))
        centre = _fmt_num(total)
        centre_w = draw.textlength(centre, font=small_font)
        draw.text((cx - centre_w / 2, cy - 7), centre,
                  fill=(71, 85, 105), font=small_font)

    legend_x, legend_y = 58 + size + 40, 58
    for index, label in enumerate(labels):
        colour = _rgb(colours[index] if index < len(colours) else None, index)
        draw.rectangle([legend_x, legend_y + 3, legend_x + 11, legend_y + 14],
                       fill=colour)
        share = _pct(max(values[index], 0.0), total)
        draw.text((legend_x + 17, legend_y),
                  f"{label[:26]}  {_fmt_num(values[index])}  ({share:.0f}%)",
                  fill=(51, 65, 85), font=small_font)
        legend_y += 22
        if legend_y > height - 26:
            break

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _scatter_chart(section, width, height):
    """Scatter of a correlation card, keeping its x/y units."""
    import io

    from PIL import Image, ImageDraw

    spec = section.get("chart") or {}
    datasets = []
    for index, dataset in enumerate(spec.get("datasets") or []):
        points = [(_num(point.get("x")), _num(point.get("y")))
                  for point in (dataset.get("data") or [])
                  if isinstance(point, dict)]
        if points:
            datasets.append({
                "label": str(dataset.get("label") or ""),
                "points": points,
                "color": _rgb(dataset.get("color"), index),
            })
    if not datasets:
        return None

    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    title_font = _chart_font(15, bold=True)
    label_font = _chart_font(11)
    small_font = _chart_font(10)

    left, right, top, bottom = 58, 24, 46, 44
    x0, y0, x1, y1 = left, top, width - right, height - bottom

    xs = [x for item in datasets for x, _ in item["points"]] or [0.0, 1.0]
    ys = [y for item in datasets for _, y in item["points"]] or [0.0, 1.0]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmax == xmin:
        xmax = xmin + 1
    if ymax == ymin:
        ymax = ymin + 1

    def px(value):
        return x0 + (x1 - x0) * (value - xmin) / (xmax - xmin)

    def py(value):
        return y1 - (y1 - y0) * (value - ymin) / (ymax - ymin)

    draw.text((left, 14), str(section.get("title") or "")[:64],
              fill=(18, 48, 90), font=title_font)
    for step in range(5):
        y = y1 - (y1 - y0) * step / 4
        draw.line([x0, y, x1, y], fill=(226, 232, 240), width=1)
        text = _fmt_num(ymin + (ymax - ymin) * step / 4)
        text_w = draw.textlength(text, font=small_font)
        draw.text((x0 - 7 - text_w, y - 6), text,
                  fill=(100, 116, 139), font=small_font)

    legend_x = x1
    for item in reversed(datasets):
        name = item["label"][:18]
        name_w = draw.textlength(name, font=small_font)
        legend_x -= name_w
        draw.text((legend_x, 16), name, fill=(71, 85, 105), font=small_font)
        legend_x -= 14
        draw.rectangle([legend_x, 19, legend_x + 9, 28], fill=item["color"])
        legend_x -= 14

    for item in datasets:
        for x, y in item["points"]:
            cx, cy = px(x), py(y)
            draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=item["color"])

    draw.line([x0, y1, x1, y1], fill=(148, 163, 184), width=1)
    draw.text((x0, y1 + 10), "0 → 100%", fill=(100, 116, 139), font=label_font)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _chart_png(section, width=880, height=320):
    """One card's chart as PNG bytes (None when it has nothing to draw).

    The image keeps the card's own chart type — bar, line, area, doughnut or
    scatter, including mixed bar+line series — so an export always shows the
    chart the dashboard shows instead of defaulting every card to bars. Only
    chart-less tables (finance report exports) fall back to their numeric
    columns, drawn in the type the report asks for.
    """
    spec = section.get("chart") or {}
    kind = str(spec.get("type") or section.get("type") or "bar").lower()

    if kind in ("doughnut", "pie"):
        png = _pie_chart(section, width, height, doughnut=(kind == "doughnut"))
        if png:
            return png
    elif kind == "scatter":
        png = _scatter_chart(section, width, height)
        if png:
            return png

    series = _spec_series(section) or _table_series(section)
    if not series:
        return None
    labels, datasets = series
    return _axis_chart(section, labels, datasets, width, height)


def _chart_data_uri(section):
    import base64
    png = _chart_png(section)
    if not png:
        return ""
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_export_xlsx(request):
    """Excel workbook: a summary sheet + one sheet per card (view-aware)."""
    pack = _export_pack(request)
    if pack is None:
        return HttpResponse("No school linked to your account.", status=403)

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    used = set()
    ws = wb.active
    ws.title = _sheet_title("Summary", used)
    ws["A1"] = pack["school"].name
    ws["A1"].font = Font(bold=True, size=15, color="12305A")
    ws["A2"] = f"Analytics · {pack['view_name']} · {pack['scope_label']}"
    ws["A2"].font = Font(size=10, color="64748B")
    ws["A3"] = timezone.localtime().strftime("Exported %d %b %Y, %H:%M")
    ws["A3"].font = Font(size=9, color="94A3B8")
    row = 5
    ws.cell(row=row, column=1, value="Cards in this export").font = Font(bold=True)
    row += 1
    for section in pack["sections"]:
        ws.cell(row=row, column=1, value=section["title"])
        ws.cell(row=row, column=2, value=dict(_TABS).get(section["tab"], ""))
        row += 1
    ws.column_dimensions["A"].width = 42
    ws.column_dimensions["B"].width = 22

    head_fill = PatternFill("solid", fgColor="087F5B")
    head_font = Font(bold=True, color="FFFFFF", size=10)
    for section in pack["sections"]:
        ws = wb.create_sheet(_sheet_title(section["title"], used))
        ws["A1"] = section["title"]
        ws["A1"].font = Font(bold=True, size=13, color="12305A")
        ws["A2"] = section.get("subtitle") or dict(_TABS).get(section["tab"], "")
        ws["A2"].font = Font(size=9, color="64748B")
        row = 4
        for insight in (section.get("insights") or [])[:3]:
            ws.cell(row=row, column=1, value="• " + insight).font = Font(size=9, color="475569")
            row += 1
        row += 1
        headers = section.get("headers") or []
        if headers:
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.fill, cell.font = head_fill, head_font
                cell.alignment = Alignment(horizontal="center", wrap_text=True)
            ws.freeze_panes = ws.cell(row=row + 1, column=1)
            row += 1
            for data_row in section.get("rows") or []:
                for col, value in enumerate(data_row, 1):
                    ws.cell(row=row, column=col, value=_cell_text(value))
                row += 1
        else:
            ws.cell(row=row, column=1, value=section.get("empty") or "No table data.")
        for col in range(1, min(max(len(headers), 3), 12) + 1):
            ws.column_dimensions[get_column_letter(col)].width = 18
        ws.sheet_view.showGridLines = False
        # Visual first: the same PNG that heads the PDF lands under the table,
        # so a spreadsheet reader sees the shape of the data too.
        png = _chart_png(section)
        if png:
            import io

            from openpyxl.drawing.image import Image as XLImage
            chart = XLImage(io.BytesIO(png))
            chart.width, chart.height = 760, 276
            ws.add_image(chart, f"A{row + 2}")

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    wb.save(response)
    suffix = f"_{pack['section_key']}" if pack.get("section_key") else ""
    response["Content-Disposition"] = (
        f'attachment; filename="analytics_workbook{suffix}.xlsx"')
    return response


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_export_csv(request):
    """ZIP of one CSV per card plus a summary file (view-aware)."""
    import csv
    import io
    import zipfile

    pack = _export_pack(request)
    if pack is None:
        return HttpResponse("No school linked to your account.", status=403)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        summary = io.StringIO()
        writer = csv.writer(summary)
        writer.writerow([pack["school"].name, "Analytics export"])
        writer.writerow(["View", pack["view_name"]])
        writer.writerow(["Filters", pack["scope_label"]])
        writer.writerow(["Cards", "All in this view" if not pack.get("section_key")
                         else pack["sections"][0]["title"] if pack["sections"] else "—"])
        writer.writerow(["Exported", timezone.localtime().strftime("%d %b %Y %H:%M")])
        writer.writerow([])
        writer.writerow(["Card", "Tab"])
        for section in pack["sections"]:
            writer.writerow([section["title"], dict(_TABS).get(section["tab"], "")])
        zf.writestr("summary.csv", summary.getvalue())

        for index, section in enumerate(pack["sections"], 1):
            out = io.StringIO()
            writer = csv.writer(out)
            writer.writerow([section["title"]])
            if section.get("subtitle"):
                writer.writerow([section["subtitle"]])
            for insight in (section.get("insights") or [])[:3]:
                writer.writerow([insight])
            writer.writerow([])
            if section.get("headers"):
                writer.writerow(section["headers"])
                for row in section.get("rows") or []:
                    writer.writerow([_cell_text(c) for c in row])
            else:
                writer.writerow([section.get("empty") or "No table data."])
            safe = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                           for ch in section["key"])[:40]
            zf.writestr(f"{index:02d}_{safe}.csv", out.getvalue())
            png = _chart_png(section)
            if png:
                zf.writestr(f"charts/{index:02d}_{safe}.png", png)

        zf.writestr("filters.txt", "\n".join([
            f"School: {pack['school'].name}",
            f"View: {pack['view_name']}",
            f"Filters: {pack['scope_label']}",
            f"Exported: {timezone.localtime().strftime('%d %b %Y %H:%M')}",
            "Charts: each card's own chart (bar, line, doughnut or scatter) "
            "is in charts/ whenever the card has data to draw.",
        ]) + "\n")

    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    suffix = f"_{pack['section_key']}" if pack.get("section_key") else ""
    response["Content-Disposition"] = (
        f'attachment; filename="analytics_csv{suffix}.zip"')
    return response


@require_perm("can_view_results")
@require_perm("can_view_analytics")
def analytics_export_png(request):
    """One card's chart as a PNG, in the type the dashboard draws it."""
    pack = _export_pack(request)
    if pack is None:
        return HttpResponse("No school linked to your account.", status=403)
    if not pack["feature_on"] or not pack["sections"]:
        return HttpResponse("No chart is available for this card.", status=404)
    section = pack["sections"][0]
    png = _chart_png(section)
    if not png:
        return HttpResponse(
            "This card has no numeric columns to chart.", status=404)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                   for ch in section["key"])[:40]
    response = HttpResponse(png, content_type="image/png")
    response["Content-Disposition"] = f'inline; filename="{safe}.png"'
    return response
