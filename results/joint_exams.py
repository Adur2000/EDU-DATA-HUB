"""Group mock and joint exams.

A group head office creates one joint exam for selected campuses. Each campus
gets a normal school ``Exam`` linked back to the group exam, so teachers and
school admins use the usual marks entry, approval, publication and report
cards without a second workflow. This module adds the group side: creation,
monitoring, approval on behalf of a school, common-scale joint ranking and
exports.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.utils import timezone

from .grading import calculate_grade
from .group_access import campus_queryset
from .models import (
    Exam, GroupExam, GroupExamCampus, GroupExamSubject, MarkEntry,
    MarkEntryBatch, Result, ResultApproval, ResultPublication, SchoolClass,
    Subject, Term,
)


#: One common grading scale for every school in the joint ranking.
#: (code, minimum percent, grade name, points, is_pass, colour)
JOINT_GRADE_BANDS = [
    ("A", 80, "Excellent", 12, True, "#15803d"),
    ("A-", 75, "Very Good", 11, True, "#16a34a"),
    ("B+", 70, "Good", 10, True, "#22c55e"),
    ("B", 65, "Good", 9, True, "#4d7c0f"),
    ("B-", 60, "Credit", 8, True, "#65a30d"),
    ("C+", 55, "Credit", 7, True, "#ca8a04"),
    ("C", 50, "Pass", 6, True, "#d97706"),
    ("C-", 45, "Near pass", 5, False, "#f59e0b"),
    ("D+", 40, "Weak", 4, False, "#ea580c"),
    ("D", 35, "Weak", 3, False, "#dc2626"),
    ("D-", 30, "Very weak", 2, False, "#b91c1c"),
    ("E", 0, "Below expectations", 1, False, "#991b1b"),
]
JOINT_PASS_MARK = 50


def normalise_subject(name):
    return " ".join((name or "").lower().replace("-", " ").split())


def available_grading_systems(group):
    """Active grading systems the group head may pick for a joint exam.

    Includes platform templates (school=NULL) and the active systems of the
    group's campuses. Picking one only sets it on the GroupExam; it never
    activates, copies or edits a campus grading system.
    """
    from .models import GradingSystem

    school_ids = [school.pk for school in campuses_in_group(group)]
    return list(
        GradingSystem.objects.filter(status="active")
        .filter(Q(school__isnull=True) | Q(school_id__in=school_ids))
        .select_related("school")
        .order_by("school__name", "name")
    )


def grade_scale(group_exam=None):
    """Grade bands for one joint exam (or the default A-E joint scale)."""
    system = getattr(group_exam, "grading_system", None) if group_exam is not None else None
    if system is None:
        return [
            {"code": c, "min": m, "name": n, "points": p, "pass": ok, "color": col}
            for c, m, n, p, ok, col in JOINT_GRADE_BANDS
        ]
    factor = 100.0 / float(system.max_mark or 100)
    bands = []
    for rule in system.rules.all():
        points = rule.points
        points = int(points) if points == int(points) else float(points)
        bands.append({
            "code": rule.grade_code,
            "min": round(float(rule.min_mark) * factor, 2),
            "name": rule.grade_name or rule.grade_code,
            "points": points,
            "pass": bool(rule.is_pass),
            "color": rule.color or "#6b7280",
            "remark": rule.remark or "",
        })
    bands.sort(key=lambda band: band["min"], reverse=True)
    return bands


def joint_grade(percent, group_exam=None):
    """Grade one percentage on the joint exam's selected scale."""
    value = float(percent or 0)
    bands = grade_scale(group_exam)
    for band in bands:
        if value >= band["min"]:
            return dict(band)
    return dict(bands[-1]) if bands else {
        "code": "", "name": "", "points": 0, "pass": False,
        "color": "#6b7280", "min": 0,
    }


def _pass_mark(group_exam=None):
    """Pass threshold as a percentage for the exam's selected scale."""
    system = getattr(group_exam, "grading_system", None) if group_exam is not None else None
    if system is not None and system.max_mark:
        return float(system.passing_mark or 0) * 100 / float(system.max_mark)
    return float(JOINT_PASS_MARK)


