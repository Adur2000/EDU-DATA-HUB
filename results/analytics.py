import json

from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from .views import require_perm
from django.db.models import Avg, Sum, Count, Q
from django.db.models.functions import TruncWeek

from . import grading
from .models import (
    Student,
    Result,
    Attendance,
    Subject,
    Teacher,
    SchoolClass,
    Exam,
    Stream,
    Term,
)


# =====================================================
# PERFORMANCE LEVELS
# =====================================================

# Legacy CBC points/colours kept as fallback; live values come from the
# configurable grading engine per school (see analytics_dashboard).
POINTS_MAP = {
    "BE2": 1, "BE1": 2, "AE2": 3, "AE1": 4,
    "ME2": 5, "ME1": 6, "EE2": 7, "EE1": 8,
}

_LEGACY_COLORS = {
    "EE1": "#15803d", "EE2": "#16a34a",
    "ME1": "#2563eb", "ME2": "#3b82f6",
    "AE1": "#d97706", "AE2": "#f59e0b",
    "BE1": "#dc2626", "BE2": "#991b1b",
}


def performance_level(score):
    """Engine-driven grade code (legacy CBC when no system configured)."""
    from .grading import calculate_grade
    return calculate_grade(score)["grade_code"]


def level_badge_color(level):
    from .models import GradingRule
    color = (
        GradingRule.objects.filter(grade_code=level)
        .exclude(color="").values_list("color", flat=True).first()
    )
    return color or _LEGACY_COLORS.get(level, "#6b7280")


