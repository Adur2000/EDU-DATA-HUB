from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, logout, authenticate
from .models import User
from django.contrib.auth.forms import PasswordResetForm
from django.contrib import messages
from django.core.mail import send_mail
from django.template.loader import render_to_string
from xhtml2pdf import pisa
from io import BytesIO
import openpyxl
from .models import (
    Student,
    Attendance,
    SchoolClass,
    Teacher,
    Exam,
    Result,
    Subject,
    School,
    Fee,
    AuditLog,
    Election,
    Candidate,
    Vote,
    SchoolSubscription,
    SchoolFeatureAccess,
    FeeStructure,
    FeeItem,
    Invoice)
from collections import Counter
import io
from .forms import ElectionForm
import datetime
from .forms import StudentForm, TeacherForm, ExamForm, ResultForm,UserForm, SchoolFeatureAccessForm
import datetime, json,calendar
from .utils import get_school
from django.db.models import Avg, Sum, Count, F
import json
from django.template.loader import get_template
from .forms import CandidateForm
from django.utils import timezone
from django.db.models import Sum, F, ExpressionWrapper, FloatField
from .forms import FeeForm
from .forms import MessageForm
from .models import Message
from .models import TeacherAttendance
from reportlab.pdfgen import canvas
from datetime import date, datetime, timedelta
from django.utils import timezone
from .models import Message, Notification
from .models import LearningMaterial
from .forms import LearningMaterialForm
from datetime import date
from .decorators import subscription_required
from results.utils.reports import generate_school_report
from .models import Revenue
from django.db.models import Sum
from .models import ActiveSession
from django.contrib.auth import get_user_model
from .models import SchoolControl
from .forms import SchoolForm
from .models import SystemEvent
from collections import defaultdict
from django.db.models.functions import TruncMonth
from django.db.models import Q
from .forms import CustomUserCreationForm
from .forms import EditProfileForm
from django.http import HttpResponse
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
import datetime as dt
from .models import SchoolEvent
from .utils.utils import get_event_color
from django.http import JsonResponse
from reportlab.lib.pagesizes import A4,landscape




def get_school(user):
    if hasattr(user, "schooladmin"):
        return user.schooladmin.school
    if hasattr(user, "teacher"):
        return user.teacher.school
    if hasattr(user, "student"):
        return user.student.school
    return None


# Simple permission helper to avoid undefined name errors.
def has_access(user, module, action):
    """Basic permission check. Adjust as needed."""
    try:
        if user.is_superuser:
            return True
    except Exception:
        pass
    # Fallback: allow access for authenticated users; tighten as required.
    return bool(getattr(user, 'is_authenticated', False))



# ---------------- SUBJECT HEADERS ----------------
SUBJECT_HEADERS = ["ENG", "KIS", "MAT", "INTSCI", "PRETECH", "CRE", "SST"]

# ---------------- PERFORMANCE LEVEL ----------------
POINTS_MAP = {
    "BE2": 1, "BE1": 2,
    "AE2": 3, "AE1": 4,
    "ME2": 5, "ME1": 6,
    "EE2": 7, "EE1": 8,
}

def performance_level(score):
    if 90 <= score <= 99: return "EE1"
    elif 75 <= score <= 89: return "EE2"
    elif 58 <= score <= 74: return "ME1"
    elif 41 <= score <= 57: return "ME2"
    elif 31 <= score <= 40: return "AE1"
    elif 21 <= score <= 30: return "AE2"
    elif 11 <= score <= 20: return "BE1"
    elif 0 <= score <= 10: return "BE2"
    return ""

# ---------------- AUTH ----------------


def login_view(request):

    if request.method == "POST":

        username = request.POST.get("username")
        password = request.POST.get("password")

        user = authenticate(request, username=username, password=password)

        if user is not None:
            login(request, user)

            # =========================
            # SAAS TRIAL AUTO-CREATION
            # =========================
            if hasattr(user, "school") and user.school:

                if not SchoolSubscription.objects.filter(school=user.school).exists():
                    SchoolSubscription.create_trial(user.school)

            # =========================
            # CEO (SUPERUSER)
            # =========================
            if user.is_superuser:
                return redirect("ceo_dashboard")

            # =========================
            # TEACHER
            # =========================
            if hasattr(user, "role") and user.role == "teacher":
                return redirect("teacher_dashboard")

            # =========================
            # SCHOOL ADMIN
            # =========================
            if hasattr(user, "role") and user.role == "admin":
                return redirect("school_dashboard")

            # =========================
            # DEFAULT FALLBACK
            # =========================
            return redirect("dashboard")

        else:
            messages.error(request, "Invalid username or password")

    return render(request, "results/login.html")

def logout_view(request):
    logout(request)
    return redirect("login")
# views.py
def register_view(request):
    if request.method == "POST":
        username = request.POST["username"]
        password = request.POST["password"]
        # create user
        user = User.objects.create_user(username=username, password=password)
        login(request, user)
        return redirect("dashboard")
    return render(request, "results/register.html")


# ---------------- STUDENTS CRUD ----------------
@login_required
def student_list(request):
    # Debug prints to trace what’s happening
    print("Logged in user:", request.user.username)
    print("User school:", request.user.school)

    students = Student.objects.filter(school=request.user.school)
    print("Number of students found:", students.count())

    return render(request, "results/student_list.html", {"students": students})

@login_required
def add_student(request):
    form = StudentForm(request.POST or None)
    if form.is_valid():
        student = form.save(commit=False)
        student.school = request.user.school
        student.save()
        return redirect("student_list")
    return render(request, "results/add_student.html", {"form": form})



@login_required
def edit_student(request, student_id):
    student = get_object_or_404(Student, pk=student_id)

    # 🔵 capture OLD data BEFORE edit
    old_data = {
        "student_id": student.student_id,
        "name": student.name,
        "class": str(student.student_class),
        "dob": str(student.date_of_birth),
        "parent_name": student.parent_name,
        "parent_phone": student.parent_phone,
    }

    form = StudentForm(request.POST or None, instance=student)

    if form.is_valid():
        updated_student = form.save()

        # 🔵 capture NEW data AFTER edit
        new_data = {
            "student_id": updated_student.student_id,
            "name": updated_student.name,
            "class": str(updated_student.student_class),
            "dob": str(updated_student.date_of_birth),
            "parent_name": updated_student.parent_name,
            "parent_phone": updated_student.parent_phone,
        }

        # ✅ PROPER AUDIT LOG
        AuditLog.objects.create(
            user=request.user,
            school=student.school,
            action="Edited student",
            model_name="Student",
            object_id=str(student.id),
            before=old_data,
            after=new_data,
        )

        return redirect("student_list")

    return render(request, "results/edit_student.html", {
        "form": form,
        "student": student
    })
@login_required
def delete_student(request, student_id):
    student = get_object_or_404(Student, pk=student_id)
    if request.method == "POST":
        student.delete()
        return redirect("student_list")
    return render(request, "results/delete_student.html", {"student": student})

# ---------------- TEACHERS CRUD ----------------

@login_required
def teacher_list(request):

    if not hasattr(request.user, "role") or request.user.role != "admin":
        return redirect("home")

    teachers = Teacher.objects.filter(school=request.user.school)

    return render(request, "results/teacher_list.html", {
        "teachers": teachers
    })

@login_required
def add_teacher(request):
    form = TeacherForm(request.POST or None)
    if form.is_valid():
        teacher = form.save(commit=False)
        # attach school automatically from logged-in admin
        teacher.school = request.user.schooladmin.school
        teacher.save()
        form.save_m2m()
        return redirect("teacher_list")
    return render(request, "results/add_teacher.html", {"form": form})

@login_required
def edit_teacher(request, id):
    teacher = get_object_or_404(Teacher, pk=id)
    form = TeacherForm(request.POST or None, instance=teacher)
    if form.is_valid():
        form.save()
        return redirect("teacher_list")
    return render(request, "results/edit_teacher.html", {"form": form, "teacher": teacher})

@login_required
def delete_teacher(request, teacher_id):
    teacher = get_object_or_404(Teacher, pk=teacher_id)
    if request.method == "POST":
        teacher.delete()
        return redirect("teacher_list")
    return render(request, "results/delete_teacher.html", {"teacher": teacher})


# ---------------- EXAMS CRUD ----------------
@login_required
def exam_list(request):

    user = request.user
    school = get_school(user)

    # =========================
    # CEO VIEW (ALL SCHOOLS)
    # =========================
    if user.is_superuser:

        exams = Exam.objects.select_related("school")\
            .all()\
            .order_by("school__name", "-year", "name")

    # =========================
    # SCHOOL ADMIN / TEACHER / STUDENT
    # =========================
    else:

        if school is None:
            exams = Exam.objects.none()
        else:
            exams = Exam.objects.filter(school=school)\
                .select_related("school")\
                .order_by("-year", "name")

    return render(request, "results/exam_list.html", {
        "exams": exams,
    })

@login_required
def add_exam(request):

    school = get_school(request.user)

    if not school:
        return redirect("exam_list")  # safety fallback

    if request.method == "POST":
        form = ExamForm(request.POST)

        if form.is_valid():
            exam = form.save(commit=False)

            # ✅ FORCE SCHOOL (prevents NULL exams forever)
            exam.school = school

            exam.save()
            return redirect("exam_list")

    else:
        form = ExamForm()

    return render(request, "results/add_exam.html", {
        "form": form
    })

@login_required
def edit_exam(request, exam_id):

    school = get_school(request.user)

    exam = get_object_or_404(Exam, pk=exam_id, school=school)

    if request.method == "POST":
        form = ExamForm(request.POST, instance=exam)

        if form.is_valid():
            updated_exam = form.save(commit=False)

            # ✅ ENSURE SCHOOL NEVER CHANGES OR GETS LOST
            updated_exam.school = school

            updated_exam.save()
            return redirect("exam_list")

    else:
        form = ExamForm(instance=exam)

    return render(request, "results/edit_exam.html", {
        "form": form,
        "exam": exam
    })


@login_required
def delete_exam(request, exam_id):

    school = get_school(request.user)

    exam = get_object_or_404(Exam, pk=exam_id, school=school)

    if request.method == "POST":
        exam.delete()
        return redirect("exam_list")

    return render(request, "results/delete_exam.html", {
        "exam": exam
    })

# ---------------- RESULTS CRUD ----------------

@login_required
def result_list(request):
    school = get_school(request.user)

    # Base queryset (only this school)
    results = Result.objects.filter(student__school=school)

    # Filters
    student_id = request.GET.get("student_id")
    exam_id = request.GET.get("exam_id")

    if student_id:
        results = results.filter(student_id=student_id)

    if exam_id:
        results = results.filter(exam_id=exam_id)

    # Dropdown data
    students = Student.objects.filter(school=school).order_by("name")

    # FIX: Exam must come through Result relation
    exams = Exam.objects.filter(result__student__school=school).distinct()

    context = {
        "results": results,
        "students": students,
        "exams": exams,
    }

    return render(request, "results/result_list.html", context)

    
@login_required
def add_result(request):
    form = ResultForm(request.POST or None)
    if form.is_valid():
        result = form.save(commit=False)
        result.student.school = request.user.school
        result.save()
        return redirect("result_list")
    return render(request, "results/add_result.html", {"form": form})

@login_required
def edit_result(request, result_id):
    result = get_object_or_404(Result, pk=result_id)
    form = ResultForm(request.POST or None, instance=result)
    if form.is_valid():
        form.save()
        return redirect("result_list")
    return render(request, "results/edit_result.html", {"form": form, "result": result})

@login_required
def delete_result(request, result_id):
    result = get_object_or_404(Result, pk=result_id)
    if request.method == "POST":
        result.delete()
        return redirect("result_list")
    return render(request, "results/delete_result.html", {"result": result})

def _calculate_exam_trends(student):
    """Helper function to calculate exam trend data."""
    exam_labels, exam_points = [], []
    if student:
        exams = Exam.objects.filter(result__student=student).order_by("year").distinct()
        for ex in exams:
            results = Result.objects.filter(student=student, exam=ex)
            total_points = sum(POINTS_MAP.get(performance_level(r.marks), 0) for r in results)
            exam_labels.append(ex.name)
            exam_points.append(total_points)
    return exam_labels, exam_points

def _calculate_comparison_data(current_results, previous_results):
    """Helper function to calculate current vs previous exam data."""
    subject_labels = [r.subject.name for r in current_results]
    current_marks = [r.marks for r in current_results]
    previous_marks = [
        next((pr.marks for pr in previous_results if pr.subject == r.subject), 0)
        for r in current_results
    ]
    return subject_labels, current_marks, previous_marks
