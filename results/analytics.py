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
                "subject", "exam", "exam__term"
            )
            print("Student:", student_summary.name) 
            student_results = Result.objects.filter(student=student_summary).select_related( "exam", "exam__term", "subject")

            print("Results:", student_results.count())

            for r in student_results:
                print(r.exam.id, r.exam.name)

        student_exams = (Result.objects.filter(student__school=school).values("exam_id","exam__name","exam__term__name", "exam__year").distinct().order_by("-exam__year","-exam_id"))

        if selected_exam:student_results = student_results.filter(exam_id=selected_exam) 
        student_subjects = list(student_results.values( "subject__name","marks"))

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
        student_results = results.filter(student=student)

        total_marks = student_results.aggregate(total=Sum("marks"))["total"] or 0
        average_marks = student_results.aggregate(avg=Avg("marks"))["avg"] or 0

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
    # 7. SUBJECT IMPROVEMENT ANALYSIS
    # =====================================================

    most_improved_subjects = []
    most_dropped_subjects = []

    subjects = Subject.objects.filter(school=school)

    for subject in subjects:
        comparison_scores = {}

        teachers = ", ".join(subject.teacher_set.values_list("full_name", flat=True)) or "Not Assigned"

        for item in comparison_items:
            if compare == "term":
                subject_results = results.filter(subject=subject, exam__term__name=item)
            else:
                subject_results = results.filter(subject=subject, exam_id=item)

            average = subject_results.aggregate(avg=Avg("marks"))["avg"]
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

        if change > 0:
            most_improved_subjects.append(record)
        elif change < 0:
            most_dropped_subjects.append(record)

    most_improved_subjects = sorted(most_improved_subjects, key=lambda x: x["change"], reverse=True)
    most_dropped_subjects = sorted(most_dropped_subjects, key=lambda x: x["change"])
    for rank, row in enumerate(most_improved_subjects, start=1):
        row["rank"] = rank

    for rank, row in enumerate(most_dropped_subjects, start=1):
        row["rank"] = rank

    most_improved_subjects = most_improved_subjects[:10]
    most_dropped_subjects = most_dropped_subjects[:10]

    # =====================================================
    # 8. SUBJECT RANKINGS
    # =====================================================

    subject_rankings = {}

    latest_exam = results.order_by("-exam__year", "-exam_id").first()

    if latest_exam:
        latest_exam = latest_exam.exam
        subjects = Subject.objects.filter(school=school)

        for subject in subjects:
            rankings = []

            subject_results = Result.objects.filter(
                student__school=school,
                subject=subject,
                exam=latest_exam
            )

            students_ids = subject_results.values_list("student_id", flat=True).distinct()

            for sid in students_ids:
                r = subject_results.filter(student_id=sid).first()
                if r:
                    rankings.append({
                        "student": r.student.name,
                        "class": r.student.student_class.name if r.student.student_class else "-",
                        "marks": r.marks,
                        "level": performance_level(r.marks),
                    })

            rankings.sort(key=lambda x: x["marks"], reverse=True)

            subject_rankings[subject.name] = {
                "top3": rankings[:3],
                "bottom3": rankings[-3:],
            }
    print("Selected Student:", selected_student)
    print("Student Exams:", list(student_exams))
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

        "subject_rankings": subject_rankings,

        "compare": compare,
        "term_filter": term_filter,

        # ================= STUDENT TAB =================
        "students": students,
        "student_summary": student_summary,
        "student_results": student_results,
        "student_subjects": student_subjects,
        "student_exams": student_exams,
        "selected_student": selected_student,
        "selected_exam": selected_exam,
        })


    