@login_required
@require_perm("can_view_analytics")
def analytics_dashboard(request):
    school = request.user.school

    # Configurable grading: every level/points computation below uses the
    # school's active grading system (legacy CBC fallback when none).
    gsys = grading.get_active_system(school)
    _legend = grading.grading_legend(grading_system=gsys)

    def performance_level(score, _gsys=gsys):  # noqa: F811 - school-aware shadow
        return grading.calculate_grade(score, grading_system=_gsys)["grade_code"]

    points_map = {item["grade_code"]: item["points"] for item in _legend}

    # ==========================================
    # BASE DATA
    # ==========================================

    results = (
        Result.objects.filter(student__school=school)
        .select_related(
            "student",
            "student__student_class",
            "subject",
            "exam",
            "exam__term",
        )
    )

    students = Student.objects.filter(school=school).select_related("student_class")
    classes_qs = SchoolClass.objects.filter(school=school).order_by("name")

    # ==========================================
    # FILTERS
    # ==========================================

    term_filter = (request.GET.get("term") or "").strip()
    exam_filter = (request.GET.get("exam") or "").strip()
    stream_filter = (request.GET.get("stream") or "").strip()
    compare = request.GET.get("compare", "exam")

    if term_filter:
        results = results.filter(exam__term__name=term_filter)
    if exam_filter:
        results = results.filter(exam_id=exam_filter) if exam_filter.isdigit() else results.filter(exam__name=exam_filter)
    if stream_filter:
        # A class belongs to at most one stream, so filtering by stream
        # narrows results to the classes attached to that stream.
        results = results.filter(student__student_class__stream__name=stream_filter)

    # Filter option lists. Term options union the school's own terms with
    # legacy school=NULL terms reachable through the school's exams so the
    # dropdown always shows every term with data.
    _term_ids = set(
        Term.objects.filter(school=school).values_list("id", flat=True)
    ) | set(
        Exam.objects.filter(school=school)
        .exclude(term__isnull=True)
        .values_list("term_id", flat=True)
    )
    term_options = list(
        Term.objects.filter(id__in=_term_ids).order_by("-start_date", "name")
    )
    exam_options = list(
        Exam.objects.filter(school=school).order_by("-year", "-id")
    )
    stream_options = list(
        Stream.objects.filter(school=school).order_by("name")
    )

    # ==========================================
    # COMPARISON ITEMS (exam vs term)
    # ==========================================

    if compare == "term":
        comparison_items = list(
            results.order_by("exam__term__id")
            .values_list("exam__term__name", flat=True)
            .distinct()
        )
    else:
        comparison_items = list(
            results.order_by("exam__year", "exam__id")
            .values_list("exam__id", flat=True)
            .distinct()
        )

    # =====================================================
    # 1. GENDER ANALYTICS
    # =====================================================

    gender_stats = (
        results.values("student__gender")
        .annotate(avg_score=Avg("marks"))
        .order_by("student__gender")
    )

    # =====================================================
    # 2. CLASS ANALYTICS
    # =====================================================

    class_stats = (
        results.values("student__student_class__name")
        .annotate(avg_score=Avg("marks"))
        .order_by("student__student_class__name")
    )

    # =====================================================
    # 3. SUBJECT ANALYTICS
    # =====================================================

    subject_stats = (
        results.values("subject__name")
        .annotate(avg_score=Avg("marks"))
        .order_by("-avg_score")
    )

    # =====================================================
    # 4. PERFORMANCE TREND
    # =====================================================

    trend = []
    term_names = results.values_list("exam__term__name", flat=True).distinct()

    for term in term_names:
        term_results = results.filter(exam__term__name=term)
        avg_marks = term_results.aggregate(avg=Avg("marks"))["avg"] or 0
        trend.append({
            "term": term,
            "avg_score": round(avg_marks, 2),
            "level": performance_level(avg_marks),
        })

    # =====================================================
    # 5. STUDENT PERFORMANCE TABLE
    # =====================================================

    student_totals = []

    for student in students:
        s_results = results.filter(student=student)
        total_marks = s_results.aggregate(total=Sum("marks"))["total"] or 0
        average_marks = s_results.aggregate(avg=Avg("marks"))["avg"] or 0

        student_totals.append({
            "student": student,
            "class": student.student_class.name if student.student_class else "-",
            "total": round(total_marks, 2),
            "average": round(average_marks, 2),
            "level": performance_level(average_marks),
        })

    student_totals.sort(key=lambda x: x["total"], reverse=True)

    for rank, row in enumerate(student_totals, start=1):
        row["rank"] = rank

    top_students = student_totals[:10]
    bottom_students = sorted(student_totals, key=lambda x: x["total"])[:10]

    # =====================================================
    # 6. STUDENT IMPROVEMENT ANALYSIS
    # =====================================================

    most_improved_students = []
    most_dropped_students = []

    for student in students:
        comparison_scores = {}

        for item in comparison_items:
            if compare == "term":
                qs = results.filter(student=student, exam__term__name=item)
            else:
                qs = results.filter(student=student, exam_id=item)

            total_points = 0
            total_marks = 0

            for r in qs:
                total_marks += r.marks
                level = performance_level(r.marks)
                total_points += points_map[level]

            comparison_scores[item] = {"points": total_points, "marks": total_marks}

        if len(comparison_scores) < 2:
            continue

        values = list(comparison_scores.values())
        previous_points = values[-2]["points"]
        current_points = values[-1]["points"]
        previous_marks = values[-2]["marks"]
        current_marks = values[-1]["marks"]

        change = current_points - previous_points

        record = {
            "student": student,
            "class": student.student_class.name if student.student_class else "-",
            "previous": previous_points,
            "current": current_points,
            "change": change,
            "level": performance_level(current_marks),
        }

        if change > 0:
            most_improved_students.append(record)
        elif change < 0:
            most_dropped_students.append(record)

    most_improved_students.sort(key=lambda x: x["change"], reverse=True)
    most_dropped_students.sort(key=lambda x: x["change"])

    for rank, row in enumerate(most_improved_students, start=1):
        row["rank"] = rank
    for rank, row in enumerate(most_dropped_students, start=1):
        row["rank"] = rank

    most_improved_students = most_improved_students[:10]
    most_dropped_students = most_dropped_students[:10]

    # =====================================================
    # 7. SUBJECT RANKINGS (latest exam)
    # =====================================================

    subject_rankings = {}
    latest_exam_obj = results.order_by("-exam__year", "-exam_id").first()
    latest_exam_name = ""

    if latest_exam_obj:
        latest_exam = latest_exam_obj.exam
        latest_exam_name = latest_exam.name
        subjects_qs = Subject.objects.filter(school=school)

        for subject in subjects_qs:
            rankings = []
            subject_results = Result.objects.filter(
                student__school=school,
                subject=subject,
                exam=latest_exam
            ).select_related("student", "student__student_class")

            seen = set()
            for r in subject_results:
                if r.student_id not in seen:
                    seen.add(r.student_id)
                    rankings.append({
                        "student": r.student.name,
                        "class": r.student.student_class.name if r.student.student_class else "-",
                        "average": r.marks,
                        "level": performance_level(r.marks),
                    })

            rankings.sort(key=lambda x: x["average"], reverse=True)

            if rankings:
                subject_rankings[subject.name] = {
                    "top3": rankings[:3],
                    "bottom3": rankings[-3:],
                }

    # =====================================================
    # 8. SUBJECT ANALYTICS BY GENDER (latest exam)
    # =====================================================

    subject_gender_rankings = {}

    if latest_exam_obj:
        latest_exam = latest_exam_obj.exam
        genders = (
            Result.objects.filter(student__school=school, exam=latest_exam)
            .values_list("student__gender", flat=True)
            .distinct()
        )

        for subject in Subject.objects.filter(school=school):
            gender_data = {}
            has_data = False

            for gender in genders:
                if not gender:
                    continue
                rankings = []
                for r in Result.objects.filter(
                    student__school=school,
                    subject=subject,
                    exam=latest_exam,
                    student__gender=gender
                ).select_related("student", "student__student_class"):
                    rankings.append({
                        "student": r.student.name,
                        "class": r.student.student_class.name if r.student.student_class else "-",
                        "average": r.marks,
                        "level": performance_level(r.marks),
                    })

                rankings.sort(key=lambda x: x["average"], reverse=True)

                if rankings:
                    class_avg = round(sum(r["average"] for r in rankings) / len(rankings), 1)
                    gender_data[gender] = {
                        "top3": rankings[:3],
                        "bottom3": rankings[-3:],
                        "count": len(rankings),
                        "avg": class_avg,
                    }
                    has_data = True

            if has_data:
                subject_gender_rankings[subject.name] = gender_data

    # =====================================================
    # 9. SUBJECT ANALYTICS BY CLASS (latest exam)
    # =====================================================

    subject_class_rankings = {}

    if latest_exam_obj:
        latest_exam = latest_exam_obj.exam
        class_names = (
            Result.objects.filter(student__school=school, exam=latest_exam)
            .values_list("student__student_class__name", flat=True)
            .distinct()
            .order_by("student__student_class__name")
        )

        for subject in Subject.objects.filter(school=school):
            class_data = {}
            has_data = False

            for class_name in class_names:
                if not class_name:
                    continue
                rankings = []
                for r in Result.objects.filter(
                    student__school=school,
                    subject=subject,
                    exam=latest_exam,
                    student__student_class__name=class_name
                ).select_related("student", "student__student_class"):
                    rankings.append({
                        "student": r.student.name,
                        "class": class_name,
                        "average": r.marks,
                        "level": performance_level(r.marks),
                    })

                rankings.sort(key=lambda x: x["average"], reverse=True)

                if rankings:
                    class_avg = round(sum(r["average"] for r in rankings) / len(rankings), 1)
                    class_data[class_name] = {
                        "top3": rankings[:3],
                        "bottom3": rankings[-3:],
                        "class_avg": class_avg,
                        "count": len(rankings),
                    }
                    has_data = True

            if has_data:
                subject_class_rankings[subject.name] = class_data

    # =====================================================
    # 10. SUBJECT CHANGE (unified — all subjects)
    # =====================================================

    most_improved_subjects = []
    most_dropped_subjects = []
    subject_changes = []

    subjects_qs = Subject.objects.filter(school=school)

    for subject in subjects_qs:
        comparison_scores = {}
        teachers = (
            ", ".join(subject.teacher_set.values_list("full_name", flat=True))
            or "Not Assigned"
        )

        for item in comparison_items:
            if compare == "term":
                s_results = results.filter(subject=subject, exam__term__name=item)
            else:
                s_results = results.filter(subject=subject, exam_id=item)

            average = s_results.aggregate(avg=Avg("marks"))["avg"]
            comparison_scores[item] = average if average is not None else 0

        if len(comparison_scores) < 2:
            continue

        values = list(comparison_scores.values())
        previous_average = values[-2]
        current_average = values[-1]
        change = current_average - previous_average

        record = {
            "subject": subject.name,
            "teacher": teachers,
            "previous": round(previous_average, 2),
            "current": round(current_average, 2),
            "change": round(change, 2),
            "level": performance_level(current_average),
        }

        subject_changes.append(record)

        if change > 0:
            most_improved_subjects.append({**record, "rank": 0})
        elif change < 0:
            most_dropped_subjects.append({**record, "rank": 0})

    subject_changes.sort(key=lambda x: x["change"], reverse=True)
    for rank, row in enumerate(subject_changes, start=1):
        row["rank"] = rank

    most_improved_subjects = sorted(most_improved_subjects, key=lambda x: x["change"], reverse=True)
    most_dropped_subjects = sorted(most_dropped_subjects, key=lambda x: x["change"])
    for rank, row in enumerate(most_improved_subjects, start=1):
        row["rank"] = rank
    for rank, row in enumerate(most_dropped_subjects, start=1):
        row["rank"] = rank

    most_improved_subjects = most_improved_subjects[:10]
    most_dropped_subjects = most_dropped_subjects[:10]

    # =====================================================
    # 11. ATTENDANCE TAB — DAILY SUMMARY PER CLASS
    # =====================================================

    att_class_filter = request.GET.get("att_class", "")
    att_student_id = request.GET.get("att_student", "")

    base_att = Attendance.objects.filter(student__school=school).select_related(
        "student", "student__student_class"
    )

    if att_class_filter:
        base_att = base_att.filter(student__student_class__name=att_class_filter)

    # Daily summary — last 45 days
    daily_att_qs = (
        base_att
        .values("date", "student__student_class__name")
        .annotate(
            present=Count("id", filter=Q(status="Present")),
            absent=Count("id", filter=Q(status="Absent")),
            total=Count("id"),
        )
        .order_by("-date", "student__student_class__name")
    )[:90]

    daily_att = []
    for row in daily_att_qs:
        total = row["total"] or 1
        daily_att.append({
            "date": row["date"],
            "class_name": row["student__student_class__name"] or "Unknown",
            "present": row["present"],
            "absent": row["absent"],
            "total": row["total"],
            "pct": round(row["present"] / total * 100, 1),
        })

    # Weekly summary — last 12 weeks
    weekly_att_qs = (
        base_att
        .annotate(week=TruncWeek("date"))
        .values("week", "student__student_class__name")
        .annotate(
            present=Count("id", filter=Q(status="Present")),
            absent=Count("id", filter=Q(status="Absent")),
            total=Count("id"),
        )
        .order_by("-week", "student__student_class__name")
    )[:60]

    weekly_att = []
    for row in weekly_att_qs:
        total = row["total"] or 1
        weekly_att.append({
            "week_start": row["week"],
            "class_name": row["student__student_class__name"] or "Unknown",
            "present": row["present"],
            "absent": row["absent"],
            "total": row["total"],
            "pct": round(row["present"] / total * 100, 1),
        })

    # =====================================================
    # 12. ATTENDANCE ↔ RESULTS CORRELATION (all students)
    # =====================================================

    correlation_data = []
    for stu in students:
        att_qs = Attendance.objects.filter(student=stu)
        total_att = att_qs.count()
        if total_att == 0:
            continue
        present_att = att_qs.filter(status="Present").count()
        att_pct = round(present_att / total_att * 100, 1)
        avg_score_val = Result.objects.filter(student=stu).aggregate(avg=Avg("marks"))["avg"]
        if avg_score_val is not None:
            correlation_data.append({
                "student": stu.name,
                "att_pct": att_pct,
                "avg_score": round(avg_score_val, 1),
                "class": stu.student_class.name if stu.student_class else "-",
            })

    # JSON for scatter chart
    correlation_json = json.dumps([
        {"x": d["att_pct"], "y": d["avg_score"], "label": d["student"]}
        for d in correlation_data
    ])

    # =====================================================
    # 13. PER-STUDENT ATTENDANCE DETAIL
    # =====================================================

    att_student_obj = None
    att_student_summary = None
    att_student_monthly = []   # monthly present/absent counts for bar chart
    att_student_exam_corr = [] # per-exam: att_pct in period + avg score

    if att_student_id:
        att_student_obj = Student.objects.filter(id=att_student_id, school=school).first()

    if att_student_obj:
        stu_att_all = Attendance.objects.filter(student=att_student_obj).order_by("date")
        total_att = stu_att_all.count()
        present_att = stu_att_all.filter(status="Present").count()
        absent_att = total_att - present_att

        att_student_summary = {
            "name": att_student_obj.name,
            "class": att_student_obj.student_class.name if att_student_obj.student_class else "-",
            "joined": att_student_obj.date_joined,
            "total": total_att,
            "present": present_att,
            "absent": absent_att,
            "pct": round(present_att / total_att * 100, 1) if total_att else 0,
        }

        # Monthly aggregation for timeline bar chart
        from django.db.models.functions import TruncMonth
        monthly_qs = (
            stu_att_all
            .annotate(month=TruncMonth("date"))
            .values("month")
            .annotate(
                present=Count("id", filter=Q(status="Present")),
                absent=Count("id", filter=Q(status="Absent")),
                total=Count("id"),
            )
            .order_by("month")
        )
        for row in monthly_qs:
            total = row["total"] or 1
            att_student_monthly.append({
                "month": row["month"].strftime("%b %Y") if row["month"] else "",
                "present": row["present"],
                "absent": row["absent"],
                "pct": round(row["present"] / total * 100, 1),
            })

        # Per-exam correlation for this student
        exams_for_student = (
            Result.objects.filter(student=att_student_obj)
            .values("exam__id", "exam__name", "exam__term__name", "exam__year")
            .distinct()
            .order_by("exam__year", "exam__id")
        )
        for ex in exams_for_student:
            ex_results = Result.objects.filter(student=att_student_obj, exam_id=ex["exam__id"])
            avg_sc = ex_results.aggregate(avg=Avg("marks"))["avg"] or 0
            total_pts = sum(
                points_map.get(performance_level(r.marks), 0) for r in ex_results
            )
            att_student_exam_corr.append({
                "exam": f"{ex['exam__name']} ({ex['exam__term__name'] or ''})",
                "avg_score": round(avg_sc, 1),
                "total_points": total_pts,
                "level": performance_level(avg_sc),
                "att_pct": att_student_summary["pct"],  # overall — we use monthly above for detail
            })

    # JSON for student monthly chart
    att_monthly_json = json.dumps([
        {"month": r["month"], "present": r["present"], "absent": r["absent"], "pct": r["pct"]}
        for r in att_student_monthly
    ])
    att_exam_corr_json = json.dumps(att_student_exam_corr)

    # =====================================================
    # 14. STUDENT TAB — FULL PROGRESS
    # =====================================================

    selected_student = request.GET.get("student")
    selected_exam = request.GET.get("student_exam")
    selected_subject_filter = request.GET.get("student_subject", "")

    student_summary = None
    student_results = Result.objects.none()
    student_subjects = []
    student_exams = []
    student_subject_progress_json = "{}"
    student_exam_trend_json = "[]"
    student_subjects_list = []   # unique subjects this student has results in

    if selected_student:
        student_summary = Student.objects.filter(id=selected_student, school=school).first()

    if student_summary:
        all_student_results = (
            Result.objects.filter(student=student_summary)
            .select_related("exam", "exam__term", "subject")
            .order_by("exam__year", "exam__id", "subject__name")
        )

        # List of exams for filter dropdown
        student_exams = (
            all_student_results
            .values("exam_id", "exam__name", "exam__term__name", "exam__year")
            .distinct()
            .order_by("-exam__year", "-exam_id")
        )

        # Unique subjects this student has results in
        student_subjects_list = sorted(set(
            r.subject.name for r in all_student_results
        ))

        # --- Subject progress across all exams ---
        # {subject_name: [{exam, marks, level}, ...]}
        subject_progress_raw = {}
        for r in all_student_results:
            subj = r.subject.name
            exam_label = (
                f"{r.exam.name}"
                f"{' (' + r.exam.term.name + ')' if r.exam.term else ''}"
            )
            if subj not in subject_progress_raw:
                subject_progress_raw[subj] = []
            subject_progress_raw[subj].append({
                "exam": exam_label,
                "marks": r.marks,
                "level": performance_level(r.marks),
            })

        student_subject_progress_json = json.dumps(subject_progress_raw)

        # --- Exam trend: total points per exam ---
        exam_ids_ordered = list(
            all_student_results
            .values("exam_id", "exam__name", "exam__term__name", "exam__year")
            .distinct()
            .order_by("exam__year", "exam__id")
        )
        exam_trend = []
        for ex in exam_ids_ordered:
            ex_results = all_student_results.filter(exam_id=ex["exam_id"])
            total_pts = sum(
                points_map.get(performance_level(r.marks), 0) for r in ex_results
            )
            avg_sc = ex_results.aggregate(avg=Avg("marks"))["avg"] or 0
            exam_trend.append({
                "exam": (
                    f"{ex['exam__name']}"
                    f"{' (' + ex['exam__term__name'] + ')' if ex['exam__term__name'] else ''}"
                ),
                "total_points": total_pts,
                "avg_score": round(avg_sc, 1),
            })
        student_exam_trend_json = json.dumps(exam_trend)

        # Current filtered results for the table (filtered by selected exam)
        student_results = all_student_results
        if selected_exam:
            student_results = student_results.filter(exam_id=selected_exam)
        if selected_subject_filter:
            student_results = student_results.filter(subject__name=selected_subject_filter)

        student_subjects = list(student_results.values("subject__name", "marks"))

    # =====================================================
    # CONTEXT
    # =====================================================

    return render(
        request,
        "analytics/analytics_dashboard.html",
        {
            # Results tab
            "gender_stats": gender_stats,
            "class_stats": class_stats,
            "subject_stats": subject_stats,
            "trend": trend,
            "top_students": top_students,
            "bottom_students": bottom_students,
            "most_improved_students": most_improved_students,
            "most_dropped_students": most_dropped_students,
            "most_improved_subjects": most_improved_subjects,
            "most_dropped_subjects": most_dropped_subjects,
            "subject_changes": subject_changes,
            "subject_rankings": subject_rankings,
            "subject_gender_rankings": subject_gender_rankings,
            "subject_class_rankings": subject_class_rankings,
            "latest_exam_name": latest_exam_name,
            "compare": compare,
            "term_filter": term_filter,
            "exam_filter": exam_filter,
            "stream_filter": stream_filter,
            "term_options": term_options,
            "exam_options": exam_options,
            "stream_options": stream_options,

            # Attendance tab
            "classes_qs": classes_qs,
            "att_class_filter": att_class_filter,
            "att_student_id": att_student_id,
            "daily_att": daily_att,
            "weekly_att": weekly_att,
            "correlation_json": correlation_json,
            "correlation_data": correlation_data,
            "att_student_obj": att_student_obj,
            "att_student_summary": att_student_summary,
            "att_monthly_json": att_monthly_json,
            "att_exam_corr_json": att_exam_corr_json,
            "att_student_monthly": att_student_monthly,
            "att_student_exam_corr": att_student_exam_corr,

            # Students tab
            "students": students,
            "student_summary": student_summary,
            "student_results": student_results,
            "student_subjects": student_subjects,
            "student_exams": student_exams,
            "selected_student": selected_student,
            "selected_exam": selected_exam,
            "selected_subject_filter": selected_subject_filter,
            "student_subjects_list": student_subjects_list,
            "student_subject_progress_json": student_subject_progress_json,
            "student_exam_trend_json": student_exam_trend_json,

            # Configurable grading context (dynamic legend + badge colours)
            "grading_system": gsys,
            "grading_legend": _legend,
            "grading_rules": (
                list(gsys.rules.order_by("-min_mark")) if gsys
                else None
            ),
        }
    )