def campuses_in_group(group):
    return list(campus_queryset(group).order_by("name"))


def available_subjects(group):
    names = (Subject.objects.filter(school__group=group)
             .values_list("name", flat=True).distinct().order_by("name"))
    seen, clean = set(), []
    for name in names:
        key = normalise_subject(name)
        if name and key not in seen:
            seen.add(key)
            clean.append(name)
    return clean


def _resolve_term(school, year, term_name):
    """The school's own term matching the group exam term and year."""
    term_name = (term_name or "").strip()
    qs = Term.objects.filter(school=school)
    if term_name:
        match = qs.filter(
            name__iexact=term_name, academic_year__name=str(year)
        ).first()
        if match:
            return match
        match = qs.filter(name__iexact=term_name).first()
        if match:
            return match
    match = qs.filter(academic_year__name=str(year)).order_by("name").first()
    if match:
        return match
    return qs.order_by("-id").first()


def create_joint_exam(group, user, data):
    """Create a group exam and one linked normal exam in each campus."""
    name = (data.get("name") or "").strip()
    exam_type = (data.get("exam_type") or "mock").strip().lower()
    if exam_type not in dict(GroupExam.TYPE_CHOICES):
        exam_type = "mock"
    term_name = (data.get("term_name") or "").strip()
    instructions = (data.get("instructions") or "").strip()
    try:
        year = int(data.get("year") or date.today().year)
    except (TypeError, ValueError):
        year = date.today().year
    try:
        max_score = max(1, int(data.get("max_score") or 100))
    except (TypeError, ValueError):
        max_score = 100

    def _date(key):
        try:
            return date.fromisoformat((data.get(key) or "").strip())
        except (TypeError, ValueError):
            return None

    start_date = _date("start_date")
    end_date = _date("end_date")
    if start_date and end_date and end_date < start_date:
        start_date, end_date = end_date, start_date

    if not name:
        raise ValueError("Give the exam a name.")

    def _values(key):
        if hasattr(data, "getlist"):
            return data.getlist(key)
        value = data.get(key, [])
        return value if isinstance(value, (list, tuple)) else [value]

    campuses = campuses_in_group(group)
    campus_map = {str(school.pk): school for school in campuses}
    chosen_ids = [str(pk) for pk in _values("campuses") if str(pk) in campus_map]
    chosen = [campus_map[pk] for pk in chosen_ids]
    if not chosen:
        raise ValueError("Choose at least one campus.")

    grading_raw = str(data.get("grading_system") or "").strip()
    grading_system = None
    if grading_raw:
        if not grading_raw.isdigit():
            raise ValueError("Choose a valid grading system for this joint exam.")
        grading_system = next(
            (s for s in available_grading_systems(group)
             if s.pk == int(grading_raw)),
            None,
        )
        if grading_system is None:
            raise ValueError(
                "Choose an active grading system from this group's campuses "
                "or the built-in templates."
            )

    subjects = []
    seen = set()
    for raw in _values("subjects"):
        label = (raw or "").strip()
        key = normalise_subject(label)
        if label and key not in seen:
            seen.add(key)
            subjects.append(label)
    if not subjects:
        raise ValueError("Choose at least one subject.")

    if GroupExam.objects.filter(
        group=group, name__iexact=name, year=year, term_name__iexact=term_name,
    ).exists():
        raise ValueError("This group already has an exam with that name, year and term.")

    with transaction.atomic():
        group_exam = GroupExam.objects.create(
            group=group, name=name, exam_type=exam_type, year=year,
            term_name=term_name, max_score=max_score,
            grading_system=grading_system, start_date=start_date,
            end_date=end_date, instructions=instructions, status="open",
            created_by=user,
        )
        for index, subject_name in enumerate(subjects):
            GroupExamSubject.objects.create(
                group_exam=group_exam, name=subject_name,
                max_score=max_score, order=index,
            )
        for school in chosen:
            term = _resolve_term(school, year, term_name)
            if Exam.objects.filter(
                school=school, name__iexact=name, year=year, term=term,
            ).exists():
                raise ValueError(
                    f"{school.name} already has an exam named '{name}' for that year and term."
                )
            exam = Exam.objects.create(
                school=school, name=name, year=year, term=term,
                max_score=max_score, is_active=True, group_exam=group_exam,
            )
            GroupExamCampus.objects.create(
                group_exam=group_exam, school=school, exam=exam,
            )
    return group_exam


