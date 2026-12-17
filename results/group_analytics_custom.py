"""Custom analytics for the group head office Data Analytics desk.

The school admin analytics desk lets an admin choose which cards and columns
show on the board and save named views. This module gives the group head
office the same control over its group-wide analytics: the group default
lives on ``SchoolGroup`` and named views live in ``GroupAnalyticsView``.
"""
from __future__ import annotations

from .models import GroupAnalyticsView

MY_VIEW_NAME = "My view"

TABS = [
    ("overview", "Overview"),
    ("academics", "Academics"),
    ("attendance", "Attendance"),
    ("finance", "Finance"),
    ("campuses", "Campuses"),
]

TAB_LABELS = dict(TABS)


def _pct(value):
    return "—" if value is None else f"{value}%"


def _money(value):
    return f"KES {float(value or 0):,.0f}"


def _card(key, tab, title, subtitle="", headers=None, rows=None,
          kind="table", empty=""):
    return {
        "key": key, "tab": tab, "tab_label": TAB_LABELS.get(tab, ""),
        "title": title, "subtitle": subtitle, "headers": headers or [],
        "rows": rows or [], "kind": kind, "empty": empty,
    }


def build_cards(report, attendance, finance, charts, attention=None):
    """Every card the group analytics desk can show, in tab order."""
    campus_rows = report.get("campus_rows", [])
    academics = report.get("academics", {})
    top = charts.get("top", [])
    weak = charts.get("weak", [])
    attention = attention or []

    def rank_rows(items):
        return [[str(i + 1), row.get("name", ""), row.get("school", ""),
                 str(row.get("average", ""))]
                for i, row in enumerate(items)]

    cards = [
        # ---- Overview -----------------------------------------------------
        _card("ov_subjects_chart", "overview", "Subject performance",
              "Average marks across the group.", kind="chart"),
        _card("ov_trend_chart", "overview", "Performance trend",
              "Average marks across the latest exams.", kind="chart"),
        _card("ov_levels_chart", "overview", "Performance level distribution",
              "Every published result in scope.", kind="chart"),
        _card("ov_fees_chart", "overview", "Fees collection",
              "Paid against billed.", kind="chart"),
        _card("ov_attendance_chart", "overview", "Attendance analytics",
              "Present and absent marks, last 30 days.", kind="chart"),
        _card("ov_campus_chart", "overview", "Campus scorecard",
              "Average score, attendance and collection side by side.",
              kind="chart"),
        _card("ov_campus_compare", "overview", "Campus comparison",
              "Average score, attendance and collection, side by side.",
              ["Campus", "Avg score", "Attendance", "Collected", "Standing"],
              [[row["school"].name, str(row.get("score", "—")),
                str(row.get("attendance", "—")),
                _pct(row.get("collection_pct")), row.get("status", "")]
               for row in campus_rows],
              empty="No campuses in this scope yet."),
        _card("ov_attention", "overview", "Needs attention",
              "The campuses that need a follow-up first.",
              ["Campus", "Issue", "Action"],
              [[item.get("campus", ""), item.get("text", ""),
                item.get("action", "")] for item in attention],
              empty="Every campus is on track."),
        _card("ov_top", "overview", "Top learners",
              "Best average marks in scope.",
              ["Rank", "Learner", "Campus", "Average"], rank_rows(top),
              empty="No published results yet."),
        _card("ov_weak", "overview", "Learners to support",
              "Lowest average marks in scope.",
              ["Rank", "Learner", "Campus", "Average"], rank_rows(weak),
              empty="No published results yet."),

        # ---- Academics ----------------------------------------------------
        _card("ac_campus_chart", "academics", "Average score by campus",
              "Mean marks for every campus in scope.", kind="chart"),
        _card("ac_subjects_chart", "academics", "Subject performance",
              "Average marks by subject, best ten.", kind="chart"),
        _card("ac_exams_chart", "academics", "Exam performance trend",
              "Average marks across the latest exams.", kind="chart"),
        _card("ac_levels_chart", "academics", "Performance level mix",
              "Share of results in each grade band.", kind="chart"),
        _card("ac_subjects", "academics", "Subject standings",
              "Best performing subjects in scope.",
              ["Subject", "Entries", "Average"],
              [[row.get("subject") or "Unassigned", str(row.get("entries", 0)),
                str(row.get("average", "—"))]
               for row in academics.get("subject_rows", [])],
              empty="No subject results yet."),
        _card("ac_exams", "academics", "Exams captured",
              "Average per exam across the group.",
              ["Exam", "Term", "Year", "Entries", "Average"],
              [[row.get("exam") or "Exam", row.get("term") or "—",
                str(row.get("year") or "—"), str(row.get("entries", 0)),
                str(row.get("average", "—"))]
               for row in academics.get("exam_rows", [])],
              empty="No exams captured yet."),
        _card("ac_campus", "academics", "Scores by campus",
              "Average marks and entries for every campus in scope.",
              ["Campus", "Average score", "Results graded"],
              [[row["school"].name, str(row.get("average") or "—"),
                str(row.get("entries", 0))]
               for row in academics.get("campus_rows", [])],
              empty="No campuses in this scope yet."),
        _card("ac_top", "academics", "Top learners",
              "Best average marks in scope.",
              ["Rank", "Learner", "Campus", "Average"], rank_rows(top),
              empty="No published results yet."),
        _card("ac_weak", "academics", "Learners to support",
              "Lowest average marks in scope.",
              ["Rank", "Learner", "Campus", "Average"], rank_rows(weak),
              empty="No published results yet."),

        # ---- Attendance ---------------------------------------------------
        _card("at_campus_chart", "attendance", "Attendance rate by campus",
              "Present or late marks, last 30 days.", kind="chart"),
        _card("at_status_chart", "attendance", "Attendance status split",
              "Every mark in the last 30 days.", kind="chart"),
        _card("at_trend_chart", "attendance", "Attendance trend",
              "Present and absent marks, day by day.", kind="chart"),
        _card("at_classes_chart", "attendance", "Lowest class attendance rates",
              "Classes with the most missed sessions, lowest first.",
              kind="chart"),
        _card("at_campus", "attendance", "Attendance by campus",
              "Present and absent marks for every campus in scope.",
              ["Campus", "Present", "Late", "Absent", "Rate"],
              [[row["school"].name, str(row.get("present", 0)),
                str(row.get("late", 0)), str(row.get("absent", 0)),
                _pct(row.get("pct"))]
               for row in attendance.get("campus_rows", [])],
              empty="No campuses in this scope yet."),
        _card("at_classes", "attendance", "Attendance by class",
              "Lowest rates first.",
              ["Campus", "Class", "Marks", "Rate"],
              [[row.get("campus", ""), row.get("label", ""),
                str(row.get("total", 0)), _pct(row.get("pct"))]
               for row in attendance.get("class_rows", [])],
              empty="No attendance marked in the last 30 days."),
        _card("at_chronic", "attendance", "Learners below 75%",
              "At least five marked days and under 75% attendance.",
              ["Learner", "Campus", "Present", "Marked", "Rate"],
              [[row.get("name", ""), row.get("campus", ""),
                str(row.get("present", 0)), str(row.get("total", 0)),
                _pct(row.get("pct"))]
               for row in attendance.get("chronic", [])],
              empty="No learner is below 75% attendance."),

        # ---- Finance ------------------------------------------------------
        _card("fi_fees_chart", "finance", "Fees collection",
              "Paid against billed.", kind="chart"),
        _card("fi_monthly_chart", "finance", "Monthly collections",
              "Cash received, last eight months.", kind="chart"),
        _card("fi_campus_chart", "finance", "Finance by campus",
              "Billed, collected and outstanding for every campus.",
              kind="chart"),
        _card("fi_campus", "finance", "Collections by campus",
              "Billed, collected and outstanding for every campus.",
              ["Campus", "Billed", "Collected", "Outstanding", "Rate"],
              [[row["school"].name, _money(row.get("billed")),
                _money(row.get("paid")), _money(row.get("balance")),
                _pct(row.get("pct"))]
               for row in finance.get("campus_rows", [])],
              empty="No campuses in this scope yet."),

        # ---- Campuses -----------------------------------------------------
        _card("ca_scorecard_chart", "campuses", "Campus scorecard",
              "Average score, attendance rate and collection rate.",
              kind="chart"),
        _card("ca_radar_chart", "campuses", "Performance radar",
              "Top 6 campuses on one 0–100 scale.", kind="chart"),
        _card("ca_students_chart", "campuses", "Students and teachers by campus",
              "Headcount side by side.", kind="chart"),
        _card("ca_compare", "campuses", "Campus comparison",
              "Average score, attendance and collection, side by side.",
              ["Campus", "Avg score", "Attendance", "Collected",
               "Outstanding", "Standing"],
              [[row["school"].name, str(row.get("score", "—")),
                str(row.get("attendance", "—")),
                _pct(row.get("collection_pct")),
                f"KES {row.get('outstanding_short', '0')}",
                row.get("status", "")]
               for row in campus_rows],
              empty="No campuses in this scope yet."),
    ]
    for card in cards:
        if card["kind"] != "chart":
            continue
        headers, rows = chart_table(card["key"], charts)
        card["headers"] = headers
        card["rows"] = rows
        card["chart"] = chart_spec(card["key"], charts)
        if not card.get("empty"):
            card["empty"] = "No chart data in this scope yet."
    return cards


