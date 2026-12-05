"""Group templates: capture once, preview the diff, push with confirmation.

Spec §9 asks for fee structures, grading scales, academic calendars and report
card templates to travel from the group to its schools *with* a preview diff,
school-level overrides, a push log and no silent overwrite of school data.

The adapters below write into the models a school already uses —
``FeeStructure``, ``GradingSystem``/``GradingRule``,
``curriculum.AcademicCalendar``/``AcademicWeek`` — so there is no second copy
of any business object. The only new storage is the push log and the
"this school customised it" marker (:class:`results.models.SchoolTemplateOverride`).

Everything is previewable: :func:`diff` never writes, :func:`apply` requires an
explicit confirmation from the caller and refuses a school that holds an
override unless ``overwrite=True`` is passed.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import (
    FeeStructure,
    GradingRule,
    GradingSystem,
    GroupTemplate,
    GroupTemplatePush,
    SchoolClass,
    SchoolTemplateOverride,
)

KIND_META = {
    "fee_structure": {
        "label": "Fee structure",
        "summary": "Tuition per class, year and term.",
        "rows": "one row per class / term",
        "target": "the school's FeeStructure rows",
    },
    "grading_scale": {
        "label": "Grading scale",
        "summary": "Grade bands, marks and pass/fail.",
        "rows": "one row per grade band",
        "target": "a new GradingSystem owned by the school",
    },
    "academic_calendar": {
        "label": "Academic calendar",
        "summary": "Term dates and teaching weeks.",
        "rows": "one row per week",
        "target": "the school's AcademicCalendar (curriculum)",
    },
    "report_card": {
        "label": "Report card template",
        "summary": "Header, footer, pass mark and comment bank.",
        "rows": "settings, not a table",
        "target": "the school's report card settings",
    },
}

FEE_FIELDS = (
    ("tuition_day_scholar", "Day scholar"),
    ("tuition_boarding", "Boarding"),
    ("tuition_weekly_boarding", "Weekly boarding"),
)


def _money(value):
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0.00")


def _iso(value):
    if not value:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


# ------------------------------------------------------------------ capture
def capture_from_school(kind, school):
    """Read a school's current configuration into a template payload."""
    if kind == "fee_structure":
        rows = []
        for fee in (
            FeeStructure.objects.filter(school=school, is_active=True)
            .select_related("student_class").order_by("academic_year", "term",
                                                     "student_class__name")
        ):
            rows.append({
                "class": fee.student_class.name if fee.student_class else "",
                "academic_year": fee.academic_year,
                "term": fee.term,
                "tuition_day_scholar": str(fee.tuition_day_scholar),
                "tuition_boarding": str(fee.tuition_boarding),
                "tuition_weekly_boarding": str(fee.tuition_weekly_boarding),
            })
        return {"rows": rows}

    if kind == "grading_scale":
        system = (
            GradingSystem.objects.filter(school=school, status="active")
            .order_by("-updated_at").first()
            or GradingSystem.objects.filter(school=school)
            .order_by("-updated_at").first()
        )
        if system is None:
            return {"name": "", "rules": []}
        return {
            "name": system.name,
            "grading_type": system.grading_type,
            "max_mark": system.max_mark,
            "passing_mark": system.passing_mark,
            "rules": [
                {
                    "min_mark": str(rule.min_mark),
                    "max_mark": str(rule.max_mark),
                    "grade_code": rule.grade_code,
                    "grade_name": rule.grade_name,
                    "points": str(rule.points),
                    "remark": rule.remark,
                    "is_pass": rule.is_pass,
                    "display_order": rule.display_order,
                    "color": rule.color,
                }
                for rule in system.rules.order_by("-min_mark")
            ],
        }

    if kind == "academic_calendar":
        from modules.curriculum.models import AcademicCalendar

        calendar = (
            AcademicCalendar.objects.filter(school=school)
            .order_by("-start_date").first()
        )
        if calendar is None:
            return {"title": "", "weeks": []}
        return {
            "title": calendar.title,
            "start_date": _iso(calendar.start_date),
            "end_date": _iso(calendar.end_date),
            "weeks": [
                {
                    "number": week.number,
                    "start_date": _iso(week.start_date),
                    "end_date": _iso(week.end_date),
                    "label": week.label,
                    "working_days": week.working_days,
                    "break_kind": week.break_kind,
                }
                for week in calendar.weeks.order_by("number")
            ],
        }

    if kind == "report_card":
        override = SchoolTemplateOverride.objects.filter(
            school=school, kind="report_card").first()
        if override is not None:
            return dict(override.payload or {})
        return {
            "header_title": school.name,
            "footer_note": "",
            "show_logo": True,
            "pass_mark": 50,
            "comment_bank": [],
        }

    raise ValidationError(f"Unknown template kind: {kind}")


