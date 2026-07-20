from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Sum

from .models import (
    Student,
    Result,
    Attendance,
    Subject,
    Teacher,
)


# =====================================================
# PERFORMANCE LEVELS
# =====================================================

POINTS_MAP = {
    "BE2": 1,
    "BE1": 2,
    "AE2": 3,
    "AE1": 4,
    "ME2": 5,
    "ME1": 6,
    "EE2": 7,
    "EE1": 8,
}


def performance_level(score):
    if score is None:
        return "-"
    if score >= 90:
        return "EE1"
    elif score >= 75:
        return "EE2"
    elif score >= 58:
        return "ME1"
    elif score >= 41:
        return "ME2"
    elif score >= 31:
        return "AE1"
    elif score >= 21:
        return "AE2"
    elif score >= 11:
        return "BE1"
    return "BE2"


def level_badge_color(level):
    return {
        "EE1": "#15803d", "EE2": "#16a34a",
        "ME1": "#2563eb", "ME2": "#3b82f6",
        "AE1": "#d97706", "AE2": "#f59e0b",
        "BE1": "#dc2626", "BE2": "#991b1b",
    }.get(level, "#6b7280")


@login_required
def analytics_dashboard(request):
    school = request.user.school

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

    attendance = Attendance.objects.filter(student__school=school)
    students = Student.objects.filter(school=school).select_related("student_class")

    # ==========================================
    # STUDENT TAB DATA
    # ==========================================

    selected_student = request.GET.get("student")
    selected_exam = request.GET.get("student_exam")

    student_summary = None
    student_results = Result.objects.none()
    student_subjects = []
    student_exams = []

    if selected_student:
        student_summary = Student.objects.filter(
            id=selected_student, school=school
        ).first()

        if student_summary:
            student_results = Result.objects.filter(student=student_summary).select_related(
                "exam", "exam__term", "subject"
            )

        student_exams = (
            Result.objects.filter(student__school=school)
            .values("exam_id", "exam__name", "exam__term__name", "exam__year")
            .distinct()
            .order_by("-exam__year", "-exam_id")
        )

        if selected_exam:
            student_results = student_results.filter(exam_id=selected_exam)
        student_subjects = list(student_results.values("subject__name", "marks"))

    # ==========================================
    # FILTERS
    # ==========================================

    term_filter = request.GET.get("term")
    compare = request.GET.get("compare", "exam")

    if term_filter:
        results = results.filter(exam__term__name=term_filter)
        attendance = attendance.filter(term=term_filter)

    # ==========================================
    # COMPARISON ITEMS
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
                total_points += POINTS_MAP[level]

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
    # CONTEXT
    # =====================================================

    return render(
        request,
        "analytics/analytics_dashboard.html",
        {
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

            # STUDENT TAB
            "students": students,
            "student_summary": student_summary,
            "student_results": student_results,
            "student_subjects": student_subjects,
            "student_exams": student_exams,
            "selected_student": selected_student,
            "selected_exam": selected_exam,
        }
    )