def chart_table(key, charts):
    """(headers, rows) for one group chart card, from its chart data."""
    def series(labels, columns, first="Label"):
        labels = labels or []
        headers = [first] + [c[0] for c in columns]
        rows = []
        for index, label in enumerate(labels):
            row = [str(label)]
            for _name, values in columns:
                value = values[index] if values and index < len(values) else ""
                row.append("" if value is None else str(value))
            rows.append(row)
        return headers, rows

    def pair(series_data, first="Label", second="Value"):
        series_data = series_data or {}
        return series(series_data.get("labels"),
                      [(second, series_data.get("values") or [])], first)

    if key == "ov_subjects_chart":
        return pair(charts.get("subjects"), "Subject", "Average marks")
    if key == "ac_subjects_chart":
        return pair(charts.get("academics_subjects"), "Subject", "Average marks")
    if key == "ov_trend_chart":
        return pair(charts.get("trend"), "Exam", "Average marks")
    if key == "ac_exams_chart":
        return pair(charts.get("academics_exams"), "Exam", "Average marks")
    if key == "ac_campus_chart":
        data = charts.get("academics_campus") or {}
        return series(data.get("labels"), [
            ("Average score", data.get("values") or []),
            ("Entries", data.get("entries") or [])], "Campus")
    if key in ("ov_levels_chart", "ac_levels_chart"):
        rows = (charts.get("levels") or {}).get("rows") or []
        if rows:
            return ["Level", "Results"], [
                [str(r.get("level", "")), str(r.get("count", 0))] for r in rows]
        return pair(charts.get("level_series"), "Level", "Results")
    if key in ("ov_fees_chart", "fi_fees_chart"):
        return pair(charts.get("fees"), "Bucket", "Amount")
    if key in ("ov_attendance_chart", "at_trend_chart"):
        data = charts.get("attendance") or {}
        return series(data.get("labels"), [
            ("Present", data.get("present") or []),
            ("Absent", data.get("absent") or [])], "Date")
    if key in ("ov_campus_chart", "ca_scorecard_chart", "ca_radar_chart"):
        data = charts.get("campus_compare") or {}
        return series(data.get("labels"), [
            ("Avg score", data.get("scores") or []),
            ("Attendance %", data.get("attendance") or []),
            ("Collection %", data.get("collection") or [])], "Campus")
    if key == "ca_students_chart":
        data = charts.get("campus_compare") or {}
        return series(data.get("labels"), [
            ("Students", data.get("students") or []),
            ("Teachers", data.get("teachers") or [])], "Campus")
    if key == "fi_monthly_chart":
        return pair(charts.get("finance_monthly"), "Month", "Collected")
    if key == "fi_campus_chart":
        data = charts.get("finance_campus") or {}
        return series(data.get("labels"), [
            ("Billed", data.get("billed") or []),
            ("Collected", data.get("collected") or []),
            ("Outstanding", data.get("outstanding") or [])], "Campus")
    if key == "at_campus_chart":
        data = charts.get("attendance_by_campus") or {}
        return series(data.get("labels"), [
            ("Present", data.get("present") or []),
            ("Absent", data.get("absent") or []),
            ("Rate %", data.get("rates") or [])], "Campus")
    if key == "at_status_chart":
        return pair(charts.get("attendance_status"), "Status", "Marks")
    if key == "at_classes_chart":
        data = charts.get("attendance_classes") or {}
        return series(data.get("labels"), [("Rate %", data.get("rates") or [])], "Class")
    return [], []