@login_required
def student_report(request):

    import json

    class_id = request.GET.get("class_id")
    student_id = request.GET.get("student_id")
    exam_id = request.GET.get("exam_id")

    queryset = Result.objects.select_related(
        "exam",
        "subject",
        "student"
    )

    # ================= FILTERS =================
    if class_id:
        queryset = queryset.filter(student__student_class_id=class_id)

    if student_id:
        queryset = queryset.filter(student__id=student_id)

    if exam_id:
        queryset = queryset.filter(exam_id=exam_id)

    # ================= SUBJECT STATS =================
    subject_stats = queryset.values(
        "subject__name"
    ).annotate(
        avg_marks=Avg("marks")
    )

    # ================= GET STUDENT + EXAM =================
    student = get_object_or_404(Student, pk=student_id) if student_id else None
    exam = get_object_or_404(Exam, pk=exam_id) if exam_id else None

    # =====================================================
    # TREND DATA
    # =====================================================
    exam_labels = []
    exam_points = []

    if student:

        exams = Exam.objects.filter(
            id__in=Result.objects.filter(
                student=student
            ).values_list("exam_id", flat=True)
        ).order_by("year", "id").distinct()

        for ex in exams:

            results = Result.objects.filter(
                student=student,
                exam=ex
            )

            total_points = sum(
                POINTS_MAP.get(
                    performance_level(r.marks),
                    0
                ) for r in results
            )

            exam_labels.append(ex.name)
            exam_points.append(total_points)

    else:
        exams = Exam.objects.none()

    # =====================================================
    # LATEST VS PREVIOUS EXAM
    # =====================================================
    subject_labels = []
    current_marks = []
    previous_marks = []

    latest_exam = exams.last() if exams.exists() else None

    previous_exam = (
        exams.exclude(pk=latest_exam.pk).last()
        if latest_exam else None
    )

    current_results = Result.objects.filter(
        student=student,
        exam=latest_exam
    ) if (student and latest_exam) else []

    previous_results = Result.objects.filter(
        student=student,
        exam=previous_exam
    ) if (student and previous_exam) else []

    for r in current_results:

        subject_labels.append(r.subject.name)

        current_marks.append(float(r.marks))

        match = next(
            (
                float(pr.marks)
                for pr in previous_results
                if pr.subject == r.subject
            ),
            0
        )

        previous_marks.append(match)

    # fallback zeros
    if not previous_results and current_marks:
        previous_marks = [0 for _ in current_marks]

    # =====================================================
    # PERFORMANCE LEVELS
    # =====================================================
    for r in queryset:
        r.pl = performance_level(r.marks)

    for r in current_results:
        r.pl = performance_level(r.marks)

    for r in previous_results:
        r.pl = performance_level(r.marks)

    # =====================================================
    # TOTAL POINTS
    # =====================================================
    total_points = sum(
        POINTS_MAP.get(r.pl, 0)
        for r in current_results
    )

    overall_pl = (
        performance_level(
            total_points // len(current_results)
        )
        if current_results else ""
    )

    # =====================================================
    # RENDER
    # =====================================================
    return render(request, "results/student_report.html", {

        "results": queryset,

        "classes": SchoolClass.objects.all(),

        "students": Student.objects.all(),

        "exams": Exam.objects.all(),

        "subjects": Subject.objects.all(),

        "class_id": class_id,

        "student_id": student_id,

        "exam_id": exam_id,

        "subject_stats": subject_stats,

        "student": student,

        "exam": exam,

        "total_points": total_points,

        "overall_pl": overall_pl,

        # ================= CHART DATA =================
        "exam_labels": json.dumps(exam_labels),

        "exam_points": json.dumps(exam_points),

        "subject_labels": json.dumps(subject_labels),

        "current_marks": json.dumps(current_marks),

        "previous_marks": json.dumps(previous_marks),

    })
@login_required
@subscription_required
def dashboard(request):

    user = request.user

    # =========================
    # CEO DASHBOARD
    # =========================
    if user.is_superuser:

        schools = School.objects.all()
        subscriptions = SchoolSubscription.objects.all()

        active_subscriptions = subscriptions.filter(is_active=True).count()
        expired_subscriptions = subscriptions.filter(is_active=False).count()

        total_revenue = Revenue.objects.aggregate(
            total=Sum("amount")
        )["total"] or 0

        total_students = Student.objects.count()
        total_teachers = Teacher.objects.count()
        total_results = Result.objects.count()
        total_materials = LearningMaterial.objects.count()

        fee_data = Student.objects.aggregate(
            due=Sum("fee_due"),
            paid=Sum("fee_paid")
        )

        total_fees = fee_data["due"] or 0
        collected_fees = fee_data["paid"] or 0
        pending_fees = total_fees - collected_fees

        # =========================
        # ACTIVE / INACTIVE SCHOOLS
        # =========================
        active_schools = subscriptions.filter(is_active=True).values("school").distinct().count()
        inactive_schools = schools.count() - active_schools

        # =========================
        # STUDENT TREND (REAL FIX)
        # =========================
        student_trend = (
            Student.objects
            .annotate(month=TruncMonth("created_at"))
            .values("month")
            .annotate(total=Count("id"))
            .order_by("month")
        )

        student_months = [x["month"].strftime("%b %Y") for x in student_trend]
        student_counts = [x["total"] for x in student_trend]

        # =========================
        # REVENUE TREND (REAL FIX)
        # =========================
        revenue_trend = (
            Revenue.objects
            .annotate(month=TruncMonth("created_at"))
            .values("month")
            .annotate(total=Sum("amount"))
            .order_by("month")
        )

        revenue_months = [x["month"].strftime("%b %Y") for x in revenue_trend]
        revenue_values = [float(x["total"] or 0) for x in revenue_trend]

        # =========================
        # SCHOOL DATA
        # =========================
        school_data = []

        for school in schools:

            students = Student.objects.filter(school=school)
            teachers = Teacher.objects.filter(school=school)
            results = Result.objects.filter(student__school=school)
            attendance = Attendance.objects.filter(student__school=school)

            sub = SchoolSubscription.objects.filter(school=school).first()

            fee_summary = students.aggregate(
                due=Sum("fee_due"),
                paid=Sum("fee_paid")
            )

            school_data.append({
                "school": school,
                "students": students.count(),
                "teachers": teachers.count(),
                "results": results.count(),
                "present": attendance.filter(status="Present").count(),
                "absent": attendance.filter(status="Absent").count(),
                "pass": results.filter(marks__gte=50).count(),
                "fail": results.filter(marks__lt=50).count(),
                "collected_fees": fee_summary["paid"] or 0,
                "pending_fees": (fee_summary["due"] or 0) - (fee_summary["paid"] or 0),
                "subscription": sub,
                "is_active": sub.is_active if sub else False,
                "days_left": sub.days_left() if sub else 0,
                "plan_type": sub.plan_type if sub else "None",
            })

        # =========================
        # AUDIT LOGS
        # =========================
        audit_logs = AuditLog.objects.order_by("-timestamp")[:15]

        # =========================
        # ACTIVE USERS
        # =========================
        sessions = Session.objects.filter(expire_date__gte=timezone.now())

        user_ids = [
            s.get_decoded().get("_auth_user_id")
            for s in sessions
            if s.get_decoded().get("_auth_user_id")
        ]

        User = get_user_model()
        active_users = User.objects.filter(id__in=user_ids).count()

        return render(request, "results/ceo_dashboard.html", {

            "total_schools": schools.count(),
            "total_students": total_students,
            "total_teachers": total_teachers,
            "total_results": total_results,
            "total_materials": total_materials,

            "total_fees": total_fees,
            "collected_fees": collected_fees,
            "pending_fees": pending_fees,

            "active_subscriptions": active_subscriptions,
            "expired_subscriptions": expired_subscriptions,
            "total_revenue": total_revenue,
            "active_users": active_users,

            "active_schools": active_schools,
            "inactive_schools": inactive_schools,

            "subscriptions": subscriptions,
            "school_data": school_data,
            "audit_logs": audit_logs,

            "student_months_json": json.dumps(student_months),
            "student_counts_json": json.dumps(student_counts),

            "revenue_months_json": json.dumps(revenue_months),
            "revenue_values_json": json.dumps(revenue_values),

            "growth_rate": 12.5,
            "churn_risk": "Medium",
        }
    )

    # =========================
    # SCHOOL ADMIN
    # =========================
    elif hasattr(request.user, "role") and request.user.role == "admin":

        school = request.user.school

        teachers = Teacher.objects.filter(school=school)
        students = Student.objects.filter(school=school)
        exams = Exam.objects.all()
        results = Result.objects.filter(student__school=school)

        teacher_records = TeacherAttendance.objects.all().order_by("-date")

        # -------------------------
        # Analytics filters
        # -------------------------
        analytics_by_class = request.GET.get("analytics_by_class")
        analytics_by_subject = request.GET.get("analytics_by_subject")

        if analytics_by_class:
            results = results.filter(student__student_class_id=analytics_by_class)

        if analytics_by_subject:
            results = results.filter(subject_id=analytics_by_subject)

        subject_stats = results.values("subject__name").annotate(avg_marks=Avg("marks"))

        # -------------------------
        # Attendance
        # -------------------------
        today = date.today()
        start_of_week = today - timedelta(days=today.weekday())
        week_days = [start_of_week + timedelta(days=i) for i in range(5)]
        week_days_display = week_days
        attendance_qs = Attendance.objects.filter(student__school=school)

        if analytics_by_class:
            attendance_qs = attendance_qs.filter(student__student_class_id=analytics_by_class)

        if analytics_by_subject:
            attendance_qs = attendance_qs.filter(subject_id=analytics_by_subject)

        total_students = students.count()

        present_today = attendance_qs.filter(date=today, status__iexact="Present").count()
        absent_today = attendance_qs.filter(date=today, status__iexact="Absent").count()

        weekly_present = attendance_qs.filter(date__in=week_days, status__iexact="Present").count()
        weekly_absent = attendance_qs.filter(date__in=week_days, status__iexact="Absent").count()

        present_percentage = (present_today / total_students * 100) if total_students else 0
        absent_percentage = (absent_today / total_students * 100) if total_students else 0

        # Attendance lookup
        attendance_lookup = {}
        for student in students:
            records = attendance_qs.filter(student=student, date__in=week_days)
            attendance_lookup[student.id] = {
                rec.date.strftime("%Y-%m-%d"): rec.status for rec in records
            }

        week_days_str = [d.strftime("%Y-%m-%d") for d in week_days]
        week_days_lookup = [d.strftime("%Y-%m-%d") for d in week_days]

        # -------------------------
        # Subject Performance
        # -------------------------
        subject_performance = results.values("subject__name").annotate(avg_marks=Avg("marks"))
        subject_labels = [s["subject__name"] for s in subject_performance]
        subject_scores = [s["avg_marks"] for s in subject_performance]

        # -------------------------
        # Exam Performance
        # -------------------------
        exam_performance = results.values("exam__name", "exam__year").annotate(avg_marks=Avg("marks"))
        exam_labels = [e["exam__name"] for e in exam_performance]
        exam_scores = [e["avg_marks"] for e in exam_performance]

        # -------------------------
        # Pass / Fail
        # -------------------------
        pass_count = results.filter(marks__gte=50).count()
        fail_count = results.filter(marks__lt=50).count()

        # -------------------------
        # Top / Weak Students
        # -------------------------
        top_students = results.values("student__name").annotate(avg_marks=Avg("marks")).order_by("-avg_marks")[:10]
        weak_students = results.values("student__name").annotate(avg_marks=Avg("marks")).order_by("avg_marks")[:10]

        top_labels = [s["student__name"] for s in top_students]
        top_scores = [s["avg_marks"] for s in top_students]

        weak_labels = [s["student__name"] for s in weak_students]
        weak_scores = [s["avg_marks"] for s in weak_students]

        # -------------------------
        # Fees
        # -------------------------
        total_fees = students.aggregate(total=Sum("fee_due"))["total"] or 0
        collected_fees = students.aggregate(collected=Sum("fee_paid"))["collected"] or 0
        pending_fees = total_fees - collected_fees

        fee_trend = Fee.objects.filter(student__school=school).values("date_paid__month").annotate(
            collected=Sum("amount")
        )

        fee_months = [
            calendar.month_name[f["date_paid__month"]] if f["date_paid__month"] else "Unknown"
            for f in fee_trend
        ]

        fee_collected_per_month = [float(f["collected"] or 0) for f in fee_trend]

        class_fee_stats = students.values("student_class__name").annotate(
            total_due=Sum("fee_due"),
            total_paid=Sum("fee_paid")
        )

        for c in class_fee_stats:
            c["pending"] = (c["total_due"] or 0) - (c["total_paid"] or 0)

        class_labels = [c["student_class__name"] for c in class_fee_stats]
        class_paid = [float(c["total_paid"] or 0) for c in class_fee_stats]
        class_due = [float(c["pending"] or 0) for c in class_fee_stats]

        defaulters = Student.objects.filter(fee_due__gt=F("fee_paid"))

        fee_records = Fee.objects.filter(student__school=school).order_by("-date_paid")
        exam_results = Result.objects.filter(student__school=school).order_by("-exam_date")

        audit_logs = AuditLog.objects.filter(user__school=school).order_by("-timestamp")[:10]

        # -------------------------
        # Performance Levels
        # -------------------------
        for r in results:
            r.pl = performance_level(r.marks)
            r.points = POINTS_MAP.get(r.pl, 0)

        student_points = {}
        for r in results:
            sid = r.student.id
            student_points[sid] = student_points.get(sid, 0) + r.points

        def total_performance_level(total_points):
            if total_points >= 90: return "EE1"
            elif total_points >= 75: return "EE2"
            elif total_points >= 58: return "ME1"
            elif total_points >= 41: return "ME2"
            elif total_points >= 31: return "AE1"
            elif total_points >= 21: return "AE2"
            elif total_points >= 11: return "BE1"
            return "BE2"
 
# ---------------- AUTH ----------------

        student_final_pl = {
            sid: total_performance_level(points)
            for sid, points in student_points.items()
        }

        pl_counts = Counter(student_final_pl.values())
        pl_counts_items = sorted(pl_counts.items(), key=lambda x: x[1], reverse=True)

        return render(request, "results/school_admin_dashboard.html", {
            "teachers": teachers,
            "students": students,
            "exams": exams,
            "results": results,
            "classes": SchoolClass.objects.all(),
            "subjects": Subject.objects.all(),
            "analytics_by_class": analytics_by_class,
            "analytics_by_subject": analytics_by_subject,
            "subject_stats": subject_stats,
            "week_days": week_days_str,
            "week_days_display": week_days_display,
            "week_days_lookup": week_days_lookup,
            "total_students": total_students,
            "present_today": present_today,
            "absent_today": absent_today,
            "weekly_present": weekly_present,
            "weekly_absent": weekly_absent,
            "present_percentage": present_percentage,
            "absent_percentage": absent_percentage,
            "subject_labels_json": json.dumps(subject_labels),
            "subject_scores_json": json.dumps(subject_scores),
            "exam_labels_json": json.dumps(exam_labels),
            "exam_scores_json": json.dumps(exam_scores),
            "pl_counts_items": pl_counts_items,
            "pl_counts_json": json.dumps(pl_counts),
            "top_labels_json": json.dumps(top_labels),
            "top_scores_json": json.dumps(top_scores),
            "weak_labels_json": json.dumps(weak_labels),
            "weak_scores_json": json.dumps(weak_scores),
            "total_fees": total_fees,
            "collected_fees": collected_fees,
            "pending_fees": pending_fees,
            "fee_months_json": json.dumps(fee_months),
            "fee_collected_per_month_json": json.dumps(fee_collected_per_month),
            "class_labels_json": json.dumps(class_labels),
            "class_paid_json": json.dumps(class_paid),
            "class_due_json": json.dumps(class_due),
            "defaulters": defaulters,
            "fee_records": fee_records,
            "class_fee_stats": class_fee_stats,
            "exam_results": exam_results,
            "teacher_records": teacher_records,
            "audit_logs": audit_logs,
            "attendance_lookup": attendance_lookup,
        })

    # =========================
    # TEACHER
    # =========================
    elif hasattr(request.user, "role") and request.user.role == "teacher":

        teacher = Teacher.objects.get(email=request.user.email, school=request.user.school)

        students = Student.objects.filter(school=teacher.school)
        exams = Exam.objects.filter(school=teacher.school) if hasattr(Exam, "school") else Exam.objects.all()
        results = Result.objects.filter(student__in=students)

        subject_stats = results.values("subject__name").annotate(avg_marks=Avg("marks"))

        today = date.today()

        present_count = Attendance.objects.filter(
            student__in=students, date=today, status="Present"
        ).count()

        absent_count = Attendance.objects.filter(
            student__in=students, date=today, status="Absent"
        ).count()

        return render(request, "results/teacher_dashboard.html", {
            "teacher": teacher,
            "students": students,
            "exams": exams,
            "results": results,
            "subject_stats": subject_stats,
            "total_students": students.count(),
            "present_count": present_count,
            "absent_count": absent_count,
        })

    # =========================
    # FALLBACK
    # =========================
    return redirect("home")



