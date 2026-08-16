from django.shortcuts import render
from django.contrib.auth.decorators import login_required

from .models import Student, Result, Attendance
from django.db.models import Avg


@login_required
def analytics_dashboard(request):

    school = request.user.school
    term = request.GET.get("term")

    # ================= BASE QUERY =================
    results = Result.objects.filter(student__school=school)
    attendance = Attendance.objects.filter(student__school=school)
    students = Student.objects.filter(school=school)

    if term:
        results = results.filter(term=term)
        attendance = attendance.filter(term=term)

    # ================= GENDER ANALYTICS =================
    gender_stats = (
        results.values("student__gender")
        .annotate(avg_score=Avg("marks"))
    )

    # ================= CLASS PERFORMANCE =================
    class_stats = (
        results.values("student__student_class__name")
        .annotate(avg_score=Avg("marks"))
        .order_by("-avg_score")
    )

    # ================= STUDENT ANALYTICS =================
    student_analytics = []

    for s in students:

        s_results = results.filter(student=s)
        s_att = attendance.filter(student=s)

        avg_score = s_results.aggregate(avg=Avg("marks"))["avg"] or 0
        att_rate = s_att.aggregate(avg=Avg("status"))["avg"] or 0

        student_analytics.append({
            "student": s,
            "class": s.student_class.name if s.student_class else "-",
            "avg_score": avg_score,
            "attendance": att_rate,
        })

    # ================= RENDER =================
    return render(request, "analytics/analytics_dashboard.html", {
        "gender_stats": gender_stats,
        "class_stats": class_stats,
        "student_analytics": student_analytics,
        "term": term,
    })