def _chart(kind, labels, series, **options):
    return {
        "type": kind,
        "labels": list(labels or []),
        "datasets": [
            {"label": label, "data": list(values or [])}
            for label, values in series
        ],
        "options": options,
    }


def chart_spec(key, charts):
    """Chart.js-ready spec for one group analytics chart card."""
    if key == "ov_subjects_chart":
        data = charts.get("subjects") or {}
        return _chart("bar", data.get("labels"), [
            ("Average marks", data.get("values"))])
    if key == "ov_trend_chart":
        data = charts.get("trend") or {}
        return _chart("line", data.get("labels"), [
            ("Average marks", data.get("values"))])
    if key == "ov_levels_chart":
        rows = (charts.get("levels") or {}).get("rows") or []
        return _chart("doughnut", [r.get("level") for r in rows], [
            ("Results", [r.get("count", 0) for r in rows])])
    if key in ("ov_fees_chart", "fi_fees_chart"):
        data = charts.get("fees") or {}
        return _chart("doughnut", data.get("labels"), [
            ("Amount", data.get("values"))])
    if key in ("ov_attendance_chart", "at_trend_chart"):
        data = charts.get("attendance") or {}
        return _chart("line", data.get("labels"), [
            ("Present", data.get("present")),
            ("Absent", data.get("absent"))])
    if key in ("ov_campus_chart", "ca_scorecard_chart"):
        data = charts.get("campus_compare") or {}
        return _chart("bar", data.get("labels"), [
            ("Average score", data.get("scores")),
            ("Attendance %", data.get("attendance")),
            ("Collection %", data.get("collection"))],
            horizontal=True, max=100)
    if key == "ca_radar_chart":
        data = charts.get("campus_compare") or {}
        labels = list(data.get("labels") or [])[:6]
        return _chart("radar", labels, [
            ("Average score", list(data.get("scores") or [])[:6]),
            ("Attendance %", list(data.get("attendance") or [])[:6]),
            ("Collection %", list(data.get("collection") or [])[:6])],
            max=100)
    if key == "ca_students_chart":
        data = charts.get("campus_compare") or {}
        return _chart("bar", data.get("labels"), [
            ("Students", data.get("students")),
            ("Teachers", data.get("teachers"))], horizontal=True)
    if key == "ac_campus_chart":
        data = charts.get("academics_campus") or {}
        return _chart("bar", data.get("labels"), [
            ("Average score", data.get("values"))], horizontal=True)
    if key == "ac_subjects_chart":
        data = charts.get("academics_subjects") or {}
        return _chart("bar", data.get("labels"), [
            ("Average marks", data.get("values"))])
    if key == "ac_exams_chart":
        data = charts.get("academics_exams") or {}
        return _chart("line", data.get("labels"), [
            ("Average marks", data.get("values"))])
    if key == "ac_levels_chart":
        data = charts.get("level_series") or {}
        return _chart("doughnut", data.get("labels"), [
            ("Results", data.get("values"))])
    if key == "at_campus_chart":
        data = charts.get("attendance_by_campus") or {}
        return _chart("bar", data.get("labels"), [
            ("Attendance %", data.get("rates"))],
            horizontal=True, unit="%", max=100)
    if key == "at_status_chart":
        data = charts.get("attendance_status") or {}
        return _chart("doughnut", data.get("labels"), [
            ("Marks", data.get("values"))])
    if key == "at_classes_chart":
        data = charts.get("attendance_classes") or {}
        return _chart("bar", data.get("labels"), [
            ("Attendance %", data.get("rates"))],
            horizontal=True, unit="%", max=100)
    if key == "fi_monthly_chart":
        data = charts.get("finance_monthly") or {}
        return _chart("bar", data.get("labels"), [
            ("Collected", data.get("values"))], money=True)
    if key == "fi_campus_chart":
        data = charts.get("finance_campus") or {}
        return _chart("bar", data.get("labels"), [
            ("Billed", data.get("billed")),
            ("Collected", data.get("collected")),
            ("Outstanding", data.get("outstanding"))],
            horizontal=True, money=True)
    return None