@login_required
def mark_attendance(request):
    school = request.user.school
    classes = SchoolClass.objects.filter(school=school)

    class_id = request.GET.get("class_id") or request.POST.get("class_id")
    selected_class = None
    students = []

    if class_id:
        selected_class = get_object_or_404(SchoolClass, id=class_id, school=school)
        students = Student.objects.filter(student_class=selected_class)

    # ✅ Correct usage of date and timedelta
    today = date.today()
    start_of_week = today - timedelta(days=today.weekday())
    week_days = [start_of_week + timedelta(days=i) for i in range(5)]

    if request.method == "POST" and selected_class:
        for student in students:
            status = request.POST.get(f"status_{student.id}")
            if status:
                normalized_status = "Present" if status.lower() == "present" else "Absent"
                Attendance.objects.update_or_create(
                    student=student,
                    date=today,
                    defaults={
                        "status": normalized_status,
                        "updated_by": request.user   # ✅ track who updated
                    }
                )
        messages.success(request, "Attendance updated successfully.")

        if request.user.role == "teacher":
            return redirect("teacher_dashboard")
        elif request.user.role == "admin":
            return redirect("dashboard")
        return redirect("home")

    # Build weekly attendance lookup
    attendance_lookup = {}
    for student in students:
        records = Attendance.objects.filter(student=student, date__in=week_days)
        student_attendance = {rec.date: rec.status for rec in records}
        attendance_lookup[student.id] = student_attendance

    return render(request, "results/mark_attendance.html", {
        "classes": classes,
        "selected_class": class_id,
        "students": students,
        "week_days": week_days,
        "attendance_lookup": attendance_lookup,
    })