def _published_exam_ids(exam_ids):
    """Linked exam ids whose latest class publication is live.

    A class can accumulate several publication rows (publish, unpublish,
    republish). Only the newest row for that class and exam decides the
    state, so a revoked publication never stays counted as published.
    """
    exam_ids = list(exam_ids)
    if not exam_ids:
        return set()
    pubs = (ResultPublication.objects.filter(exam_id__in=exam_ids)
            .order_by("-published_at", "-id"))
    latest = {}
    for pub in pubs:
        latest.setdefault((pub.school_class_id, pub.exam_id), pub)
    return {
        exam_id for (_class_id, exam_id), pub in latest.items()
        if pub.status == "published"
    }


def set_exam_status(group_exam, status, user=None):
    """Open/close mark entry or publish the joint results.

    Group publication is separate from each school's own ResultPublication.
    It never creates, changes or removes a school publication row, so a
    campus can still approve and publish its results before or after this.
    """
    valid = dict(GroupExam.STATUS_CHOICES)
    if status not in valid:
        raise ValueError("Unknown exam status.")
    changed = group_exam.status != status
    group_exam.status = status
    fields = ["status"]
    if status == "published" and (changed or group_exam.published_at is None):
        group_exam.published_by = user
        group_exam.published_at = timezone.now()
        fields += ["published_by", "published_at"]
    group_exam.save(update_fields=fields)
    # Linked exams follow the entry window. Published/archived stays inactive.
    Exam.objects.filter(group_exam=group_exam).update(
        is_active=status in ("open",)
    )
    return changed


def approve_pending_for_campus(group_exam, campus_row, approver):
    """Approve submitted mark batches and pending result rows for one school.

    This is the same approval a school admin makes, done by the head office on
    the school's behalf for the same mock/joint exam.
    """
    from .portal_modules import sync_batch_to_results

    school, exam = campus_row.school, campus_row.exam
    now = timezone.now()
    batches = list(MarkEntryBatch.objects.filter(
        school=school, exam=exam, status="submitted",
    ).select_related("subject", "school_class"))
    batch_approved = 0
    written = 0
    with transaction.atomic():
        for batch in batches:
            batch.status = "approved"
            batch.approved_at = now
            batch.approved_by = approver
            batch.save(update_fields=["status", "approved_at", "approved_by"])
            batch.entries.update(
                status="approved", approved_at=now, approved_by=approver,
            )
            written += sync_batch_to_results(batch, approver=approver)
            batch_approved += 1
        approvals = list(ResultApproval.objects.filter(
            result__exam=exam, result__school=school,
            status__in=("pending", "checked"),
        ))
        for approval in approvals:
            approval.status = "approved"
            approval.approved_by = approver
            approval.approved_at = now
            approval.remarks = (
                (approval.remarks or "") +
                " Approved by the group head office for the joint exam."
            ).strip()
            approval.save(update_fields=[
                "status", "approved_by", "approved_at", "remarks", "updated_at",
            ])
    return {"batches": batch_approved, "written": written,
            "approvals": len(approvals)}


def approve_pending_all(group_exam, approver, campus=None):
    rows = list(group_exam.campuses.select_related("school", "exam"))
    if campus is not None:
        rows = [row for row in rows if row.school_id == campus.pk]
    total = {"batches": 0, "written": 0, "approvals": 0}
    for row in rows:
        result = approve_pending_for_campus(group_exam, row, approver)
        for key in total:
            total[key] += result[key]
    return total