# --------------------------------------------------------------------- diff
def _change(current, incoming):
    if current in (None, "") and incoming in (None, ""):
        return "same"
    if current in (None, "", "—"):
        return "new"
    if str(current).strip() == str(incoming).strip():
        return "same"
    return "changed"


def diff(kind, school, payload):
    """Rows describing what a push would change. Never writes anything."""
    payload = payload or {}
    rows = []

    if kind == "fee_structure":
        for line in payload.get("rows", []):
            name = (line.get("class") or "").strip()
            year = line.get("academic_year")
            term = line.get("term") or ""
            match = None
            if name:
                school_class = SchoolClass.objects.filter(
                    school=school, name__iexact=name).first()
                if school_class is not None:
                    match = FeeStructure.objects.filter(
                        school=school, student_class=school_class,
                        academic_year=year, term=term).first()
            for field, label in FEE_FIELDS:
                current = getattr(match, field, None) if match else None
                incoming = line.get(field)
                rows.append({
                    "section": f"{name or 'Class missing'} · {year} {term}",
                    "label": label,
                    "current": "—" if current is None else f"{_money(current):,}",
                    "incoming": f"{_money(incoming):,}",
                    "change": _change(
                        None if current is None else f"{_money(current)}",
                        f"{_money(incoming)}",
                    ),
                    "missing_target": match is None and school_class is None,
                })
        return rows

    if kind == "grading_scale":
        wanted = payload.get("rules", [])
        existing = GradingSystem.objects.filter(
            school=school, name=payload.get("name") or "").order_by("-version").first()
        current_rules = {
            (str(rule.min_mark), str(rule.max_mark), rule.grade_code)
            for rule in (existing.rules.all() if existing else [])
        }
        incoming_rules = {
            (str(item.get("min_mark")), str(item.get("max_mark")),
             item.get("grade_code", ""))
            for item in wanted
        }
        for item in wanted:
            key = (str(item.get("min_mark")), str(item.get("max_mark")),
                   item.get("grade_code", ""))
            rows.append({
                "section": payload.get("name") or "Grading scale",
                "label": item.get("grade_code", ""),
                "current": "present" if key in current_rules else "—",
                "incoming": f"{item.get('min_mark')}–{item.get('max_mark')}",
                "change": "same" if key in current_rules else "new",
                "missing_target": False,
            })
        for key in sorted(current_rules - incoming_rules):
            rows.append({
                "section": payload.get("name") or "Grading scale",
                "label": key[2],
                "current": f"{key[0]}–{key[1]}",
                "incoming": "—",
                "change": "removed",
                "missing_target": False,
            })
        return rows

    if kind == "academic_calendar":
        from modules.curriculum.models import AcademicCalendar

        calendar = AcademicCalendar.objects.filter(
            school=school, title=payload.get("title") or "").first()
        current_weeks = {
            week.number: week for week in (calendar.weeks.all() if calendar else [])
        }
        for line in payload.get("weeks", []):
            number = line.get("number")
            current = current_weeks.get(number)
            label = line.get("label") or f"Week {number}"
            current_text = (
                f"{_iso(current.start_date)}–{_iso(current.end_date)}"
                if current else "—"
            )
            incoming_text = f"{line.get('start_date')}–{line.get('end_date')}"
            rows.append({
                "section": payload.get("title") or "Calendar",
                "label": label,
                "current": current_text,
                "incoming": incoming_text,
                "change": _change(current_text, incoming_text),
                "missing_target": False,
            })
        return rows

    if kind == "report_card":
        current = capture_from_school("report_card", school)
        for key in ("header_title", "footer_note", "pass_mark", "show_logo"):
            rows.append({
                "section": "Report card",
                "label": key.replace("_", " ").title(),
                "current": str(current.get(key, "—")),
                "incoming": str(payload.get(key, "—")),
                "change": _change(current.get(key), payload.get(key)),
                "missing_target": False,
            })
        rows.append({
            "section": "Report card",
            "label": "Comment bank",
            "current": f"{len(current.get('comment_bank') or [])} comments",
            "incoming": f"{len(payload.get('comment_bank') or [])} comments",
            "change": _change(len(current.get("comment_bank") or []),
                              len(payload.get("comment_bank") or [])),
            "missing_target": False,
        })
        return rows

    raise ValidationError(f"Unknown template kind: {kind}")