def _has_chart_data(spec):
    if not spec or not spec.get("labels"):
        return False
    has_number = False
    for dataset in spec.get("datasets") or []:
        for value in dataset.get("data") or []:
            if value is None or value == "":
                continue
            if isinstance(value, (int, float)):
                if value != 0:
                    return True
                has_number = True
            else:
                return True
    return has_number and any(
        any(isinstance(v, (int, float)) and v != 0
            for v in (d.get("data") or []))
        for d in spec.get("datasets") or [])


def clean_config(raw):
    """Coerce a saved JSON config into hidden cards and hidden columns."""
    raw = raw if isinstance(raw, dict) else {}
    hidden = {str(k) for k in (raw.get("hidden_sections") or []) if str(k)}
    columns = {}
    raw_cols = raw.get("hidden_columns")
    if isinstance(raw_cols, dict):
        for key, cols in raw_cols.items():
            if not isinstance(cols, (list, tuple)):
                continue
            nums = {int(c) for c in cols
                    if isinstance(c, int) or str(c).isdigit()}
            if nums:
                columns[str(key)] = nums
    return {"hidden_sections": hidden, "hidden_columns": columns}


def config_json(config):
    return {
        "hidden_sections": sorted(config.get("hidden_sections") or []),
        "hidden_columns": {str(k): sorted(v) for k, v in
                           (config.get("hidden_columns") or {}).items()},
    }