def monitoring(group_exam):
    """One monitoring row per campus, with subject progress for the grid."""
    campuses = list(group_exam.campuses.select_related("school", "exam").all())
    exam_ids = [row.exam_id for row in campuses]
    subjects = list(group_exam.subjects.all())
    subject_keys = {normalise_subject(s.name): s for s in subjects}

    batch_rows = list(MarkEntryBatch.objects.filter(exam_id__in=exam_ids)
                      .select_related("school", "subject"))
    approval_counts = {}
    for row in (ResultApproval.objects.filter(result__exam_id__in=exam_ids)
                .values("result__school_id", "status").annotate(n=Count("result_id"))):
        approval_counts[(row["result__school_id"], row["status"])] = row["n"]
    entry_counts = dict(Result.objects.filter(exam_id__in=exam_ids)
                        .values_list("school_id").annotate(n=Count("id")))
    published_exam_ids = _published_exam_ids(exam_ids)
    offered = defaultdict(set)
    for school_id, name in Subject.objects.filter(
        school_id__in=[row.school_id for row in campuses],
    ).values_list("school_id", "name"):
        offered[school_id].add(normalise_subject(name))

    batches_by_school = defaultdict(list)
    for batch in batch_rows:
        batches_by_school[batch.school_id].append(batch)

    rows = []
    totals = {"campuses": len(campuses), "batches": 0, "approved_batches": 0,
              "submitted_batches": 0, "results": 0, "pending": 0,
              "published": 0, "learners": 0}
    for row in campuses:
        school = row.school
        batches = batches_by_school.get(school.pk, [])
        counts = defaultdict(int)
        subject_status = {}
        subject_hits = defaultdict(list)
        for batch in batches:
            counts[batch.status] += 1
            key = normalise_subject(batch.subject.name)
            if key in subject_keys:
                subject_hits[key].append(batch.status)
        total_batches = len(batches)
        approved = counts.get("approved", 0)
        submitted = counts.get("submitted", 0)
        pending_approvals = sum(
            approval_counts.get((school.pk, status), 0)
            for status in ("pending", "checked")
        )
        approved_results = approval_counts.get((school.pk, "approved"), 0)
        results_total = entry_counts.get(school.pk, 0)
        published = row.exam_id in published_exam_ids
        if published:
            campus_status, tone = "Published", "ok"
        elif approved_results and not pending_approvals and not submitted:
            campus_status, tone = "Approved", "ok"
        elif submitted or pending_approvals:
            campus_status, tone = "In review", "watch"
        elif total_batches or results_total:
            campus_status, tone = "In progress", "watch"
        else:
            campus_status, tone = "Not started", ""

        cells = []
        for subject in subjects:
            key = normalise_subject(subject.name)
            statuses = subject_hits.get(key, [])
            if not statuses and key not in offered.get(school.pk, set()):
                label, cell_tone = "Not offered", "muted"
            elif not statuses:
                label, cell_tone = "Not started", "muted"
            elif all(s == "approved" for s in statuses):
                label, cell_tone = "Approved", "ok"
            elif any(s == "submitted" for s in statuses):
                label, cell_tone = "Submitted", "watch"
            elif any(s == "returned" for s in statuses):
                label, cell_tone = "Returned", "critical"
            else:
                label, cell_tone = "Draft", "watch"
            cells.append({"subject": subject.name, "label": label, "tone": cell_tone})
            subject_status[subject.id] = label

        progress = round(approved * 100 / total_batches) if total_batches else 0
        rows.append({
            "campus": row, "school": school, "exam": row.exam,
            "batches": total_batches, "approved_batches": approved,
            "submitted_batches": submitted,
            "draft_batches": counts.get("draft", 0),
            "returned_batches": counts.get("returned", 0),
            "results": results_total, "approved_results": approved_results,
            "pending_approvals": pending_approvals,
            "published": published, "status": campus_status, "tone": tone,
            "progress": progress, "subject_cells": cells,
            "has_pending": submitted > 0 or pending_approvals > 0,
        })
        totals["batches"] += total_batches
        totals["approved_batches"] += approved
        totals["submitted_batches"] += submitted
        totals["results"] += results_total
        totals["pending"] += pending_approvals
        totals["published"] += 1 if published else 0
    return {
        "rows": rows, "subjects": subjects, "totals": totals,
        "has_pending": any(row["has_pending"] for row in rows),
    }