def summarise(rows):
    counts = {"new": 0, "changed": 0, "same": 0, "removed": 0}
    for row in rows:
        counts[row["change"]] = counts.get(row["change"], 0) + 1
    counts["missing"] = sum(1 for row in rows if row.get("missing_target"))
    return counts


def needs_attention(rows):
    """True when applying would actually change school data."""
    return any(row["change"] in ("new", "changed", "removed") for row in rows)


# -------------------------------------------------------------------- apply
def apply_template(template, school, *, user=None, overwrite=False,
                   activate_grading=False):
    """Write one template into one school. Returns a result dict.

    Refuses to touch a school that holds an override unless ``overwrite`` was
    explicitly confirmed by the caller. Every write is atomic per school, so a
    failure leaves the school exactly as it was.
    """
    kind = template.kind
    payload = template.payload or {}
    override = SchoolTemplateOverride.objects.filter(
        school=school, kind=kind).first()
    if override is not None and not overwrite:
        return {
            "result": "skipped",
            "summary": "School has its own version; not overwritten.",
            "changed": 0,
        }

    rows = diff(kind, school, payload)
    counts = summarise(rows)

    try:
        with transaction.atomic():
            changed = _apply_kind(kind, school, payload, user=user,
                                  activate_grading=activate_grading)
            if kind != "report_card":
                SchoolTemplateOverride.objects.update_or_create(
                    school=school, kind=kind,
                    defaults={
                        "payload": payload,
                        "source_template": template,
                        "updated_by": user,
                        "note": "Group template pushed",
                    },
                )
            GroupTemplatePush.objects.create(
                template=template, school=school, mode="apply",
                result="applied", pushed_by=user,
                summary=f"{changed} row(s) written",
                details={"counts": counts, "changed": changed},
            )
    except Exception as exc:  # reported, logged, never swallowed silently
        GroupTemplatePush.objects.create(
            template=template, school=school, mode="apply", result="failed",
            pushed_by=user, summary=str(exc)[:255],
            details={"counts": counts, "error": str(exc)[:500]},
        )
        return {"result": "failed", "summary": str(exc)[:255], "changed": 0}

    return {
        "result": "applied",
        "summary": f"{changed} row(s) written",
        "changed": changed,
        "counts": counts,
    }


def _apply_kind(kind, school, payload, *, user=None, activate_grading=False):
    if kind == "fee_structure":
        return _apply_fee_structure(school, payload)
    if kind == "grading_scale":
        return _apply_grading_scale(school, payload, user, activate_grading)
    if kind == "academic_calendar":
        return _apply_calendar(school, payload, user)
    if kind == "report_card":
        return _apply_report_card(school, payload, user)
    raise ValidationError(f"Unknown template kind: {kind}")