def group_config(group):
    return clean_config({
        "hidden_sections": getattr(group, "analytics_hidden_sections", None),
        "hidden_columns": getattr(group, "analytics_hidden_columns", None),
    })


def my_view(group, user):
    if not group or not getattr(user, "is_authenticated", False):
        return None
    return GroupAnalyticsView.objects.filter(
        group=group, owner=user, name=MY_VIEW_NAME).first()


def accessible_views(request, group):
    from django.db.models import Q

    if not group:
        return GroupAnalyticsView.objects.none()
    return (GroupAnalyticsView.objects.filter(group=group)
            .filter(Q(owner=request.user) | Q(is_shared=True))
            .select_related("owner"))


def resolve_view(request, group, token=None):
    """(view_or_None, token) for the current request."""
    token = (token if token is not None else
             (request.GET.get("view") or request.POST.get("view") or "")).strip()
    if not group:
        return None, "group"
    if token == "":
        mine = my_view(group, request.user)
        return (mine, "my") if mine is not None else (None, "group")
    if token == "group":
        return None, "group"
    if token == "my":
        return my_view(group, request.user), "my"
    if token.isdigit():
        view = accessible_views(request, group).filter(pk=int(token)).first()
        if view is not None:
            return view, str(view.pk)
    return None, "group"


def _updated_label(view):
    from django.utils import timezone

    if view is None:
        return "Not customised yet"
    local = timezone.localtime(view.updated_at)
    if local.date() == timezone.localdate():
        return f"Updated today at {local:%H:%M}"
    return f"Updated {local.day} {local:%b %Y}"


def _owner_label(view):
    if view is None or not view.owner:
        return ""
    return view.owner.get_full_name() or view.owner.username


def view_options(request, group):
    mine = my_view(group, request.user)
    options = [
        {"id": "my", "label": MY_VIEW_NAME, "kind": "my", "shared": False,
         "exists": bool(mine), "scope_label": "Private", "owner": "",
         "updated_label": _updated_label(mine)},
        {"id": "group", "label": "Group default", "kind": "group",
         "shared": True, "exists": True, "scope_label": "Group-wide",
         "owner": "Everyone", "updated_label": "The shared starting point"},
    ]
    for view in accessible_views(request, group).order_by("-updated_at"):
        if view.name == MY_VIEW_NAME:
            continue
        options.append({
            "id": str(view.pk), "label": view.name,
            "kind": ("shared" if view.owner_id != getattr(request.user, "id", None)
                     else "custom"),
            "shared": view.is_shared, "exists": True,
            "owner": _owner_label(view),
            "scope_label": "Shared" if view.is_shared else "Private",
            "updated_label": _updated_label(view),
        })
    return options


def apply_config(cards, config):
    """Hidden card keys and visible column indices for the live board."""
    hidden = set(config.get("hidden_sections") or [])
    hidden_cols = config.get("hidden_columns") or {}
    card_cols = {}
    for card in cards:
        count = len(card["headers"])
        if not count:
            continue
        drop = {i for i in hidden_cols.get(card["key"], set())
                if 0 <= i < count}
        if len(drop) >= count:
            drop = set()
        card_cols[card["key"]] = [i for i in range(count) if i not in drop]
    return hidden, card_cols