def _rank_key(row):
    return (-(row["average"] or 0), -(row["total_percent"] or 0), row["name"] or "")


def results_data(group_exam, campus=None):
    """Joint ranking, campus league, subject analysis and grade split."""
    subjects = list(group_exam.subjects.all())
    subject_map = {normalise_subject(s.name): s for s in subjects}
    campuses = list(group_exam.campuses.select_related("school", "exam").all())
    if campus is not None:
        campuses = [row for row in campuses if row.school_id == campus.pk]
    exam_ids = [row.exam_id for row in campuses]
    published_exam_ids = _published_exam_ids(exam_ids)

    pass_mark = _pass_mark(group_exam)
    scale = grade_scale(group_exam)

    approved_ids = ResultApproval.objects.filter(
        status="approved", result__exam_id__in=exam_ids,
    ).values_list("result_id", flat=True)
    results = (
        Result.objects.filter(id__in=approved_ids, exam_id__in=exam_ids)
        .select_related("student", "student__student_class", "school",
                        "subject", "exam")
        .order_by("id")
    )

    learners = {}
    subject_stats = {
        s.id: {"subject": s.name, "max_score": s.max_score, "entries": 0,
               "sum_pct": 0.0, "highest": None, "lowest": None,
               "passed": 0, "campuses": set()}
        for s in subjects
    }
    entries_total = 0
    for result in results:
        key = normalise_subject(result.subject.name)
        subject = subject_map.get(key)
        if subject is None:
            continue
        max_score = subject.max_score or group_exam.max_score or 100
        pct = max(0.0, min(100.0, float(result.marks) * 100 / max_score))
        entries_total += 1
        stat = subject_stats[subject.id]
        stat["entries"] += 1
        stat["sum_pct"] += pct
        stat["highest"] = pct if stat["highest"] is None else max(stat["highest"], pct)
        stat["lowest"] = pct if stat["lowest"] is None else min(stat["lowest"], pct)
        stat["passed"] += 1 if pct >= pass_mark else 0
        stat["campuses"].add(result.school_id)

        learner_key = (result.student_id, result.school_id)
        learner = learners.get(learner_key)
        if learner is None:
            learner = {
                "student": result.student,
                "name": (result.student.name or result.student.student_id
                         or "Learner"),
                "student_id": result.student.student_id or "",
                "school": result.school,
                "campus": result.school.name,
                "klass": (result.student.student_class.name
                          if getattr(result.student, "student_class", None) else "—"),
                "subjects": {},
            }
            learners[learner_key] = learner
        learner["subjects"][subject.id] = {
            "subject": subject.name, "marks": float(result.marks),
            "max_score": max_score, "pct": round(pct, 1),
        }

    learner_rows = []
    for learner in learners.values():
        values = list(learner["subjects"].values())
        if not values:
            continue
        average = round(sum(v["pct"] for v in values) / len(values), 1)
        total_percent = round(sum(v["pct"] for v in values), 1)
        grade = joint_grade(average, group_exam)
        learner_rows.append({
            "name": learner["name"],
            "student_id": learner["student_id"],
            "campus": learner["campus"],
            "school": learner["school"],
            "klass": learner["klass"],
            "subjects": values,
            "taken": len(values),
            "average": average,
            "total_percent": total_percent,
            "grade": grade,
        })
    learner_rows.sort(key=_rank_key)
    for index, row in enumerate(learner_rows, 1):
        row["rank"] = index

    campus_rows = []
    for campus_row in campuses:
        school = campus_row.school
        campus_learners = [r for r in learner_rows if r["school"].pk == school.pk]
        school_results = [
            r for r in results
            if r.school_id == school.pk
            and normalise_subject(r.subject.name) in subject_map
        ]
        percentages = []
        for result in school_results:
            subject = subject_map.get(normalise_subject(result.subject.name))
            max_score = (subject.max_score if subject else group_exam.max_score) or 100
            percentages.append(max(0.0, min(100.0, float(result.marks) * 100 / max_score)))
        average = round(sum(percentages) / len(percentages), 1) if percentages else None
        passed = sum(1 for p in percentages if p >= pass_mark)
        campus_rows.append({
            "campus": campus_row, "school": school,
            "learners": len(campus_learners),
            "entries": len(school_results),
            "average": average,
            "pass_rate": round(passed * 100 / len(percentages), 1) if percentages else None,
            "best": campus_learners[0] if campus_learners else None,
            "published": campus_row.exam_id in published_exam_ids,
        })
    campus_rows.sort(key=lambda row: (
        -(row["average"] if row["average"] is not None else -1),
        row["school"].name,
    ))
    for index, row in enumerate(campus_rows, 1):
        row["rank"] = index

    subject_rows = []
    for subject in subjects:
        stat = subject_stats[subject.id]
        entries = stat["entries"]
        subject_rows.append({
            "subject": subject.name,
            "entries": entries,
            "campuses": len(stat["campuses"]),
            "average": round(stat["sum_pct"] / entries, 1) if entries else None,
            "highest": round(stat["highest"], 1) if stat["highest"] is not None else None,
            "lowest": round(stat["lowest"], 1) if stat["lowest"] is not None else None,
            "pass_rate": round(stat["passed"] * 100 / entries, 1) if entries else None,
        })

    grade_counts = {band["code"]: 0 for band in scale}
    for row in learner_rows:
        grade_counts[row["grade"]["code"]] = grade_counts.get(row["grade"]["code"], 0) + 1
    grade_rows = [
        {"code": band["code"], "name": band["name"],
         "count": grade_counts.get(band["code"], 0),
         "percent": round(grade_counts.get(band["code"], 0) * 100 / len(learner_rows), 1)
         if learner_rows else 0, "min": band["min"], "pass": band["pass"],
         "color": band["color"]}
        for band in scale
    ]

    overall = None
    pass_rate = None
    if learner_rows:
        overall = round(sum(r["average"] for r in learner_rows) / len(learner_rows), 1)
        pass_rate = round(
            sum(1 for r in learner_rows if r["grade"]["pass"]) * 100 / len(learner_rows), 1,
        )

    return {
        "subject_rows": subject_rows,
        "campus_rows": campus_rows,
        "learner_rows": learner_rows,
        "grade_rows": grade_rows,
        "entries": entries_total,
        "learners_count": len(learner_rows),
        "overall_average": overall,
        "pass_rate": pass_rate,
        "published": group_exam.status == "published",
        "grade_scale": scale,
        "grading_system_name": (
            group_exam.grading_system.name if group_exam.grading_system_id else ""
        ),
    }