@login_required
def upload_marks(request):
    if request.method == "POST":
        file = request.FILES.get("marks_file")
        if not file:
            messages.error(request, "No file selected.")
            return redirect("upload_marks")

        wb = openpyxl.load_workbook(file)
        ws = wb.active

        headers = [str(cell.value).strip() if cell.value else "" for cell in ws[1]]
        normalized_headers = [h.strip().upper() for h in headers]

        # Flexible header check
        if normalized_headers[0:2] != ["S/NO", "NAME"]:
            messages.error(request, "Excel must start with S/No and Name columns.")
            return redirect("upload_marks")

        subject_headers = headers[2:]
        exam = Exam.objects.last()

        saved_count = 0
        unknown_students = []
        invalid_subjects = set()
        processed = []

        for row in ws.iter_rows(min_row=2, values_only=True):
            sno, name, *marks = row
            if not name:
                continue

            # Normalize student name
            normalized_name = str(name).replace("_", " ").strip()
            student = Student.objects.filter(name__iexact=normalized_name).first()
            if not student:
                student = Student.objects.filter(name__icontains=normalized_name).first()
            if not student:
                unknown_students.append(normalized_name)
                continue

            total_marks = 0
            total_points = 0
            subject_results = []

            for subj_name, mark in zip(subject_headers, marks):
                if not subj_name:
                    continue

                normalized_subject = str(subj_name).strip()
                subject = Subject.objects.filter(name__iexact=normalized_subject).first()
                if not subject:
                    invalid_subjects.add(normalized_subject)
                    continue

                try:
                    mark_val = float(mark) if mark not in (None, "") else 0.0
                except Exception:
                    mark_val = 0.0

                # ✅ Ensure exam_date and school are always set
                Result.objects.update_or_create(
                    student=student,
                    subject=subject,
                    exam=exam,
                    defaults={
                        "marks": mark_val,
                        "exam_date": getattr(exam, "date", timezone.now().date()),
                        "school": getattr(student, "school", None) or getattr(request.user, "school", None)
                    }
                )
                saved_count += 1

                pl = performance_level(mark_val)
                points = POINTS_MAP.get(pl, 0)
                total_marks += mark_val
                total_points += points
                subject_results.append({"subject": normalized_subject, "mark": mark_val, "pl": pl})

            grand_pl = performance_level(total_points // len(subject_results)) if subject_results else ""

            processed.append({
                "student": normalized_name,
                "subjects": subject_results,
                "total_marks": total_marks,
                "total_points": total_points,
                "grand_pl": grand_pl,
            })

        # Feedback messages
        if saved_count > 0:
            messages.success(request, f"Uploaded {saved_count} results for {len(processed)} students.")
        else:
            messages.error(request, "No marks were saved. Please check student names and mark values.")

        if unknown_students:
            messages.warning(request, f"Unknown students skipped: {', '.join(unknown_students)}")
        if invalid_subjects:
            messages.warning(request, f"Invalid subject headers: {', '.join(invalid_subjects)}")

        return render(request, "results/upload_summary.html", {
            "results": processed,
            "subject_headers": subject_headers
        })

    subjects = Subject.objects.values_list("name", flat=True)
    return render(request, "results/upload_marks.html", {"subjects": subjects})



@login_required
def teacher_dashboard(request):
    if request.user.role == "teacher":
        teacher = get_object_or_404(Teacher, email=request.user.email)
        students = Student.objects.filter(school=teacher.school)
        exams = Exam.objects.filter(school=teacher.school)
        results = Result.objects.filter(student__school=teacher.school)

        return render(request, "results/teacher_dashboard.html", {
            "teacher": teacher,
            "students": students,
            "exams": exams,
            "results": results,
        })

    elif request.user.role == "admin":
        teachers = Teacher.objects.filter(school=request.user.school)
        return render(request, "results/admin_teacher_dashboard.html", {
            "teachers": teachers
        })



@login_required
def add_result_admin(request):
    form = ResultForm(request.POST or None)
    if form.is_valid():
        result = form.save(commit=False)
        result.student.school = request.user.school
        result.save()
        return redirect("result_list")
    return render(request, "results/add_result.html", {"form": form})



@login_required
def export_results_excel(request):
    if request.method == "POST":
        exam_id = request.POST.get("exam")
        exam = get_object_or_404(Exam, id=exam_id)
        school = get_object_or_404(School, id=request.user.school.id)
        queryset = Result.objects.filter(exam=exam, student__school=school)

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Results"

        # Title row
        ws.merge_cells('A1:H1')
        ws['A1'] = f"{school.name} - {exam.name} RESULTS"

        # Dynamically fetch subjects from DB
        subjects = list(Subject.objects.values_list("name", flat=True))

        # Header row
        headers = ["S/No", "Name"]
        for subj in subjects:
            headers.append(subj)
            headers.append(f"PL_{subj}")
        headers.extend(["Total Marks", "Total Points", "Grand PL"])
        ws.append(headers)

        # Student rows
        students = Student.objects.filter(school=school)
        for idx, student in enumerate(students, start=1):
            row = [idx, student.name]
            total_marks = 0
            total_points = 0

            for subj in subjects:
                res = queryset.filter(student=student, subject__name__iexact=subj).first()
                if res:
                    marks = res.marks
                    pl = performance_level(marks)
                else:
                    marks = 0
                    pl = ""
                row.append(marks)
                row.append(pl)
                total_marks += marks
                total_points += POINTS_MAP.get(pl, 0)

            grand_pl = performance_level(total_points // len(subjects)) if subjects else ""
            row.extend([total_marks, total_points, grand_pl])
            ws.append(row)

        output = BytesIO()
        wb.save(output)
        output.seek(0)

        response = HttpResponse(
            output.read(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = f'attachment; filename={exam.name}_results.xlsx'
        return response

@login_required
def update_teacher_permissions(request, teacher_id):
    teacher = get_object_or_404(Teacher, pk=teacher_id, school=request.user.school)

    if request.method == "POST":
        # Example: toggle is_staff or assign roles
        teacher.user.is_staff = request.POST.get("is_staff") == "on"
        teacher.user.save()
        messages.success(request, f"Permissions updated for {teacher.name}.")
        return redirect("teacher_list")

    return render(request, "results/update_teacher_permissions.html", {"teacher": teacher})
@login_required
def export_selection_page(request):
    exams = Exam.objects.all()
    return render(request, "results/export_selection.html", {"exams": exams})
@login_required
def export_results_pdf(request):
    exam_id = request.POST.get("exam") or request.GET.get("exam")
    if not exam_id:
        return redirect("export_selection_page")

    exam = get_object_or_404(Exam, id=exam_id)
    school = get_object_or_404(School, id=request.user.school.id)
    queryset = Result.objects.filter(exam=exam, student__school=school)

    rows = []
    students = Student.objects.filter(school=school)

    for idx, student in enumerate(students, start=1):
        subject_data = []
        total_marks = 0
        total_points = 0

        for subj in SUBJECT_HEADERS:
            res = queryset.filter(student=student, subject__name=subj).first()
            if res:
                marks = res.marks
                pl = performance_level(marks)
            else:
                marks = 0
                pl = ""
            subject_data.append({"subject": subj, "marks": marks, "pl": pl})
            total_marks += marks
            total_points += POINTS_MAP.get(pl, 0)

        grand_pl = performance_level(total_marks // len(SUBJECT_HEADERS)) if SUBJECT_HEADERS else ""

        rows.append({
            "sno": idx,
            "student": student.name,
            "subjects": subject_data,
            "total_marks": total_marks,
            "total_points": total_points,
            "grand_pl": grand_pl,
        })

    html = render_to_string("results/pdf_template.html", {
        "exam": exam,
        "school": school,
        "rows": rows,
    })

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename={exam.name}_results.pdf'
    pisa_status = pisa.CreatePDF(html, dest=response)

    if pisa_status.err:
        return HttpResponse("PDF export failed", content_type="text/plain")
    return response



@login_required
def school_admin_dashboard(request):
    school = request.user.school
    students = Student.objects.filter(school=school)

    # Include exams linked to this school
    exams = Exam.objects.filter(school=school)

    # Build weekdays (Monday–Friday of current week)
    today = datetime.date.today()
    start_of_week = today - datetime.timedelta(days=today.weekday())  # Monday
    week_days = [start_of_week + datetime.timedelta(days=i) for i in range(5)]

    # Build attendance lookup for weekly overview
    attendance_lookup = {}
    for student in students:
        records = Attendance.objects.filter(student=student, date__in=week_days)
        student_attendance = {rec.date: rec.status for rec in records}
        attendance_lookup[student.id] = student_attendance

    return render(request, "results/school_admin_dashboard.html", {
        "students": students,
        "exams": exams,  # <-- now available in template
        "week_days": week_days,
        "attendance_lookup": attendance_lookup,
    })

@login_required
def bulk_update_teacher_permissions(request):
    if request.method == "POST":
        for teacher in Teacher.objects.filter(school=request.user.school):
            perm = teacher.teacherpermission

            # Core permissions
            perm.can_upload_marks = f"upload_{teacher.id}" in request.POST
            perm.can_view_results = f"results_{teacher.id}" in request.POST
            perm.can_manage_students = f"students_{teacher.id}" in request.POST
            perm.can_manage_exams = f"exams_{teacher.id}" in request.POST
            perm.can_view_analytics = f"analytics_{teacher.id}" in request.POST
            perm.can_mark_attendance = f"attendance_{teacher.id}" in request.POST

            # Extended permissions
            perm.can_view_fee_records = f"fee_records_{teacher.id}" in request.POST
            perm.can_view_exam_results = f"exam_results_{teacher.id}" in request.POST
            perm.can_view_teacher_records = f"teacher_records_{teacher.id}" in request.POST
            perm.can_view_attendance_records = f"attendance_records_{teacher.id}" in request.POST
            perm.can_manage_elections = f"elections_{teacher.id}" in request.POST
            perm.can_upload_summary = f"upload_summary_{teacher.id}" in request.POST
            perm.can_add_fee_payment = f"add_fee_payment_{teacher.id}" in request.POST

            # NEW permissions (aligned with your template)
            perm.can_log_attendance = f"log_attendance_{teacher.id}" in request.POST
            perm.can_apply_off_duty = f"off_duty_{teacher.id}" in request.POST

            perm.save()

        messages.success(request, "Permissions updated for all teachers.")
        return redirect("school_admin_dashboard")

from django.db.models import F

@login_required
def fee_report(request):
    if request.user.role == "ceo" or request.user.is_superuser:
        students = Student.objects.select_related("school").all().order_by("name")
    else:
        students = Student.objects.filter(school=request.user.school).order_by("name")

    # Filters
    student_id = request.GET.get("student_id", "")
    student_name = request.GET.get("student_name", "")
    school_id = request.GET.get("school_id", "")

    if student_id:
        students = students.filter(student_id__icontains=student_id)
    if student_name:
        students = students.filter(name__icontains=student_name)
    if school_id:
        students = students.filter(school_id=school_id)

    for s in students:
        s.pending = s.fee_due - s.fee_paid

    context = {
        "students": students,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        "schools": School.objects.all(),
    }
    return render(request, "results/fee_report.html", context)




@login_required
def exam_history(request):
    if request.user.role == "ceo" or request.user.is_superuser:
        exam_results = Result.objects.select_related(
            "student", "exam", "subject", "student__school"
        ).all().order_by("-exam_date")
    else:
        exam_results = Result.objects.filter(
            student__school=request.user.school
        ).select_related("student", "exam", "subject").order_by("-exam_date")

    # Filters
    student_name = request.GET.get("student_name", "")
    class_id = request.GET.get("class_id", "")
    exam_name = request.GET.get("exam_name", "")
    school_id = request.GET.get("school_id", "")

    if student_name:
        exam_results = exam_results.filter(student__name__icontains=student_name)
    if class_id:
        exam_results = exam_results.filter(student__student_class_id=class_id)
    if exam_name:
        exam_results = exam_results.filter(exam__name__icontains=exam_name)
    if school_id:
        exam_results = exam_results.filter(student__school_id=school_id)

    context = {
        "exam_results": exam_results,
        "student_name": student_name,
        "class_id": class_id,
        "exam_name": exam_name,
        "school_id": school_id,
        "schools": School.objects.all(),
    }
    return render(request, "results/exam_history.html", context)



@login_required
def teacher_history(request):
    # CEO or superuser sees all schools
    if request.user.role == "ceo" or request.user.is_superuser:
        teacher_records = Teacher.objects.select_related("school").all().order_by("full_name")
    else:
        teacher_records = Teacher.objects.filter(school=request.user.school).order_by("full_name")

    # Filters
    teacher_name = request.GET.get("teacher_name", "")
    school_id = request.GET.get("school_id", "")

    if teacher_name:
        teacher_records = teacher_records.filter(full_name__icontains=teacher_name)
    if school_id:
        teacher_records = teacher_records.filter(school_id=school_id)

    context = {
        "teacher_records": teacher_records,
        "teacher_name": teacher_name,
        "school_id": school_id,
        "schools": School.objects.all(),
    }
    return render(request, "results/teacher_history.html", context)

@login_required
def attendance_list(request):
    # CEO or superuser sees all schools
    if request.user.role == "ceo" or request.user.is_superuser:
        records = Attendance.objects.select_related("student__school").all().order_by("-date")
    else:
        records = Attendance.objects.filter(student__school=request.user.school).order_by("-date")

    # Filters
    student_id = request.GET.get("student_id", "")
    student_name = request.GET.get("student_name", "")
    school_id = request.GET.get("school_id", "")

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)

    context = {
        "records": records,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        "schools": School.objects.all(),
    }
    return render(request, "results/attendance_list.html", context)


def fee_defaulters_pdf(request):
    # Base queryset: students who owe fees
    defaulters = Student.objects.filter(fee_due__gt=F("fee_paid"))

    # Apply filters from GET params
    class_id = request.GET.get("class_id")
    student_id = request.GET.get("student_id")

    if class_id:
        defaulters = defaulters.filter(student_class_id=class_id)
    if student_id:
        defaulters = defaulters.filter(id=student_id)

    # Compute pending fees
    for s in defaulters:
        s.pending = s.fee_due - s.fee_paid

    # Load template
    template = get_template("results/fee_defaulters_pdf.html")
    html = template.render({"defaulters": defaulters})

    # Generate PDF with xhtml2pdf
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = "inline; filename=fee_defaulters.pdf"

    # pisa writes PDF into response
    pisa_status = pisa.CreatePDF(io.StringIO(html), dest=response)

    if pisa_status.err:
        return HttpResponse("Error generating PDF", status=500)

    return response


@login_required
def election_list(request):
    # CEO or superuser sees all schools
    if request.user.role == "ceo" or request.user.is_superuser:
        elections = Election.objects.select_related("school").all().order_by("start_date")
    else:
        # Default: no school
        school = None

        # If the user is a school admin
        if hasattr(request.user, "schooladmin"):
            school = request.user.schooladmin.school

        # If the user is a teacher
        elif hasattr(request.user, "teacher"):
            school = request.user.teacher.school

        elections = Election.objects.filter(school=school) if school else Election.objects.none()

    # Filters
    election_name = request.GET.get("election_name", "")
    school_id = request.GET.get("school_id", "")

    if election_name:
        elections = elections.filter(title__icontains=election_name)
    if school_id:
        elections = elections.filter(school_id=school_id)

    context = {
        "elections": elections,
        "election_name": election_name,
        "school_id": school_id,
        "schools": School.objects.all(),  # for CEO dropdown
    }
    return render(request, "results/election_list.html", context)



@login_required
def election_detail(request, election_id):
    # CEO or superuser can see any election
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = None
        if hasattr(request.user, "schooladmin"):
            school = request.user.schooladmin.school
        elif hasattr(request.user, "teacher"):
            school = request.user.teacher.school
        election = get_object_or_404(Election, id=election_id, school=school)

    candidates = election.candidates.all()

    if request.method == "POST":
        candidate_id = request.POST.get("candidate_id")
        candidate = get_object_or_404(Candidate, id=candidate_id, election=election)
        Vote.objects.update_or_create(
            election=election,
            voter=request.user,
            defaults={"candidate": candidate}
        )
        return redirect("election_results", election_id=election.id)

    return render(request, "results/election_detail.html", {
        "election": election,
        "candidates": candidates
    })


@login_required
def election_results(request, election_id):
    # CEO or superuser can see any election
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = None
        if hasattr(request.user, "schooladmin"):
            school = request.user.schooladmin.school
        elif hasattr(request.user, "teacher"):
            school = request.user.teacher.school
        election = get_object_or_404(Election, id=election_id, school=school)

    candidates = election.candidates.all()

    # Registered voters: teachers if staff election, students if student election
    if election.election_type == "staff":
        registered_voters = Teacher.objects.filter(school=election.school).count()
    else:
        registered_voters = Student.objects.filter(school=election.school).count()

    total_votes = election.votes.count()
    spoiled_votes = registered_voters - total_votes

    max_votes = max([c.votes.count() for c in candidates], default=0)

    candidate_data = []
    for candidate in candidates:
        count = candidate.votes.count()
        percentage = (count / total_votes * 100) if total_votes > 0 else 0
        candidate_data.append({
            "name": candidate.name,
            "count": count,
            "percentage": percentage,
            "is_winner": (count == max_votes and max_votes > 0),
        })

    context = {
        "election": election,
        "candidates": candidate_data,
        "registered_voters": registered_voters,
        "total_votes": total_votes,
        "spoiled_votes": spoiled_votes,
    }
    return render(request, "results/election_results.html", context)


@login_required
def create_candidate(request, election_id):
    # CEO or superuser can add candidates to any election
    if request.user.role == "ceo" or request.user.is_superuser:
        election = get_object_or_404(Election, id=election_id)
    else:
        school = None
        if hasattr(request.user, "schooladmin"):
            school = request.user.schooladmin.school
        elif hasattr(request.user, "teacher"):
            school = request.user.teacher.school
        else:
            messages.error(request, "Invalid role.")
            return redirect("dashboard")

        election = get_object_or_404(Election, id=election_id, school=school)

    if request.method == "POST":
        form = CandidateForm(request.POST)
        if form.is_valid():
            candidate = form.save(commit=False)
            candidate.election = election

            # Auto-assign staff/student depending on role
            if hasattr(request.user, "teacher"):
                candidate.staff = request.user.teacher
            elif hasattr(request.user, "student"):
                candidate.student = request.user.student

            candidate.save()
            messages.success(request, "Candidate added successfully.")
            return redirect("election_list")
    else:
        form = CandidateForm()

    return render(request, "results/create_candidate.html", {
        "form": form,
        "election": election
    })


@login_required
def create_election(request):
    if request.method == "POST":
        form = ElectionForm(request.POST)
        if form.is_valid():
            election = form.save(commit=False)

            # Assign school based on role
            if request.user.role == "ceo" or request.user.is_superuser:
                # CEO must pick a school from the form
                election.school = form.cleaned_data.get("school")
            elif hasattr(request.user, "schooladmin"):
                election.school = request.user.schooladmin.school
            elif hasattr(request.user, "teacher"):
                election.school = request.user.teacher.school

            election.save()
            return redirect("create_candidate", election_id=election.id)
    else:
        form = ElectionForm()

    return render(request, "results/create_election.html", {"form": form})




@login_required
def attendance_report(request):
    # CEO or superuser sees all schools
    if request.user.role == "ceo" or request.user.is_superuser:
        records = Attendance.objects.select_related("student__school").all().order_by("-date")
    else:
        records = Attendance.objects.filter(
            student__school=request.user.school
        ).order_by("-date")

    # Filters
    student_id = request.GET.get("student_id", "")
    student_name = request.GET.get("student_name", "")
    school_id = request.GET.get("school_id", "")

    if student_id:
        records = records.filter(student__student_id__icontains=student_id)
    if student_name:
        records = records.filter(student__name__icontains=student_name)
    if school_id:
        records = records.filter(student__school_id=school_id)

    context = {
        "records": records,
        "student_id": student_id,
        "student_name": student_name,
        "school_id": school_id,
        "schools": School.objects.all(),  # for CEO dropdown
    }
    return render(request, "results/attendance_report.html", context)




@login_required
def upload_summary(request):
    # You can store processed results in session after upload
    results = request.session.get("upload_results", [])
    subject_headers = request.session.get("subject_headers", [])

    return render(request, "results/upload_summary.html", {
        "results": results,
        "subject_headers": subject_headers
    })
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect, get_object_or_404
from django.db import transaction

from .models import Student, Fee


@login_required
def add_fee(request):

    school = request.user.school
    fee = None

    # ✅ Always load students
    all_students = Student.objects.filter(
        school=school
    ).select_related("student_class").order_by("name")

    if request.method == "POST":

        try:
            with transaction.atomic():

                # ================= GET DATA =================
                student_id = request.POST.get("student")
                amount_raw = request.POST.get("amount")
                payment_method = request.POST.get("payment_method")
                date_paid = request.POST.get("date_paid")

                # ================= VALIDATION =================
                if not student_id:
                    messages.error(request, "Please select a student")
                    return redirect("add_fee")

                if not amount_raw:
                    messages.error(request, "Amount is required")
                    return redirect("add_fee")

                # ✅ FIX: Convert to Decimal
                amount = Decimal(amount_raw)

                # ================= GET STUDENT =================
                student = get_object_or_404(
                    Student,
                    id=student_id,
                    school=school
                )

                # ================= CREATE FEE =================
                fee = Fee.objects.create(
                    student=student,
                    amount=amount,
                    payment_method=payment_method,
                    date_paid=date_paid
                )

                # ================= UPDATE STUDENT BALANCE =================
                student.fee_paid = (
                    Decimal(student.fee_paid or 0)
                    + amount
                )
                student.save()

            messages.success(request, "Payment saved successfully!")

            # ✅ ALWAYS REDIRECT TO RECEIPT
            return redirect("generate_receipt", fee.id)

        except Exception as e:
            messages.error(request, f"Error saving payment: {str(e)}")
            return redirect("add_fee")

    return render(request, "results/add_fee.html", {
        "all_students": all_students,
        "fee": fee,
    })
    
@login_required
def fee_success(request, pk):
    fee = get_object_or_404(Fee, pk=pk)
    return render(request, "results/fee_success.html", {"fee": fee})

@login_required
def send_message(request):
    if request.method == "POST":
        form = MessageForm(request.POST)

        if form.is_valid():
            msg = form.save(commit=False)
            msg.sender = request.user

            # 🔥 CHECK IF DRAFT
            if "save_draft" in request.POST:
                msg.is_draft = True
                msg.save()
                return redirect("notifications")

            # normal sending
            msg.is_draft = False

            # CEO broadcast
            if request.user.groups.filter(name="CEO").exists():
                admins = User.objects.filter(groups__name="SchoolAdmin")

                for admin in admins:
                    Message.objects.create(
                        sender=request.user,
                        recipient=admin,
                        subject=msg.subject,
                        body=msg.body,
                        is_draft=False,
                        is_important=msg.is_important
                    )
            else:
                msg.save()

            return redirect("notifications")

    else:
        form = MessageForm()

    return render(request, "results/send_message.html", {"form": form})




@login_required
def notifications(request):

    # Inbox
    inbox_messages = Message.objects.filter(
        recipient=request.user,
        is_draft=False
    )

    unread_count = inbox_messages.filter(is_read=False).count()

    # Sent
    sent_messages = Message.objects.filter(
        sender=request.user,
        is_draft=False
    )

    sent_count = sent_messages.count()

    # Draft (UNSENT messages)
    draft_messages = Message.objects.filter(
        sender=request.user,
        is_draft=True
    )

    draft_count = draft_messages.count()

    # Important messages (starred)
    important_messages = Message.objects.filter(
        sender=request.user,
        is_important=True
    ) | Message.objects.filter(
        recipient=request.user,
        is_important=True
    )

    important_count = important_messages.count()

    # Notifications
    system_notifications = Notification.objects.filter(
        school=request.user.school
    )

    return render(request, "results/notifications.html", {
        "messages": inbox_messages,
        "unread_count": unread_count,

        "sent_count": sent_count,
        "draft_count": draft_count,
        "important_count": important_count,

        "system_notifications": system_notifications,
    })


def create_exam(request):
    # You can later add form handling here
    return render(request, "results/create_exam.html")
from django.shortcuts import render

def manage_exams(request):
    exams = Exam.objects.all()  # or filter by school if needed
    return render(request, "results/manage_exams.html", {"exams": exams})


# --- Teacher/Admin Login Attendance ---


def get_or_create_teacher_for_user(user):
    """
    Ensure every user (teacher or admin) has a Teacher record.
    Admins will get a Teacher record automatically if missing.
    """
    teacher, _ = Teacher.objects.get_or_create(
        email=user.email,
        defaults={
            "full_name": user.get_full_name(),
            "school": getattr(user, "school", None)
        }
    )
    return teacher
@login_required
def teacher_login(request):
    today = date.today()

    # ✅ ROUTE BY ROLE FIRST
    if request.user.role == "admin":
        return redirect("attendance_report")

    if request.user.role != "teacher":
        messages.error(request, "Only teachers allowed.")
        return redirect("login")

    # ✅ Get teacher safely
    try:
        teacher = Teacher.objects.get(
            email=request.user.email,
            school=request.user.school
        )
    except Teacher.DoesNotExist:
        messages.error(request, "Teacher profile not found.")
        return redirect("login")

    # ✅ Attendance record
    record, created = TeacherAttendance.objects.get_or_create(
        teacher=teacher,
        date=today,
        defaults={
            "status": "Present",
            "login_time": timezone.now()
        }
    )

    if not created:
        record.login_time = timezone.now()
        record.status = "Present"
        record.save()

    messages.success(request, f"Login recorded for {teacher.full_name}")
    return redirect("teacher_dashboard")

@login_required
def teacher_logout(request):
    if request.user.role not in ["teacher", "admin"]:
        messages.error(request, "Invalid role.")
        return redirect("dashboard")

    teacher = request.user.teacher  # ✅ FIXED

    perm = teacher.teacherpermission
    if not perm.can_log_attendance and request.user.role != "admin":
        messages.error(request, "You do not have access to log attendance.")
        return redirect("dashboard")

    today = date.today()

    try:
        record = TeacherAttendance.objects.get(teacher=teacher, date=today)
        record.logout_time = timezone.now()
        record.save()

        messages.success(request, f"Logout attendance recorded for {teacher.full_name}.")
    except TeacherAttendance.DoesNotExist:
        messages.error(request, "No login record found for today.")

    if request.user.role == "admin":
        return redirect("school_admin_dashboard")
    return redirect("teacher_dashboard")

@login_required
def apply_off_duty(request):
    if request.user.role not in ["teacher", "admin"]:
        messages.error(request, "Invalid role.")
        return redirect("dashboard")

    teacher = request.user.teacher  # ✅ FIXED

    perm = teacher.teacherpermission
    if not perm.can_apply_off_duty and request.user.role != "admin":
        messages.error(request, "You do not have access to apply off duty.")
        return redirect("dashboard")

    if request.method == "POST":
        reason = request.POST.get("reason")
        today = date.today()

        TeacherAttendance.objects.update_or_create(
            teacher=teacher,
            date=today,
            defaults={
                "status": "OffDuty",
                "reason": reason
            }
        )

        messages.success(request, f"Off duty request submitted for {teacher.full_name}.")

    if request.user.role == "admin":
        return redirect("school_admin_dashboard")
    return redirect("teacher_dashboard")


@login_required
def teacher_attendance_report(request):

    # only admins allowed
    if not (request.user.is_superuser or request.user.is_staff):
        messages.error(request, "Access denied.")

        # IMPORTANT FIX: redirect using URL, not template
        return redirect("teacher_dashboard")  # OR your correct url name

    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = TeacherAttendance.objects.all().order_by("-date")

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    return render(request, "results/teacher_attendance_report.html", {
        "teacher_records": records
    })
# --- Export Attendance Report as PDF ---


def export_teacher_attendance_pdf(request):
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = TeacherAttendance.objects.all().order_by("-date")

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    buffer = io.BytesIO()
    p = canvas.Canvas(buffer)

    width, height = 595, 842  # A4 size
    y = height - 50

    # Title
    p.setFont("Helvetica-Bold", 14)
    p.drawString(180, y, "Teacher Attendance Report")
    y -= 40

    # Table Header
    p.setFont("Helvetica-Bold", 12)
    headers = ["Teacher", "Class", "Date", "Login", "Logout", "Status", "Reason"]
    col_widths = [100, 80, 70, 80, 80, 70, 100]

    x_positions = [50]
    for w in col_widths[:-1]:
        x_positions.append(x_positions[-1] + w)

    for i, header in enumerate(headers):
        p.drawString(x_positions[i], y, header)

    y -= 20

    # Rows
    p.setFont("Helvetica", 10)

    for record in records:
        teacher_name = record.teacher.get_full_name() if hasattr(record.teacher, "get_full_name") else str(record.teacher)
        class_name = getattr(record.teacher, "teacher_class", "")

        row = [
            teacher_name,
            class_name,
            str(record.date),
            record.login_time.strftime("%H:%M") if record.login_time else "",
            record.logout_time.strftime("%H:%M") if record.logout_time else "",
            record.status,
            record.reason or ""
        ]

        for i, cell in enumerate(row):
            p.drawString(x_positions[i], y, str(cell))

        y -= 18

        if y < 50:
            p.showPage()
            y = height - 50
            p.setFont("Helvetica", 10)

    p.showPage()
    p.save()

    # ✅ CRITICAL FIX (THIS WAS MISSING)
    buffer.seek(0)

    response = HttpResponse(buffer, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="teacher_attendance.pdf"'

    return response

@login_required
def admin_attendance_report(request):
    # Restrict access: only admins/superusers can view records
    if not (request.user.is_superuser or request.user.is_staff):
        messages.error(request, "Access denied. Attendance records are only visible to school admins.")
        return redirect("results/teacher_dashboard.html")  # redirect teachers to their own dashboard

    # Admins can filter records
    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    records = TeacherAttendance.objects.all().order_by("-date")

    if start_date and end_date:
        records = records.filter(date__range=[start_date, end_date])

    context = {
        "teacher_records": records
    }
    return render(request, "results/admin_attendance_report.html", context)


def ceo_send_message(request):
    # implement your logic here
    return render(request, "results/ceo_send_message.html")




def generate_receipt(request, fee_id):

    fee = get_object_or_404(Fee, id=fee_id)

    student = fee.student
    school = student.school

    # ✅ AUTO CALCULATE BALANCE
    balance = student.fee_due - student.fee_paid

    return render(request, "results/receipt.html", {
        "school": school,
        "student": student,
        "fee": fee,
        "balance": balance,
    })



# -----------------------
# ADMIN UPLOAD MATERIAL
# -----------------------


def upload_material(request):
    if request.method == "POST":

        title = request.POST.get("title")
        material_type = request.POST.get("material_type")
        file = request.FILES.get("file")

        # IMPORTANT: required fields
        school = request.user.school   # assumes user is linked to school
        uploaded_by = request.user

        if not title or not file or not material_type:
            messages.error(request, "All fields are required.")
            return redirect("upload_material")

        # OPTIONAL: basic file validation
        if material_type == "memo" and not file.name.endswith(".pdf"):
            messages.error(request, "Memos must be PDF files only.")
            return redirect("upload_material")

        if material_type in ["scheme", "lesson"] and not file.name.endswith((".doc", ".docx")):
            messages.error(request, "Schemes and Lesson Plans must be Word documents.")
            return redirect("upload_material")

        LearningMaterial.objects.create(
            title=title,
            material_type=material_type,
            file=file,
            school=school,
            uploaded_by=uploaded_by
        )

        messages.success(request, "Material uploaded successfully!")
        return redirect("upload_material")

    return render(request, "results/upload_material.html")
# -----------------------
# TEACHER VIEW MATERIALS
# -----------------------
def teacher_materials(request):
    materials = LearningMaterial.objects.filter(
        school=request.user.school
    ).order_by("-created_at")

    return render(request, "results/teacher_materials.html", {
        "materials": materials
    })

@login_required
def school_dashboard(request, school_id):

    school = School.objects.get(id=school_id)

    teachers = Teacher.objects.filter(school=school)
    students = Student.objects.filter(school=school)
    results = Result.objects.filter(school=school)
    materials = LearningMaterial.objects.filter(school=school)

    context = {
        "school": school,

        "teachers": teachers,
        "students": students,
        "results": results,
        "materials": materials,

        # KPIs
        "total_teachers": teachers.count(),
        "total_students": students.count(),
        "total_results": results.count(),
        "total_materials": materials.count(),
    }

    return render(request, "results/school_dashboard.html", context)

@login_required
def teacher_detail(request, teacher_id):

    teacher = Teacher.objects.get(id=teacher_id)

    # ✅ FIX: match via email instead of teacher.user
    results = Result.objects.filter(uploaded_by__email=teacher.email)
    materials = LearningMaterial.objects.filter(uploaded_by__email=teacher.email)

    context = {
        "teacher": teacher,
        "school": teacher.school,
        "results": results,
        "materials": materials,

        "total_results": results.count(),
        "total_materials": materials.count(),
        "subjects": teacher.subjects.all(),
    }

    return render(request, "results/teacher_detail.html", context)

def subscription_expired(request):
    return render(request, "results/subscription_expired.html")


@login_required
def saas_control_center(request):

    if not request.user.is_superuser:
        return redirect("dashboard")

    schools = School.objects.all()
    subscriptions = SchoolSubscription.objects.all()

    data = []

    active_count = 0
    expired_count = 0
    total_revenue = 0  # optional SaaS metric

    for school in schools:

        sub = SchoolSubscription.objects.filter(school=school).first()

        if sub and sub.is_valid():
            status = "Active"
            active_count += 1
        elif sub:
            status = "Expired"
            expired_count += 1
        else:
            status = "None"

        # optional revenue simulation (you can replace later with payments)
        if sub and sub.plan_type == "paid":
            total_revenue += 1000  # example value

        data.append({
            "school": school,
            "subscription": sub,
            "status": status,
            "plan": sub.plan_type if sub else "none",
            "days_left": sub.days_left() if sub and sub.end_date else 0,
        })

    return render(request, "results/saas_control_center.html", {
        "data": data,
        "subscriptions": subscriptions,
        "total_schools": schools.count(),
        "active_count": active_count,
        "expired_count": expired_count,

        # 🔥 NEW SaaS INSIGHTS
        "total_revenue": total_revenue,
        "growth": round((active_count / schools.count()) * 100, 2) if schools.count() else 0,
    })

@login_required
def activate_trial(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "trial",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=30),
            "is_active": True,
        }
    )

    # update existing safely
    if not created:
        sub.plan_type = "trial"
        sub.start_date = timezone.now().date()
        sub.end_date = timezone.now().date() + timedelta(days=30)
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")

@login_required
def extend_access(request, school_id, days):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "custom",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=int(days)),
            "is_active": True,
        }
    )

    if not created:
        if sub.end_date:
            sub.end_date = sub.end_date + timedelta(days=int(days))
        else:
            sub.end_date = timezone.now().date() + timedelta(days=int(days))

        sub.plan_type = "custom"
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")

