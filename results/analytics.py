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
import sys
import time
from datetime import timedelta

from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import connection
from django.db.models import Avg, Count, F, Q, Sum
from django.db.models.functions import ExtractWeekDay, TruncMonth
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from urllib.parse import urlencode

from .grading import LEGACY_CBC_RULES, get_active_system
from .models import (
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
}

_TABS = [
    ("academics", "📊 Academics"),
    ("learners", "🎓 Learners"),
    ("attendance", "📅 Attendance"),
    ("finance", "💰 Finance"),
    ("discipline", "🛡️ Discipline"),
    ("operations", "🏫 Operations"),
    ("health", "❤️ Health Score"),
]



def _build_sections(ctx, tabs):
    out = []
    for tab in tabs:
        for fn in _TAB_SECTIONS.get(tab, []):
            spec = fn(ctx)
            if spec is None:
                continue
            spec["tab"] = tab
            out.append(spec)
    return out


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
        bits.append(f["Term: {f['term']}"])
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


def _base_qs(f):
    q = {k: f[k] for k in ("term", "exam", "class", "stream", "compare", "student") if f.get(k)}
    return urlencode(q)


# ============================================================================
# Views
# ============================================================================
@require_perm("can_view_results")
@login_required
def analytics_dashboard(request):
    """Tabbed analytics dashboard — computes only the active tab."""
    t0 = time.monotonic()
    school, results, feature, f = _scope(request)
    feature_on = bool(feature and feature.analytics)
    ctx = _build_ctx(request, school, results, feature, f)

    # Always present (grading tests + export footer read them): 2 queries.
    rules, legend = ctx["rules"], ctx["legend"]
    trend = _trend_context(ctx)

    tab = f["tab"] if f["tab"] in _TAB_SECTIONS else "academics"
    tabs = [{"key": k, "label": lab,
             "url": reverse("analytics_dashboard") + "?" + urlencode(
                 {k2: v for k2, v in {**f, "tab": k}.items() if v})}
            for k, lab in _TABS]
    base_qs = _base_qs(f)

    kpis, sections, options, scope_label = [], [], {
        "classes": [], "exams": [], "terms": [], "streams": [], "students": []}, ""
    perf = {"ms": 0, "queries": 0}

    if feature_on and school is not None:
        fph = hashlib.md5(base_qs.encode()).hexdigest()[:16]
        ck_a = f"analytics:v3:a:{school.pk}:{fph}"
        # Ops sections are permission-gated: the fingerprint must include the
        # caller's ops permissions or one user's cached cards could render for
        # another user without them.
        pf = "".join("1" if ctx["perms"].get(k) else "0" for k in
                    ("library", "transport", "health", "teacher_attendance"))
        ck_b = f"analytics:v3:b:{school.pk}:{fph}:{tab}:{pf}"
        cached_a, cached_b = _cache_get(ck_a), _cache_get(ck_b)
        if cached_a:
            kpis, raw, options, scope_label = cached_a
        else:
            kpis, raw = compute_kpis(ctx)
            options = _filter_options(
                school, Result.objects.filter(student__school=school))
            scope_label = _scope_label(f, options, school)
            _cache_set(ck_a, (kpis, raw, options, scope_label))
        if cached_b:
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

    return render(request, "analytics/analytics_dashboard.html", {
        "title": f"Analytics · {(school.name if school else 'EduData Hub')}",
        "school": school,
        "feature": feature,
        "feature_on": feature_on,
        "kpis": kpis,
        "sections": sections,
        "tabs": tabs,
        "active_tab": tab,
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
@login_required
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
        all_sections = _build_sections(ctx, [k for k, _ in _TABS])
        if section_key:
            match = next((s for s in all_sections if s["key"] == section_key), None)
            if match is None:
                raise Http404("Unknown analytics section")
            tab_label = dict(_TABS).get(match["tab"], "Analytics")
            groups = [{"tab_label": f"{tab_label} · {match['title']}",
                       "sections": [match]}]
            report_heading = match["title"]
            insights = match["insights"][:]
        else:
            per_tab = {k: [] for k, _ in _TABS}
            for s in all_sections:
                per_tab[s["tab"]].append(s)
            groups = [
                {"tab_label": label, "sections": per_tab[key]}
                for key, label in _TABS if per_tab[key]
            ]
            # Board pack closes with the grading scale actually used.
            groups[0]["sections"].append(sec_grading_legend(ctx))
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