# =====================================================
# PDF EXPORT — Analytics Summary (insights report)
# =====================================================
@login_required
@require_perm("can_view_analytics")
def analytics_pdf(request):
    """Export the synthesised analytics as a print-ready PDF summary.

    Respects the same filters as the analytics page: ``term`` (which
    exam term to analyse), ``compare`` (per-exam vs per-term comparison)
    and ``class`` (one class or the whole school). Built from the same
    computations the dashboard uses so the export always matches what
    the school sees on screen.
    """
    import datetime as _dt

    from django.http import HttpResponse
    from django.template.loader import render_to_string
    from xhtml2pdf import pisa

    from .report_exports import _link_callback
    from .utils.school import get_school

    school = get_school(request.user)
    if school is None:
        return HttpResponse("No school linked to your account.", status=403)

    # ---- Recompute the dashboard numbers with the SAME filters ----
    # analytics_dashboard() returns an HttpResponse, so call its data
    # path by re-running the querysets it uses (light duplication, but
    # exact): gender/class/subject averages, term trend, top/bottom
    # students, improvement, and the latest-exam subject rankings.

    gsys = grading.get_active_system(school)
    legend = grading.grading_legend(grading_system=gsys)
    points_map = {item["grade_code"]: item["points"] for item in legend}

    def level(score):
        return grading.calculate_grade(score, grading_system=gsys)["grade_code"]

    results = (
        Result.objects.filter(student__school=school)
        .select_related("student", "student__student_class", "subject",
                        "exam", "exam__term")
    )
    students = Student.objects.filter(school=school).select_related("student_class")

    term_filter = request.GET.get("term") or ""
    compare = request.GET.get("compare") or "exam"
    class_filter = request.GET.get("class") or ""
    exam_filter = (request.GET.get("exam") or "").strip()
    stream_filter = (request.GET.get("stream") or "").strip()

    scope_bits = []
    if class_filter:
        results = results.filter(student__student_class__name=class_filter)
        students = students.filter(student_class__name=class_filter)
        scope_bits.append(f"Class: {class_filter}")
    if term_filter:
        results = results.filter(exam__term__name=term_filter)
        scope_bits.append(f"Term: {term_filter}")
    if exam_filter:
        if exam_filter.isdigit():
            results = results.filter(exam_id=exam_filter)
            exam_obj = Exam.objects.filter(
                id=exam_filter, school=school).first()
            scope_bits.append(f"Exam: {exam_obj.name if exam_obj else exam_filter}")
        else:
            results = results.filter(exam__name=exam_filter)
            scope_bits.append(f"Exam: {exam_filter}")
    if stream_filter:
        results = results.filter(
            student__student_class__stream__name=stream_filter)
        students = students.filter(
            student_class__stream__name=stream_filter)
        scope_bits.append(f"Stream: {stream_filter}")
    scope_bits.append("Compared per exam" if compare != "term" else "Compared per term")

    overall_avg = results.aggregate(a=Avg("marks"))["a"]
    overall_avg = round(overall_avg, 1) if overall_avg is not None else 0
    overall_level = level(overall_avg) if results.exists() else "-"
    n_results = results.count()
    n_students = students.filter(
        id__in=results.values_list("student_id", flat=True).distinct()
    ).count()

    gender_stats = list(
        results.values("student__gender")
        .annotate(avg_score=Avg("marks"))
        .order_by("student__gender")
    )
    gender_rows = [
        {"label": (g["student__gender"] or "Unspecified"),
         "avg": round(g["avg_score"], 1),
         "level": level(g["avg_score"]),
         "n": results.filter(student__gender=g["student__gender"])
                     .values("student").distinct().count()}
        for g in gender_stats
    ]

    class_stats = list(
        results.values("student__student_class__name")
        .annotate(avg_score=Avg("marks"), n=Count("id"))
        .order_by("-avg_score")
    )
    class_rows = [
        {"label": c["student__student_class__name"] or "Unassigned",
         "avg": round(c["avg_score"], 1),
         "level": level(c["avg_score"]),
         "n": c["n"]}
        for c in class_stats
    ]

    subject_stats = list(
        results.values("subject__name")
        .annotate(avg_score=Avg("marks"), n=Count("id"))
        .order_by("-avg_score")
    )
    subject_rows = [
        {"label": s["subject__name"],
         "avg": round(s["avg_score"], 1),
         "level": level(s["avg_score"]),
         "n": s["n"]}
        for s in subject_stats
    ]

    # Term trend (avg per term, respecting class filter)
    trend_rows = []
    term_names = list(
        results.values_list("exam__term__name", flat=True).distinct()
    )
    for term in term_names:
        if not term:
            continue
        t_avg = results.filter(exam__term__name=term).aggregate(
            a=Avg("marks"))["a"]
        if t_avg is not None:
            trend_rows.append({"term": term, "avg": round(t_avg, 1),
                               "level": level(t_avg)})

    # Top / bottom students (ranked by total marks in scope)
    student_rows = []
    for student in students:
        s_qs = results.filter(student=student)
        total = s_qs.aggregate(t=Sum("marks"))["t"]
        avg = s_qs.aggregate(a=Avg("marks"))["a"]
        if total is None:
            continue
        student_rows.append({
            "name": student.name,
            "class": student.student_class.name if student.student_class else "-",
            "total": round(total, 1),
            "avg": round(avg, 1) if avg is not None else 0,
            "level": level(avg) if avg is not None else "-",
        })
    student_rows.sort(key=lambda r: r["total"], reverse=True)
    for i, row in enumerate(student_rows, start=1):
        row["rank"] = i
    top_students = student_rows[:10]
    bottom_students = list(reversed(student_rows[-10:] if len(student_rows) >= 10
                                    else student_rows))
    bottom_students = [r for r in student_rows[-10:]]
    bottom_students.reverse()

    # Insight sentences
    best_class = class_rows[0] if class_rows else None
    weak_class = class_rows[-1] if class_rows else None
    best_subject = subject_rows[0] if subject_rows else None
    weak_subject = subject_rows[-1] if subject_rows else None
    top_student = top_students[0] if top_students else None

    insights = []
    if overall_avg:
        insights.append(
            f"School-wide average is {overall_avg}% "
            f"(grade {overall_level}) across {n_results} results "
            f"from {n_students} students.")
    if best_class and weak_class and best_class["label"] != weak_class["label"]:
        gap = round(best_class["avg"] - weak_class["avg"], 1)
        insights.append(
            f"{best_class['label']} leads with {best_class['avg']}% while "
            f"{weak_class['label']} trails at {weak_class['avg']}% — "
            f"a {gap} point gap to close.")
    if best_subject and weak_subject and best_subject["label"] != weak_subject["label"]:
        insights.append(
            f"Strongest subject: {best_subject['label']} ({best_subject['avg']}%). "
            f"Needs attention: {weak_subject['label']} ({weak_subject['avg']}%).")
    if gender_rows and len(gender_rows) == 2:
        a, b = gender_rows[0], gender_rows[1]
        insights.append(
            f"{a['label']} students average {a['avg']}% vs "
            f"{b['label']} at {b['avg']}%.")
    if top_student:
        insights.append(
            f"Top performer: {top_student['name']} "
            f"({top_student['class']}) with {top_student['total']} marks "
            f"({top_student['avg']}% average).")
    if trend_rows and len(trend_rows) >= 2:
        first, last = trend_rows[0], trend_rows[-1]
        delta = round(last["avg"] - first["avg"], 1)
        direction = "improved" if delta > 0 else (
            "declined" if delta < 0 else "held steady")
        insights.append(
            f"Performance {direction} from {first['avg']}% "
            f"({first['term']}) to {last['avg']}% ({last['term']}).")

    title = f"{school.name} — Analytics Summary"
    subtitle = " · ".join(scope_bits) if scope_bits else ""

    html = render_to_string("results/analytics_pdf.html", {
        "title": title,
        "report_heading": "Analytics Summary",
        "subtitle": subtitle,
        "today": _dt.date.today(),
        "school_name": school.name,
        "school_logo_url": (
            school.logo.url if getattr(school, "logo", None) else ""
        ),
        "watermark": school.name,
        "overall_avg": overall_avg,
        "overall_level": overall_level,
        "overall_n": n_results,
        "overall_students": n_students,
        "insights": insights,
        "gender_rows": gender_rows,
        "class_rows": class_rows,
        "subject_rows": subject_rows,
        "trend_rows": trend_rows,
        "top_students": top_students,
        "bottom_students": bottom_students,
        "grading_legend": legend,
    }, request=request)

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="analytics_summary.pdf"'
    pisa.CreatePDF(html, dest=response, link_callback=_link_callback)
    return response