@login_required
def activate_paid_plan(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    school = get_object_or_404(School, id=school_id)

    sub, created = SchoolSubscription.objects.get_or_create(
        school=school,
        defaults={
            "plan_type": "paid",
            "start_date": timezone.now().date(),
            "end_date": timezone.now().date() + timedelta(days=365),
            "is_active": True,
        }
    )

    if not created:
        sub.plan_type = "paid"
        sub.start_date = timezone.now().date()
        sub.end_date = timezone.now().date() + timedelta(days=365)
        sub.is_active = True
        sub.save()

    return redirect("saas_control_center")




@login_required
def download_school_report(request, school_id):

    school = School.objects.get(id=school_id)

    file_path = generate_school_report(school)

    return FileResponse(open(file_path, "rb"), content_type="application/pdf")



def ceo_pdf_report(request):
    buffer = BytesIO()

    doc = SimpleDocTemplate(buffer)
    styles = getSampleStyleSheet()

    content = []

    content.append(Paragraph("CEO SaaS Report", styles["Title"]))
    content.append(Paragraph("Revenue, Growth, and Subscription Overview", styles["Normal"]))

    doc.build(content)

    buffer.seek(0)

    return HttpResponse(buffer, content_type="application/pdf")
@login_required
def suspend_school(request, school_id):

    school = School.objects.get(id=school_id)

    control, created = SchoolControl.objects.get_or_create(school=school)
    control.is_suspended = True
    control.is_active = False
    control.suspended_reason = "Suspended by CEO"
    control.save()

    AuditLog.objects.create(
        user=request.user,
        school=school,
        action="SUSPEND_SCHOOL",
        model_name="School",
        object_id=school.id,
        after={"status": "suspended"}
    )

    SystemEvent.objects.create(
        school=school,
        user=request.user,
        event_type="suspend",
        message=f"{school.name} suspended by CEO"
    )

    return redirect("ceo_dashboard")
@login_required
def activate_school(request, school_id):

    school = School.objects.get(id=school_id)

    control, created = SchoolControl.objects.get_or_create(school=school)
    control.is_suspended = False
    control.is_active = True
    control.suspended_reason = ""
    control.save()

    AuditLog.objects.create(
        user=request.user,
        school=school,
        action="ACTIVATE_SCHOOL",
        model_name="School",
        object_id=school.id,
        after={"status": "active"}
    )

    return redirect("ceo_dashboard")

from django.contrib.sessions.models import Session

@login_required
def force_logout_all(request, school_id):

    if not request.user.is_superuser:
        return redirect("dashboard")

    sessions = Session.objects.all()
    sessions.delete()

    SystemEvent.objects.create(
        school_id=school_id,
        user=request.user,
        event_type="LOGOUT_ALL",
        model_name="Session",
        description="All users logged out by CEO"
    )

    return redirect("dashboard")


@login_required
def add_school(request):
    if not request.user.is_superuser:
        return redirect("dashboard")

    if request.method == "POST":
        form = SchoolForm(request.POST, request.FILES)
        if form.is_valid():
            school = form.save()

            # Log the system event with optional fields
            SystemEvent.objects.create(
                school=school,
                user=request.user,
                event_type="update",
                message=f"School '{school.name}' added",
                model_name="School",
                description="New school created",
                ip_address=request.META.get("REMOTE_ADDR")
            )

            # Redirect to feature access setup page
            return redirect("school_feature_access", school_id=school.id)
    else:
        form = SchoolForm()

    return render(request, "results/add_school.html", {"form": form})



@login_required
def school_feature_access(request, school_id):
    school = get_object_or_404(School, id=school_id)
    access, created = SchoolFeatureAccess.objects.get_or_create(school=school)

    if request.method == "POST":
        form = SchoolFeatureAccessForm(request.POST, instance=access)
        if form.is_valid():
            form.save()
            return redirect("dashboard")
    else:
        form = SchoolFeatureAccessForm(instance=access)

    return render(request, "results/school_feature_access.html", {"form": form, "school": school})

@login_required
def add_user(request):
    if not request.user.is_superuser:  # CEO only
        return redirect("dashboard")

    if request.method == "POST":
        form = CustomUserCreationForm(request.POST)  # <-- now recognized
        if form.is_valid():
            form.save()
            return redirect("user_list")
    else:
        form = CustomUserCreationForm()

    return render(request, "results/add_user.html", {"form": form})

@login_required
def user_list(request):
    users = User.objects.all() 
    return render(request, "results/user_list.html", {"users": users})



@login_required
def edit_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        form = UserForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            return redirect("user_list")
    else:
        form = UserForm(instance=user)
    return render(request, "results/edit_user.html", {"form": form, "user": user})

@login_required
def delete_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        user.delete()
        return redirect("user_list")
    return render(request, "results/delete_user.html", {"user": user})






def overview(request):
    total_schools = School.objects.count()
    total_students = Student.objects.count()
    total_teachers = Teacher.objects.count()

    total_attendance = Attendance.objects.count()
    present_count = Attendance.objects.filter(status="Present").count()
    avg_attendance = (present_count / total_attendance * 100) if total_attendance else 0

    student_qs = Student.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    student_months = [s["month"].strftime("%b") for s in student_qs]
    student_counts = [int(s["count"]) for s in student_qs]

    teacher_qs = Teacher.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    teacher_months = [t["month"].strftime("%b") for t in teacher_qs]
    teacher_counts = [int(t["count"]) for t in teacher_qs]

    attendance_qs = Attendance.objects.annotate(month=TruncMonth("date")) \
        .values("month").annotate(
            present=Count("id", filter=Q(status="Present")),
            total=Count("id")
        ).order_by("month")
    attendance_months = [a["month"].strftime("%b") for a in attendance_qs]
    attendance_rates = [(a["present"] / a["total"] * 100) if a["total"] else 0 for a in attendance_qs]

    context = {
        "total_schools": total_schools,
        "total_students": total_students,
        "total_teachers": total_teachers,
        "avg_attendance": avg_attendance,
        "student_months": json.dumps(student_months),
        "student_counts": json.dumps(student_counts),
        "teacher_months": json.dumps(teacher_months),
        "teacher_counts": json.dumps(teacher_counts),
        "attendance_months": json.dumps(attendance_months),
        "attendance_rates": json.dumps(attendance_rates),
    }
    return render(request, "results/overview.html", context)


def schools(request):
    # Aggregate teachers, students, and fees per school
    schools = School.objects.annotate(
        teacher_count=Count("teacher", distinct=True),
        student_count=Count("student", distinct=True),
        fees_collected=Sum("student__fee__amount"),   # sum of Fee.amount
        total_due=Sum("student__fee_due"),            # from Student model
        total_paid=Sum("student__fee_paid"),          # from Student model
    )

    for s in schools:
        s.total_fees = (s.total_due or 0) + (s.total_paid or 0)
        s.due_balance = (s.total_due or 0)
        # Subscription status: assume School has a field subscription_status
        s.status = getattr(s, "subscription_status", "Inactive")

    context = {"schools": schools}
    return render(request, "results/schools.html", context)





def students(request):
    # Get selected school from query string (?school=ID)
    school_id = request.GET.get("school")

    # Base queryset
    students = Student.objects.select_related("school", "student_class").all()

    # Apply filter if school_id is provided
    if school_id:
        students = students.filter(school_id=school_id)

    # Compute balance for each student
    for s in students:
        s.balance = (s.fee_due or 0) - (s.fee_paid or 0)

    # Get all schools for dropdown
    schools = School.objects.all()

    context = {
        "students": students,
        "schools": schools,
        "selected_school": school_id,
    }
    return render(request, "results/students.html", context)



def teachers(request):
    school_id = request.GET.get("school")
    teachers = Teacher.objects.select_related("school").all()

    if school_id:
        teachers = teachers.filter(school_id=school_id)

    schools = School.objects.all()

    context = {
        "teachers": teachers,
        "schools": schools,
        "selected_school": school_id,
    }
    return render(request, "results/teachers.html", context)


def academics(request):
    school_id = request.GET.get("school")
    exam_id = request.GET.get("exam")

    # --- Table 1: School Overview ---
    schools = School.objects.all()
    if school_id:
        schools = schools.filter(id=school_id)

    school_data = []
    for school in schools:
        total_subjects = Subject.objects.filter(school=school).count()
        total_teachers = Teacher.objects.filter(school=school).count()
        total_exams = Exam.objects.filter(school=school).count()

        # ✅ Correct admin name handling
        # If you’ve added an admin relation in School:
        admin_name = school.admin.full_name if hasattr(school, "admin") and school.admin else "—"

        school_data.append({
            "name": school.name,
            "subjects": total_subjects,
            "teachers": total_teachers,
            "exams": total_exams,
            "admin": admin_name,
        })

    # --- Table 2: Subject Ranking ---
    subjects = Subject.objects.filter(school_id=school_id) if school_id else Subject.objects.all()

    subject_data = []
    for subject in subjects:
        current_results = Result.objects.filter(subject=subject)
        if exam_id:
            current_results = current_results.filter(exam_id=exam_id)
        avg_score = current_results.aggregate(avg=Avg("marks"))["avg"]

        previous_results = Result.objects.filter(subject=subject)
        if exam_id:
            previous_results = previous_results.exclude(exam_id=exam_id)
        prev_avg = previous_results.aggregate(avg=Avg("marks"))["avg"]

        trend = "—"
        if avg_score is not None and prev_avg is not None:
            if avg_score > prev_avg:
                trend = "↑ Rise"
            elif avg_score < prev_avg:
                trend = "↓ Drop"
            else:
                trend = "→ No Change"

        subject_data.append({
            "name": subject.name,
            "avg_score": avg_score or 0,
            "trend": trend,
        })

    context = {
        "school_data": school_data,
        "subject_data": subject_data,
        "schools": School.objects.all(),
        "exams": Exam.objects.all(),
        "selected_school": school_id,
        "selected_exam": exam_id,
    }
    return render(request, "results/academics.html", context)


def finance(request):
    return render(request, 'finance.html')


def attendance(request):
    school_id = request.GET.get("school")
    student_id = request.GET.get("student")
    teacher_id = request.GET.get("teacher")

    # Teacher Attendance
    teacher_records = TeacherAttendance.objects.all()
    if school_id:
        teacher_records = teacher_records.filter(teacher__school_id=school_id)
    if teacher_id:
        teacher_records = teacher_records.filter(teacher_id=teacher_id)

    teacher_data = [
        {
            "name": rec.teacher.full_name,
            "class": getattr(rec.teacher, "class_name", "—"),
            "login": rec.login_time,
            "logout": rec.logout_time,
            "status": rec.status,
            "reason": rec.reason if rec.status == "Off Duty" else "",
            "date": rec.date,
        }
        for rec in teacher_records
    ]

    # Student Attendance
    student_records = StudentAttendance.objects.all()
    if school_id:
        student_records = student_records.filter(student__school_id=school_id)
    if student_id:
        student_records = student_records.filter(student_id=student_id)

    student_data = [
        {
            "name": rec.student.full_name,
            "school": rec.student.school.name,
            "present_date": rec.date if rec.status == "Present" else "",
            "absent_date": rec.date if rec.status == "Absent" else "",
        }
        for rec in student_records
    ]

    context = {
        "teacher_data": teacher_data,
        "student_data": student_data,
        "schools": School.objects.all(),
        "teachers": Teacher.objects.all(),
        "students": Student.objects.all(),
        "selected_school": school_id,
        "selected_teacher": teacher_id,
        "selected_student": student_id,
    }
    return render(request, "results/attendance.html", context)


def examinations(request):
    total_schools = School.objects.count()
    total_students = Student.objects.count()
    total_teachers = Teacher.objects.count()

    total_attendance = Attendance.objects.count()
    present_count = Attendance.objects.filter(status="Present").count()
    avg_attendance = (present_count / total_attendance * 100) if total_attendance else 0

    student_qs = Student.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    student_months = [s["month"].strftime("%b") for s in student_qs]
    student_counts = [int(s["count"]) for s in student_qs]

    teacher_qs = Teacher.objects.annotate(month=TruncMonth("created_at")) \
        .values("month").annotate(count=Count("id")).order_by("month")
    teacher_months = [t["month"].strftime("%b") for t in teacher_qs]
    teacher_counts = [int(t["count"]) for t in teacher_qs]

    attendance_qs = Attendance.objects.annotate(month=TruncMonth("date")) \
        .values("month").annotate(
            present=Count("id", filter=Q(status="Present")),
            total=Count("id")
        ).order_by("month")
    attendance_months = [a["month"].strftime("%b") for a in attendance_qs]
    attendance_rates = [(a["present"] / a["total"] * 100) if a["total"] else 0 for a in attendance_qs]

    context = {
        "total_schools": total_schools,
        "total_students": total_students,
        "total_teachers": total_teachers,
        "avg_attendance": avg_attendance,
        "student_months": json.dumps(student_months),
        "student_counts": json.dumps(student_counts),
        "teacher_months": json.dumps(teacher_months),
        "teacher_counts": json.dumps(teacher_counts),
        "attendance_months": json.dumps(attendance_months),
        "attendance_rates": json.dumps(attendance_rates),
    }
    return render(request, 'results/overview.html')





@login_required
def communication(request):

    # ================= INBOX =================
    inbox_messages = Message.objects.filter(
        recipient=request.user,
        is_draft=False
    ).order_by("-created_at")

    unread_count = inbox_messages.filter(is_read=False).count()

    # ================= SENT =================
    sent_messages = Message.objects.filter(
        sender=request.user,
        is_draft=False
    ).order_by("-created_at")

    sent_count = sent_messages.count()

    # ================= DRAFT =================
    draft_messages = Message.objects.filter(
        sender=request.user,
        is_draft=True
    ).order_by("-created_at")

    draft_count = draft_messages.count()

    # ================= IMPORTANT =================
    important_messages = Message.objects.filter(
        sender=request.user,
        is_important=True
    ) | Message.objects.filter(
        recipient=request.user,
        is_important=True
    )

    important_count = important_messages.count()

    # ================= NOTIFICATIONS (FIXED) =================
    # 🔥 SAFE MODE: prevents empty results due to missing school
    if hasattr(request.user, "school") and request.user.school:
        system_notifications = Notification.objects.filter(
            school=request.user.school
        ).order_by("-created_at")
    else:
        system_notifications = Notification.objects.all().order_by("-created_at")

    # ================= SEND MESSAGE =================
    if request.method == "POST":
        form = MessageForm(request.POST)

        if form.is_valid():
            msg = form.save(commit=False)
            msg.sender = request.user

            action = request.POST.get("action")

            # SAVE AS DRAFT
            if action == "draft":
                msg.is_draft = True
                msg.save()

            # SEND MESSAGE
            elif action == "send":
                msg.is_draft = False
                msg.save()

            return redirect("communication")

    else:
        form = MessageForm()

    return render(request, "results/communication.html", {

        # MESSAGE DATA
        "inbox_messages": inbox_messages,
        "sent_messages": sent_messages,
        "draft_messages": draft_messages,
        "important_messages": important_messages,

        # COUNTS
        "unread_count": unread_count,
        "sent_count": sent_count,
        "draft_count": draft_count,
        "important_count": important_count,

        # NOTIFICATIONS (🔥 FIXED)
        "system_notifications": system_notifications,

        # FORM
        "form": form,
    })

def reports(request):
    return render(request, 'results/reports.html')

def settings(request):
    return render(request, 'settings.html')


def activity_log(request):
    logs = AuditLog.objects.select_related("user").order_by("-timestamp")[:50]  # latest 50
    context = {
        "logs": logs
    }
    return render(request, "results/activity_log.html", context)



def help_support(request):
    return render(request, 'results/help_support.html')


from django.http import HttpResponse

def export_pdf(request):
    # your PDF generation logic here
    return HttpResponse("PDF export coming soon")

def export_excel(request):
    # your Excel generation logic here
    return HttpResponse("Excel export coming soon")

def ai_summary(request):
    # your AI summary logic here
    return HttpResponse("AI summary coming soon")
from django.shortcuts import render

def academic_reports(request):
    # Later you can query exam results, performance data, etc.
    return render(request, "academic_reports.html")
from django.shortcuts import render

def report_forms(request):
    # Later you can query student report forms from the DB
    return render(request, "results/report_forms.html")



def finance_reports(request):
    # Later you can query fee payments, balances, revenue analytics
    return render(request, "results/finance_reports.html")

# in results/views.py
def attendance_reports(request):
    return render(request, "results/attendance_reports.html")




@login_required
def edit_profile(request):
    if request.method == "POST":
        form = EditProfileForm(request.POST, request.FILES, instance=request.user)
        if form.is_valid():
            form.save()
            return redirect("dashboard")  # or wherever you want to go after saving
    else:
        form = EditProfileForm(instance=request.user)
    return render(request, "results/edit_profile.html", {"form": form})



def download_weekly_overview(request):

    start_date = request.GET.get("start_date")
    end_date = request.GET.get("end_date")

    if not start_date or not end_date:
        return HttpResponse(
            "Please provide both start and end dates.",
            status=400
        )

    try:
        start_date = dt.datetime.strptime(
            start_date,
            "%Y-%m-%d"
        ).date()

        end_date = dt.datetime.strptime(
            end_date,
            "%Y-%m-%d"
        ).date()

    except ValueError:
        return HttpResponse(
            "Invalid date format. Use YYYY-MM-DD.",
            status=400
        )

    # ================= ATTENDANCE =================
    attendance_records = Attendance.objects.filter(
        date__range=[start_date, end_date]
    )

    students = Student.objects.all().order_by("name")

    # ================= CREATE DATE HEADERS =================
    week_days = []

    current_day = start_date

    while current_day <= end_date:
        week_days.append(current_day)
        current_day += dt.timedelta(days=1)

    # ================= ATTENDANCE LOOKUP =================
    attendance_lookup = {}

    for student in students:

        attendance_lookup[student.id] = {}

        student_records = attendance_records.filter(
            student=student
        )

        for record in student_records:

            # DEBUG
            print(
                student.name,
                record.date,
                record.status
            )

            attendance_lookup[student.id][record.date] = (
                str(record.status).strip().lower()
            )

    # ================= TEMPLATE =================
    template = get_template(
        "results/weekly_overview_pdf.html"
    )

    html = template.render({
        "students": students,
        "attendance_lookup": attendance_lookup,
        "week_days": week_days,
        "start_date": start_date,
        "end_date": end_date,
    })

    # ================= PDF =================
    response = HttpResponse(
        content_type="application/pdf"
    )

    response[
        "Content-Disposition"
    ] = "attachment; filename=weekly_overview.pdf"

    pisa_status = pisa.CreatePDF(
        html,
        dest=response
    )

    if pisa_status.err:
        return HttpResponse(
            "Error generating PDF",
            status=500
        )

    return response

def student_detail(request, pk):
    student = get_object_or_404(Student, id=pk)

    return render(request, "results/student_detail.html", {
        "student": student
    })

@login_required
def school_calendar_view(request):
    school = get_school(request.user)

    return render(request, "calendar/school_calendar.html", {
        "school": school
    })

@login_required
def calendar_events(request):

    school = get_school(request.user)

    events = SchoolEvent.objects.filter(school=school)

    data = []

    for e in events:
        data.append({
            "id": e.id,
            "title": e.title,
            "start": str(e.date),   # IMPORTANT FIX
            "allDay": True,
            "color": get_event_color(e.event_type),
        })

    return JsonResponse(data, safe=False)

@login_required
def add_event(request):

    school = get_school(request.user)

    if request.method == "POST":

        SchoolEvent.objects.create(
            school=school,
            title=request.POST.get("title"),
            description=request.POST.get("description"),
            date=request.POST.get("date"),
            event_type=request.POST.get("event_type"),
            created_by=request.user
        )

        return redirect("school_calendar")

    return render(request, "calendar/event_form.html")

@login_required
def event_detail(request, event_id):

    school = get_school(request.user)

    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    return render(request, "calendar/event_detail.html", {
        "event": event
    })
@login_required
def edit_event(request, event_id):

    school = get_school(request.user)

    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    if request.method == "POST":

        event.title = request.POST.get("title")
        event.description = request.POST.get("description")
        event.date = request.POST.get("date")
        event.event_type = request.POST.get("event_type")
        event.save()

        return redirect("school_calendar")

    return render(request, "calendar/event_form.html", {
        "event": event
    })

@login_required
def delete_event(request, event_id):

    school = get_school(request.user)

    event = get_object_or_404(SchoolEvent, id=event_id, school=school)

    if request.method == "POST":
        event.delete()
        return redirect("school_calendar")

    return render(request, "calendar/delete_event.html", {
        "event": event
    })

    from .utils.permissions import has_access
    from .models import ModulePermission
    from django.contrib.auth import get_user_mode
@login_required
def defaulters_view(request):

    User = get_user_model()

    school = request.user.school
    fee = None

    # ================= PAYMENT HANDLING =================
    if request.method == "POST":

        form = FeeForm(request.POST, user=request.user)

        if form.is_valid():

            fee = form.save()

            student = fee.student

            student.fee_paid = (
                student.fee_paid or 0
            ) + fee.amount

            student.save()

            messages.success(
                request,
                "Fee payment recorded successfully!"
            )

            return redirect("add_fee.html")

    else:
        form = FeeForm(user=request.user)

    # ================= STUDENTS =================
    students = Student.objects.filter(
        school=school
    ).select_related(
        "student_class"
    ).annotate(
        pending=F("fee_due") - F("fee_paid")
    )

    # ================= ALL STUDENTS =================
    all_students = students

    # ================= FILTERS =================
    class_filter = request.GET.get("class")
    student_id = request.GET.get("student_id")

    if class_filter:
        students = students.filter(
            student_class__name=class_filter
        )

    if student_id:
        students = students.filter(
            student_id__icontains=student_id
        )

    # ================= DEFAULTERS =================
    defaulters = students.filter(
        pending__gt=0
    )

    # ================= CLASS SUMMARY =================
    class_fee_stats = students.values(
        "student_class__name"
    ).annotate(
        total_due=Sum("fee_due"),
        total_paid=Sum("fee_paid")
    )

    for c in class_fee_stats:

        c["pending"] = (
            (c["total_due"] or 0)
            -
            (c["total_paid"] or 0)
        )

    # ================= CLASSES =================
    classes = Student.objects.filter(
        school=school
    ).values(
        "student_class__id",
        "student_class__name"
    ).distinct()

    # ================= TOTAL INCOME =================
    income = Fee.objects.filter(
        student__school=school
    ).aggregate(
        total=Sum("amount")
    )

    # ================= DAILY COLLECTION =================
    from django.utils.timezone import now

    today_total = Fee.objects.filter(
        date_paid=now().date(),
        student__school=school
    ).aggregate(
        total=Sum("amount")
    )

    # ================= TREND =================
    fee_trend = Fee.objects.filter(
        student__school=school
    ).values(
        "date_paid__month"
    ).annotate(
        collected=Sum("amount")
    ).order_by(
        "date_paid__month"
    )

    fee_months = [
        calendar.month_name[f["date_paid__month"]]
        for f in fee_trend
    ]

    fee_collected_per_month = [
        float(f["collected"] or 0)
        for f in fee_trend
    ]

    # ================= FEE STATEMENTS =================

    total_students = all_students.count()

    cleared_students = all_students.filter(
        fee_paid__gte=F("fee_due")
    ).count()

    pending_students = all_students.filter(
        fee_paid__lte=0
    ).count()

    partial_students = all_students.filter(
        fee_paid__gt=0,
        fee_paid__lt=F("fee_due")
    ).count()

    total_balance = 0

    for s in all_students:

        balance = (
            (s.fee_due or 0)
            -
            (s.fee_paid or 0)
        )

        total_balance += balance

    # ================= STATUS =================
    for s in all_students:

        balance = (
            (s.fee_due or 0)
            -
            (s.fee_paid or 0)
        )

        s.balance = balance

        if balance <= 0:
            s.status = "Cleared"

        elif s.fee_paid > 0:
            s.status = "Partial"

        else:
            s.status = "Pending"

    # ================= USERS =================
    all_users = User.objects.filter(
        school=school
    )

    # ================= MODULES =================
    module_list = ModulePermission.MODULES

    # ================= RENDER =================
    return render(request, "results/defaulters.html", {

        # MAIN
        "defaulters": defaulters,
        "class_fee_stats": class_fee_stats,
        "classes": classes,
        "all_students": all_students,

        # FINANCE
        "income": income,
        "today_total": today_total,

        # CHART
        "fee_months_json": fee_months,
        "fee_collected_per_month_json": fee_collected_per_month,

        # FORM
        "form": form,
        "fee": fee,

        # STATEMENTS
        "total_students": total_students,
        "cleared_students": cleared_students,
        "pending_students": pending_students,
        "partial_students": partial_students,
        "total_balance": total_balance,

        # PERMISSIONS
        "all_users": all_users,
        "module_list": module_list,

        # TAB ACCESS
        "can_summary": has_access(request.user, "summary", "view"),
        "can_students": has_access(request.user, "students", "view"),
        "can_trends": has_access(request.user, "trend", "view"),
        "can_payments": has_access(request.user, "payments", "view"),
        "can_fee_structure": has_access(request.user, "fee_structure", "view"),
        "can_fee_statements": has_access(request.user, "fee_statement", "view"),
        "can_invoices": has_access(request.user, "invoices", "view"),
        "can_ledger": has_access(request.user, "ledger", "view"),
        "can_daily": has_access(request.user, "daily", "view"),
        "can_methods": has_access(request.user, "methods", "view"),
        "can_exports": has_access(request.user, "exports", "view"),
    })

def defaulters_pdf(request):
    school = request.user.school

    students = Student.objects.filter(school=school).annotate(
        pending=F("fee_due") - F("fee_paid")
    ).filter(pending__gt=0)

    class_filter = request.GET.get("class")
    student_id = request.GET.get("student_id")

    if class_filter:
        students = students.filter(student_class__name=class_filter)

    if student_id:
        students = students.filter(student_id__icontains=student_id)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="defaulters.pdf"'

    # 🔥 LANDSCAPE = wider page
    doc = SimpleDocTemplate(
        response,
        pagesize=landscape(A4),
        rightMargin=20,
        leftMargin=20,
        topMargin=20,
        bottomMargin=20
    )

    styles = getSampleStyleSheet()
    elements = []

    title = Paragraph("FEE DEFAULTERS REPORT", styles['Title'])
    elements.append(title)
    elements.append(Spacer(1, 12))

    # 🔥 FULL WIDTH TABLE DATA
    data = [[
        "Class",
        "Student",
        "Student ID",
        "Fee Due",
        "Fee Paid",
        "Pending"
    ]]

    for s in students:
        data.append([
            s.student_class.name,
            s.name,
            s.student_id,
            f"{s.fee_due}",
            f"{s.fee_paid}",
            f"{s.pending}"
        ])

    # 🔥 FORCE FULL WIDTH TABLE
    table = Table(
        data,
        colWidths=[100, 200, 120, 100, 100, 100]  # adjust width per column
    )

    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),

        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),

        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),

        ('FONTSIZE', (0, 0), (-1, -1), 9),

        ('PADDING', (0, 0), (-1, -1), 6),
    ]))

    elements.append(table)

    doc.build(elements)

    return response