def _apply_fee_structure(school, payload):
    written = 0
    for line in payload.get("rows", []):
        school_class = SchoolClass.objects.filter(
            school=school, name__iexact=(line.get("class") or "").strip()).first()
        if school_class is None:
            # Never invent a class: report it and move on.
            raise ValidationError(
                f"Class “{line.get('class')}” does not exist in {school.name}. "
                "Create the class first, then push again.")
        FeeStructure.objects.update_or_create(
            school=school,
            student_class=school_class,
            academic_year=line.get("academic_year"),
            term=line.get("term") or "Term 1",
            defaults={
                "tuition_day_scholar": _money(line.get("tuition_day_scholar")),
                "tuition_boarding": _money(line.get("tuition_boarding")),
                "tuition_weekly_boarding": _money(
                    line.get("tuition_weekly_boarding")),
                "is_active": True,
            },
        )
        written += 1
    return written


def _apply_grading_scale(school, payload, user, activate):
    from . import grading

    name = (payload.get("name") or "Group grading scale").strip()
    latest = GradingSystem.objects.filter(
        school=school, name=name).order_by("-version").first()
    version = (latest.version + 1) if latest else 1
    system = GradingSystem.objects.create(
        school=school,
        name=name,
        description=payload.get("description", ""),
        grading_type=payload.get("grading_type") or "percentage",
        max_mark=int(payload.get("max_mark") or 100),
        passing_mark=int(payload.get("passing_mark") or 50),
        status="draft",
        version=version,
        created_by=user,
    )
    GradingRule.objects.bulk_create([
        GradingRule(
            grading_system=system,
            min_mark=_money(item.get("min_mark")),
            max_mark=_money(item.get("max_mark")),
            grade_code=(item.get("grade_code") or "")[:20],
            grade_name=(item.get("grade_name") or "")[:120],
            points=_money(item.get("points")),
            remark=(item.get("remark") or "")[:200],
            is_pass=bool(item.get("is_pass", True)),
            display_order=int(item.get("display_order") or 0),
            color=(item.get("color") or "")[:9],
        )
        for item in payload.get("rules", [])
    ])
    if activate:
        # Reuses the existing engine's validation and archival rules.
        grading.activate_system(system, user)
    return 1 + len(payload.get("rules", []))


def _apply_calendar(school, payload, user):
    from modules.curriculum.models import AcademicCalendar, AcademicWeek

    title = (payload.get("title") or "Group academic calendar").strip()
    calendar, _created = AcademicCalendar.objects.get_or_create(
        school=school, title=title,
        defaults={
            "start_date": payload.get("start_date") or date.today(),
            "end_date": payload.get("end_date") or date.today(),
            "status": "published",
            "uploaded_by": user,
        },
    )
    calendar.start_date = payload.get("start_date") or calendar.start_date
    calendar.end_date = payload.get("end_date") or calendar.end_date
    calendar.status = "published"
    calendar.uploaded_by = user
    calendar.save(update_fields=["start_date", "end_date", "status",
                                 "uploaded_by"])
    AcademicWeek.objects.filter(calendar=calendar).delete()
    AcademicWeek.objects.bulk_create([
        AcademicWeek(
            calendar=calendar,
            number=int(line.get("number")),
            start_date=line.get("start_date"),
            end_date=line.get("end_date"),
            working_days=int(line.get("working_days") or 5),
            label=(line.get("label") or "")[:100],
            break_kind=(line.get("break_kind") or "")[:20],
            is_instructional=not bool(line.get("break_kind")),
        )
        for line in payload.get("weeks", [])
    ])
    return 1 + len(payload.get("weeks", []))


def _apply_report_card(school, payload, user):
    SchoolTemplateOverride.objects.update_or_create(
        school=school, kind="report_card",
        defaults={
            "payload": payload,
            "updated_by": user,
            "note": "Report card template applied",
        },
    )
    return 1


def report_card_settings(school):
    """Settings a report card renderer may read (with safe defaults)."""
    override = SchoolTemplateOverride.objects.filter(
        school=school, kind="report_card").first()
    payload = dict(override.payload or {}) if override else {}
    payload.setdefault("header_title", school.name)
    payload.setdefault("footer_note", "")
    payload.setdefault("show_logo", True)
    payload.setdefault("pass_mark", 50)
    payload.setdefault("comment_bank", [])
    return payload