def _header_style(cell):
    from openpyxl.styles import Font, PatternFill
    cell.font = Font(color="FFFFFF", bold=True)
    cell.fill = PatternFill("solid", fgColor="163A5F")


def _add_sheet(workbook, title, headers, rows, widths=None):
    sheet = workbook.create_sheet(title=title[:31])
    sheet.append(headers)
    for cell in sheet[1]:
        _header_style(cell)
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    if rows:
        sheet.auto_filter.ref = sheet.dimensions
    for index, header in enumerate(headers, 1):
        width = (widths or {}).get(header, max(12, min(28, len(str(header)) + 4)))
        sheet.column_dimensions[chr(64 + index) if index <= 26 else "Z"].width = width
    return sheet


def excel_response(group_exam, data, filename, include_ranking=True):
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    if include_ranking:
        ranking_rows = []
        for row in data["learner_rows"][:500]:
            ranking_rows.append([
                row["rank"], row["name"], row["student_id"], row["campus"],
                row["klass"], row["taken"], row["average"], row["grade"]["code"],
                row["grade"]["name"], "Yes" if row["grade"]["pass"] else "No",
            ])
        _add_sheet(
            workbook, "Joint ranking",
            ["Rank", "Learner", "Student ID", "Campus", "Class", "Subjects",
             "Average %", "Grade", "Remark", "Pass"],
            ranking_rows,
            {"Learner": 26, "Campus": 28, "Student ID": 14},
        )
    league_rows = []
    for row in data["campus_rows"]:
        league_rows.append([
            row["rank"], row["school"].name, row["learners"], row["entries"],
            row["average"], row["pass_rate"],
            row["best"]["name"] if row["best"] else "",
            row["best"]["average"] if row["best"] else "",
        ])
    _add_sheet(
        workbook, "Campus league",
        ["Rank", "Campus", "Learners", "Entries", "Average %", "Pass rate %",
         "Best learner", "Best average %"],
        league_rows, {"Campus": 28, "Best learner": 24},
    )
    subject_rows = []
    for row in data["subject_rows"]:
        subject_rows.append([
            row["subject"], row["entries"], row["campuses"], row["average"],
            row["highest"], row["lowest"], row["pass_rate"],
        ])
    _add_sheet(
        workbook, "Subject analysis",
        ["Subject", "Entries", "Campuses", "Average %", "Highest %",
         "Lowest %", "Pass rate %"],
        subject_rows, {"Subject": 24},
    )
    grade_rows = [
        [row["code"], row["name"], f"{row['min']}%+", row["count"], row["percent"]]
        for row in data["grade_rows"]
    ]
    _add_sheet(
        workbook, "Grade distribution",
        ["Grade", "Remark", "From", "Learners", "Share %"],
        grade_rows, {"Remark": 22},
    )
    response = HttpResponse(
        content_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
    )
    workbook.save(response)
    response["Content-Disposition"] = f'attachment; filename="{filename}.xlsx"'
    return response