@login_required
def generate_receipt_pdf(request, pk):

    fee = get_object_or_404(Fee, id=pk)

    student = fee.student
    school = student.school

    # ================= SAFE HELPER =================
    def safe(value):
        return "" if value is None else str(value)

    # ================= BALANCE =================
    fee_due = getattr(student, "fee_due", 0) or 0
    fee_paid = getattr(student, "fee_paid", 0) or 0
    balance = fee_due - fee_paid

    # ================= RESPONSE =================
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="receipt_{fee.id}.pdf"'

    doc = SimpleDocTemplate(response, pagesize=A4)
    styles = getSampleStyleSheet()
    elements = []

    # ================= HEADER =================
    school_name = safe(getattr(school, "name", "School"))

    school_address = (
        getattr(school, "location", None)
        or getattr(school, "address", None)
        or "N/A"
    )

    elements.append(Paragraph(f"<b>{school_name}</b>", styles["Title"]))
    elements.append(Paragraph(safe(school_address), styles["Normal"]))
    elements.append(Spacer(1, 12))

    elements.append(Paragraph("<b>FEE PAYMENT RECEIPT</b>", styles["Heading2"]))
    elements.append(Spacer(1, 12))

    # ================= STUDENT INFO =================
    data1 = [
        ["Student", safe(student.name)],
        ["Class", safe(getattr(student.student_class, "name", ""))],
        ["Student ID", safe(student.student_id)],
        ["Date Paid", safe(fee.date_paid)],
    ]

    table1 = Table(data1, colWidths=[160, 300])
    table1.setStyle(TableStyle([
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("BACKGROUND", (0,0), (0,-1), colors.lightgrey),
        ("TEXTCOLOR", (0,0), (-1,-1), colors.black),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("PADDING", (0,0), (-1,-1), 6),
    ]))

    elements.append(table1)
    elements.append(Spacer(1, 15))

    # ================= PAYMENT INFO =================
    data2 = [
        ["Category", safe(getattr(fee, "category", "Fee"))],
        ["Amount", f"{fee.amount}"],
        ["Payment Method", safe(fee.payment_method)],
        ["Total", f"{fee.amount}"],
    ]

    table2 = Table(data2, colWidths=[160, 300])
    table2.setStyle(TableStyle([
        ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
        ("BACKGROUND", (0,0), (-1,0), colors.whitesmoke),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("PADDING", (0,0), (-1,-1), 6),
    ]))

    elements.append(table2)
    elements.append(Spacer(1, 15))

    # ================= BALANCE =================
    elements.append(Paragraph(f"<b>Balance:</b> {balance}", styles["Normal"]))
    elements.append(Spacer(1, 20))

    # ================= STAMP =================
    elements.append(Paragraph("Official Stamp: __________________________", styles["Normal"]))

    doc.build(elements)

    return response