def catalog(cards, config):
    hidden = set(config.get("hidden_sections") or [])
    hidden_cols = config.get("hidden_columns") or {}
    groups = []
    for tab_key, tab_label in TABS:
        tab_cards = []
        for card in cards:
            if card["tab"] != tab_key:
                continue
            count = len(card["headers"])
            drop = {i for i in hidden_cols.get(card["key"], set())
                    if 0 <= i < count}
            if count and len(drop) >= count:
                drop = set()
            tab_cards.append({
                "key": card["key"], "title": card["title"],
                "subtitle": card.get("subtitle", ""),
                "headers": card["headers"], "kind": card["kind"],
                "hidden": card["key"] in hidden,
                "hidden_cols": sorted(drop),
            })
        if tab_cards:
            groups.append({
                "key": tab_key, "label": tab_label, "cards": tab_cards,
                "total": len(tab_cards),
                "shown": sum(1 for c in tab_cards if not c["hidden"]),
            })
    return groups


def _number(text):
    value = str(text).strip()
    if not value or value in ("—", "-", "–"):
        return None
    if "%" in value:
        return None
    cleaned = value.replace("KES", "").replace(",", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return None


def _fmt(value):
    return f"{value:,.0f}" if abs(value - round(value)) < 0.05 else f"{value:,.1f}"


def preview_payload(cards, config, focus=""):
    import json

    hidden = set(config.get("hidden_sections") or [])
    hidden_cols = config.get("hidden_columns") or {}
    focus = (focus or "").strip()[:60]
    card = next((c for c in cards if c["key"] == focus), None)
    if card is None:
        card = next((c for c in cards if c["key"] not in hidden), None)
    if card is None and cards:
        card = cards[0]
    if card is None:
        return {"empty": True, "key": "", "title": "Nothing to preview yet",
                "subtitle": "", "tab_label": "", "headers": [], "rows": [],
                "ncols": 0, "totals": [], "included": False,
                "total_rows": 0, "truncated": False, "kind": "table",
                "chart": False, "chart_json": "{}", "empty_text": ""}
    headers = list(card.get("headers") or [])
    rows = list(card.get("rows") or [])
    chart = card.get("chart") if card.get("kind") == "chart" else None
    has_chart = _has_chart_data(chart)
    if card.get("kind") == "chart" and not has_chart:
        headers, rows = [], []
    count = len(headers)
    drop = {i for i in hidden_cols.get(card["key"], set())
            if 0 <= i < count}
    if count and len(drop) >= count:
        drop = set()
    kept = [i for i in range(count) if i not in drop]
    preview_rows = [
        [{"i": index,
          "v": row[index] if index < len(row) else ""}
         for index in kept]
        for row in rows[:60]
    ]
    totals = []
    if headers and rows:
        for pos, index in enumerate(kept):
            if pos == 0:
                totals.append({"i": index,
                               "v": f"Total ({len(rows)} row"
                                    f"{'s' if len(rows) != 1 else ''})"})
                continue
            label = headers[index].lower()
            if any(word in label for word in
                   ("%", "rate", "average", "avg", "standing", "score")):
                totals.append({"i": index, "v": "—"})
                continue
            values = [_number(row[index]) for row in rows
                      if index < len(row)]
            values = [v for v in values if v is not None]
            if not values:
                totals.append({"i": index, "v": "—"})
                continue
            prefix = "KES " if "KES" in str(rows[0][index]) else ""
            totals.append({"i": index, "v": prefix + _fmt(sum(values))})
    return {
        "empty": False, "key": card["key"], "title": card["title"],
        "subtitle": card.get("subtitle", ""),
        "tab_label": card.get("tab_label", ""),
        "headers": [{"i": i, "v": headers[i]} for i in kept],
        "rows": preview_rows, "ncols": max(len(kept), 1),
        "totals": totals, "included": card["key"] not in hidden,
        "total_rows": len(rows), "truncated": len(rows) > 60,
        "kind": card["kind"],
        "chart": has_chart,
        "chart_json": json.dumps(chart) if has_chart else "{}",
        "empty_text": card.get("empty", ""),
    }


def config_from_post(request, cards):
    shown = set(request.POST.getlist("show_section"))
    hidden = sorted(card["key"] for card in cards
                    if card["key"] not in shown)
    hidden_columns = {}
    for card in cards:
        count = len(card["headers"])
        if count <= 1:
            continue
        visible = {int(v) for v in request.POST.getlist(f"col_{card['key']}")
                   if str(v).isdigit()}
        drop = [i for i in range(count) if i not in visible]
        if len(drop) == count:
            drop = drop[1:]
        if drop:
            hidden_columns[card["key"]] = drop
    return {"hidden_sections": hidden, "hidden_columns": hidden_columns}