def export_joint_exam(request, group_exam, kind="results", fmt="xlsx",
                      campus=None):
    from .report_exports import _pdf_response

    data = results_data(group_exam, campus=campus)
    scope = campus.name if campus is not None else group_exam.group.name
    base_name = f"joint_exam_{group_exam.pk}_{kind}"
    if fmt == "xlsx":
        return excel_response(
            group_exam, data, base_name, include_ranking=(kind == "results"),
        )

    title_type = group_exam.get_exam_type_display()
    if kind == "analysis":
        headers = ["Rank", "Campus", "Learners", "Entries", "Average %",
                   "Pass rate %", "Best learner", "Best average %"]
        rows = [
            [row["rank"], row["school"].name, row["learners"], row["entries"],
             row["average"] if row["average"] is not None else "—",
             row["pass_rate"] if row["pass_rate"] is not None else "—",
             row["best"]["name"] if row["best"] else "—",
             row["best"]["average"] if row["best"] else "—"]
            for row in data["campus_rows"]
        ]
        title = f"{scope} — {group_exam.name} · campus analysis"
        filename = f"joint_exam_{group_exam.pk}_analysis"
    else:
        headers = ["Rank", "Learner", "Campus", "Class", "Subjects",
                   "Average %", "Grade", "Remark"]
        rows = [
            [row["rank"], row["name"], row["campus"], row["klass"], row["taken"],
             row["average"], row["grade"]["code"], row["grade"]["name"]]
            for row in data["learner_rows"][:200]
        ]
        title = f"{scope} — {group_exam.name} · joint results"
        filename = f"joint_exam_{group_exam.pk}_results"
    scale_label = (
        group_exam.grading_system.name if group_exam.grading_system_id
        else "Default joint scale (A–E)"
    )
    subtitle = (
        f"{title_type} · {group_exam.year}"
        + (f" · {group_exam.term_name}" if group_exam.term_name else "")
        + f" · grading: {scale_label}"
    )
    return _pdf_response(request, title, headers, rows, filename,
                         subtitle=subtitle)