@login_required
def student_statement(request, student_id):

    student = get_object_or_404(Student, id=student_id)

    payments = Fee.objects.filter(
        student=student
    ).order_by("-date_paid")

    return render(request, "results/student_statement.html", {
        "student": student,
        "payments": payments
    })


@login_required


@login_required
def export_finance_pdf(request):

    school = request.user.school

    payments = Fee.objects.filter(student__school=school)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="finance_report.pdf"'

    p = canvas.Canvas(response)

    p.setFont("Helvetica-Bold", 14)
    p.drawString(200, 800, "FINANCE REPORT")

    y = 760

    total = 0

    for pmt in payments[:40]:
        line = f"{pmt.date_paid} | {pmt.student.name} | {pmt.amount} | {pmt.payment_method}"
        p.drawString(50, y, line)
        y -= 20
        total += float(pmt.amount)

        if y < 50:
            p.showPage()
            y = 800

    p.drawString(50, y-30, f"TOTAL: {total}")

    p.save()
    return response



from reportlab.platypus import (
    SimpleDocTemplate,
    Table,
    TableStyle,
    Paragraph,
    Spacer
)

from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import letter

from openpyxl import Workbook
from openpyxl.styles import Font


# =========================================
# EXPORT PDF
# =========================================
@login_required
def export_finance_pdf(request):
    if not has_access(request.user, "finance", "export"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    payments = Fee.objects.filter(
        student__school=school
    ).select_related("student", "student__student_class")

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="finance_report.pdf"'

    doc = SimpleDocTemplate(
        response,
        pagesize=letter
    )

    elements = []

    styles = getSampleStyleSheet()

    # ================= TITLE =================
    title = Paragraph(
        "<b>School Finance Report</b>",
        styles['Title']
    )

    elements.append(title)
    elements.append(Spacer(1, 20))

    # ================= TABLE DATA =================
    data = [[
        "Date",
        "Student",
        "Class",
        "Amount",
        "Method"
    ]]

    total = 0

    for p in payments:

        data.append([
            str(p.date_paid),
            p.student.name,
            p.student.student_class.name if p.student.student_class else "-",
            f"KES {p.amount}",
            p.payment_method
        ])

        total += float(p.amount)

    # TOTAL ROW
    data.append([
        "",
        "",
        "",
        "TOTAL",
        f"KES {total}"
    ])

    # ================= TABLE =================
    table = Table(data, colWidths=[90, 130, 90, 90, 90])

    table.setStyle(TableStyle([

        # HEADER
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor("#1e3c72")),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),

        # GRID
        ('GRID', (0, 0), (-1, -1), 1, colors.black),

        # FONT
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),

        # ALIGN
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),

        # PADDING
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),

        # ROW COLORS
        ('BACKGROUND', (0, 1), (-1, -2), colors.beige),

        # TOTAL ROW
        ('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey),

    ]))

    elements.append(table)

    doc.build(elements)

    return response


# =========================================
# EXPORT EXCEL
# =========================================
@login_required
def export_finance_excel(request):
    if not has_access(request.user, "finance", "export"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    payments = Fee.objects.filter(
        student__school=school
    ).select_related("student", "student__student_class")

    wb = Workbook()
    ws = wb.active

    ws.title = "Finance Report"

    # ================= HEADERS =================
    headers = [
        "Date",
        "Student",
        "Class",
        "Amount",
        "Payment Method"
    ]

    ws.append(headers)

    # BOLD HEADERS
    for cell in ws[1]:
        cell.font = Font(bold=True)

    total = 0

    # ================= DATA =================
    for p in payments:

        ws.append([
            str(p.date_paid),
            p.student.name,
            p.student.student_class.name if p.student.student_class else "-",
            float(p.amount),
            p.payment_method
        ])

        total += float(p.amount)

    # ================= TOTAL =================
    ws.append([])
    ws.append([
        "",
        "",
        "TOTAL",
        total,
        ""
    ])

    # AUTO WIDTH
    for column_cells in ws.columns:
        length = max(len(str(cell.value)) if cell.value else 0 for cell in column_cells)
        ws.column_dimensions[column_cells[0].column_letter].width = length + 5

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

    response['Content-Disposition'] = 'attachment; filename="finance_report.xlsx"'

    wb.save(response)

    return response


@login_required
def student_statement(request, student_id):
    if not has_access(request.user, "statement", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    student = get_object_or_404(
        Student,
        id=student_id,
        school=school
    )

    # ================= PAYMENTS =================
    payments = Fee.objects.filter(
        student=student
    ).order_by("date_paid")

    # ================= INVOICES =================
    invoices = Invoice.objects.filter(
        student=student
    ).order_by("created_at")

    # ================= TOTALS =================
    total_paid = payments.aggregate(
        total=Sum("amount")
    )["total"] or 0

    total_billed = invoices.aggregate(
        total=Sum("amount")
    )["total"] or 0

    balance = total_billed - total_paid

    # ================= STATUS =================
    if balance <= 0:
        status = "Cleared"
    elif total_paid > 0:
        status = "Partial"
    else:
        status = "Pending"

    # ================= STATEMENT DATA =================
    statement = []

    running_balance = 0

    # ADD INVOICES
    for invoice in invoices:

        running_balance += float(invoice.amount)

        statement.append({
            "date": invoice.created_at,
            "type": "Invoice",
            "description": f"Invoice #{invoice.invoice_number}",
            "debit": float(invoice.amount),
            "credit": 0,
            "balance": running_balance,
        })

    # ADD PAYMENTS
    for payment in payments:

        running_balance -= float(payment.amount)

        statement.append({
            "date": payment.date_paid,
            "type": "Payment",
            "description": f"Payment via {payment.payment_method}",
            "debit": 0,
            "credit": float(payment.amount),
            "balance": running_balance,
        })

    # SORT BY DATE
    statement = sorted(statement, key=lambda x: x["date"])

    return render(request, "results/student_statement.html", {

        "student": student,
        "payments": payments,
        "statement": statement,

        "total_paid": total_paid,
        "total_billed": total_billed,
        "balance": balance,
        "status": status,

    })



from django.utils.timezone import now


@login_required
def daily_collections(request):

    if not has_access(request.user, "daily", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school
    today = now().date()
    yesterday = today - timedelta(days=1)

    # ================= TODAY COLLECTIONS =================
    collections = Fee.objects.filter(
        date_paid=today,
        student__school=school
    ).select_related("student")

    total_today = collections.aggregate(total=Sum("amount"))["total"] or 0

    # ================= YESTERDAY =================
    total_yesterday = Fee.objects.filter(
        date_paid=yesterday,
        student__school=school
    ).aggregate(total=Sum("amount"))["total"] or 0

    # ================= PAYMENT BREAKDOWN =================
    cash_total = collections.filter(payment_method="Cash").aggregate(total=Sum("amount"))["total"] or 0
    mpesa_total = collections.filter(payment_method="M-Pesa").aggregate(total=Sum("amount"))["total"] or 0
    bank_total = collections.filter(payment_method="Bank").aggregate(total=Sum("amount"))["total"] or 0

    # ================= WEEKLY TREND =================
    week_data = []

    for i in range(6, -1, -1):
        day = today - timedelta(days=i)

        total = Fee.objects.filter(
            date_paid=day,
            student__school=school
        ).aggregate(total=Sum("amount"))["total"] or 0

        week_data.append({
            "date": day.strftime("%a"),
            "total": float(total)
        })

    # ================= PDF EXPORT =================
    if request.GET.get("export") == "pdf":

        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = 'attachment; filename="daily_report.pdf"'

        p = canvas.Canvas(response)

        p.drawString(100, 800, f"DAILY COLLECTION REPORT - {today}")

        y = 750
        for c in collections:
            line = f"{c.student.name} | {c.amount} | {c.payment_method}"
            p.drawString(50, y, line)
            y -= 20

        p.drawString(50, y-40, f"TOTAL: {total_today}")

        p.showPage()
        p.save()

        return response

    return render(request, "results/daily_collections.html", {
        "collections": collections,
        "today": today,

        "total_today": total_today,
        "total_yesterday": total_yesterday,

        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,

        "week_data": week_data,
    })

from datetime import timedelta

@login_required
def payment_methods(request):
    if not has_access(request.user, "payments", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school
    today = now().date()

    # ================= TOTALS BY METHOD =================
    methods = Fee.objects.filter(
        student__school=school
    ).values("payment_method").annotate(
        total_amount=Sum("amount"),
        total_transactions=Count("id")
    )

    # ================= TODAY BREAKDOWN =================
    today_methods = Fee.objects.filter(
        student__school=school,
        date_paid=today
    ).values("payment_method").annotate(
        total=Sum("amount")
    )

    # ================= WEEKLY TREND =================
    week_data = []

    for i in range(6, -1, -1):
        day = today - timedelta(days=i)

        day_data = Fee.objects.filter(
            student__school=school,
            date_paid=day
        ).values("payment_method").annotate(
            total=Sum("amount")
        )

        week_data.append({
            "date": day.strftime("%a"),
            "cash": next((x["total"] for x in day_data if x["payment_method"] == "Cash"), 0) or 0,
            "mpesa": next((x["total"] for x in day_data if x["payment_method"] == "M-Pesa"), 0) or 0,
            "bank": next((x["total"] for x in day_data if x["payment_method"] == "Bank"), 0) or 0,
        })

    # ================= INSIGHTS =================
    cash_total = sum([m["total_amount"] for m in methods if m["payment_method"] == "Cash"])
    mpesa_total = sum([m["total_amount"] for m in methods if m["payment_method"] == "M-Pesa"])
    bank_total = sum([m["total_amount"] for m in methods if m["payment_method"] == "Bank"])

    total_all = (cash_total or 0) + (mpesa_total or 0) + (bank_total or 0)

    return render(request, "results/payment_methods.html", {
        "methods": methods,
        "today_methods": today_methods,
        "week_data": week_data,

        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,
        "total_all": total_all,
    })



@login_required
def ledger_view(request):
    if not has_access(request.user, "ledger", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school
    student_id = request.GET.get("student")

    ledger = []

    # ================= PAYMENTS =================
    payments = Fee.objects.filter(student__school=school)

    if student_id:
        payments = payments.filter(student_id=student_id)

    for p in payments:
        ledger.append({
            "date": timezone.make_aware(
                timezone.datetime.combine(p.date_paid, timezone.datetime.min.time())
            ),
            "student": p.student.name,
            "student_id": p.student.id,
            "type": "PAYMENT",
            "amount": float(p.amount),
            "method": p.payment_method,
            "description": f"Fee Payment via {p.payment_method}",
        })

    # ================= INVOICES =================
    invoices = Invoice.objects.filter(student__school=school)

    if student_id:
        invoices = invoices.filter(student_id=student_id)

    for i in invoices:
        ledger.append({
            "date": i.created_at,
            "student": i.student.name,
            "student_id": i.student.id,
            "type": "INVOICE",
            "amount": float(i.amount),
            "method": "-",
            "description": f"Invoice #{i.invoice_number}",
        })

    # ================= SAFE SORT =================
    ledger = sorted(
        ledger,
        key=lambda x: x["date"].timestamp(),
        reverse=True
    )

    students = Student.objects.filter(school=school)

    return render(request, "results/ledger.html", {
        "ledger": ledger,
        "students": students,
        "selected_student": student_id
    })

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

@login_required
def income_analytics(request):

    if not has_access(request.user, "income", "view"):
        return HttpResponse("Unauthorized", status=403)

    school = request.user.school

    # ---------------- TOTAL INCOME ----------------
    total_income = Fee.objects.filter(
        student__school=school
    ).aggregate(total=Sum("amount"))["total"] or 0

    # ---------------- MONTHLY INCOME ----------------
    monthly = (
        Fee.objects.filter(student__school=school)
        .annotate(month=TruncMonth("date_paid"))
        .values("month")
        .annotate(total=Sum("amount"))
        .order_by("month")
    )

    months = [x["month"].strftime("%Y-%m") for x in monthly]
    totals = [float(x["total"]) for x in monthly]

    # ---------------- PAYMENT METHOD BREAKDOWN ----------------
    method_data = (
        Fee.objects.filter(student__school=school)
        .values("payment_method")
        .annotate(total=Sum("amount"))
    )

    methods = [x["payment_method"] for x in method_data]
    method_totals = [float(x["total"]) for x in method_data]

    # ---------------- CLASS PERFORMANCE (FIXED) ----------------
    class_data = (
        Fee.objects.filter(student__school=school)
        .values("student__student_class__name")   # ✅ FIXED HERE
        .annotate(total=Sum("amount"))
        .order_by("-total")
    )

    class_labels = [
        x["student__student_class__name"] or "Unknown"
        for x in class_data
    ]

    class_totals = [
        float(x["total"])
        for x in class_data
    ]

    # ---------------- FORECAST (SIMPLE AVG) ----------------
    forecast = sum(totals[-3:]) / 3 if len(totals) >= 3 else total_income

    # ---------------- DEFUALTERS (IMPROVED LOGIC) ----------------
    students_with_debt = []

    students = Student.objects.filter(school=school)

    for s in students:
        paid = Fee.objects.filter(student=s).aggregate(
            total=Sum("amount")
        )["total"] or 0

        if paid < (s.fee_due or 0):
            students_with_debt.append(s)

    defaulters = students_with_debt

    return render(request, "results/income_analytics.html", {
        "total_income": total_income,

        "months": months,
        "totals": totals,

        "methods": methods,
        "method_totals": method_totals,

        "class_labels": class_labels,
        "class_totals": class_totals,

        "forecast": forecast,

        "defaulters": defaulters,
    })

from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from .models import Invoice, Student
from .utils.utils import generate_invoice_number
from datetime import date


@login_required
def generate_invoice(request):

    school = request.user.school

    students = Student.objects.filter(school=school)
    invoices = Invoice.objects.filter(school=school).order_by("-created_at")

    # ================= CREATE INVOICE =================
    if request.method == "POST":

        student_id = request.POST.get("student")
        tuition = float(request.POST.get("tuition") or 0)
        transport = float(request.POST.get("transport") or 0)
        other_fees = float(request.POST.get("other_fees") or 0)

        student = Student.objects.get(id=student_id)

        # 🔥 CALCULATE TOTAL AMOUNT
        total_amount = tuition + transport + other_fees

        invoice = Invoice.objects.create(
            student=student,
            school=school,
            invoice_number=generate_invoice_number(),
            tuition=tuition,
            transport=transport,
            other_fees=other_fees,

            amount=total_amount,   # ✅ IMPORTANT FIX (if your model has it)

            paid_amount=0,
            due_date=date.today()
        )

        messages.success(request, "Invoice created successfully!")

        return redirect("generate_invoice")

    return render(request, "results/invoice.html", {
        "all_students": students,
        "invoices": invoices
    })


@login_required
def fee_structure_view(request):
    

    school = request.user.school

    classes = SchoolClass.objects.filter(
        school=school
    )

    structures = FeeStructure.objects.filter(
        school=school
    ).prefetch_related("items").order_by("-academic_year")

    # ================= POST =================
    if request.method == "POST":

        class_id = request.POST.get("student_class")
        term = request.POST.get("term")
        academic_year = request.POST.get("academic_year")

        structure = FeeStructure.objects.create(
            school=school,
            student_class_id=class_id,
            term=term,
            academic_year=academic_year,
            is_active=True
        )

        item_names = request.POST.getlist("item_name[]")
        item_amounts = request.POST.getlist("item_amount[]")

        for name, amount in zip(item_names, item_amounts):

            if name and amount:

                FeeItem.objects.create(
                    fee_structure=structure,
                    item_name=name,
                    amount=amount
                )

        messages.success(
            request,
            "Fee structure created successfully!"
        )

        return redirect("fee_structure")

    return render(
        request,
        "results/fee_structure.html",
        {
            "classes": classes,
            "structures": structures,
        }
    )



from .models import ModulePermission, User


@login_required
def save_permissions(request):

    if request.method != "POST":
        return HttpResponse("Invalid request", status=400)

    # ================= GET USER =================
    user_id = request.POST.get("user_id")

    if not user_id:
        messages.error(request, "No user selected")
        return redirect("defaulters_view")

    target_user = get_object_or_404(User, id=user_id)

    # ================= LOOP MODULES =================
    for code, label in ModulePermission.MODULES:

        can_view = request.POST.get(f"{code}_view") == "on"
        can_edit = request.POST.get(f"{code}_edit") == "on"

        ModulePermission.objects.update_or_create(
            user=target_user,
            module=code,
            defaults={
                "can_view": can_view,
                "can_edit": can_edit
            }
        )

    messages.success(request, f"Permissions updated for {target_user.username}")

    return redirect("defaulters_view")