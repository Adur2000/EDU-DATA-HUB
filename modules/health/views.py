"""
Module 4: Integrated Health & Medical Records System — Views
Function-based, school-scoped, gated with @login_required + @subscription_required.
"""
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.http import HttpResponse
from django.template.loader import get_template
from django.utils import timezone
from django.db.models import Count, Q, Avg

try:
    from xhtml2pdf import pisa
    PISA_AVAILABLE = True
except ImportError:
    PISA_AVAILABLE = False

from results.decorators import subscription_required
from results.models import School, Student, User

from .models import (
    HealthPassport, Allergy, ChronicCondition, Immunization, GrowthMetric,
    ClinicVisit, Prescription, MedicationInventory, ConsentForm,
    WellnessCheckIn, CounselorAppointment, AnonymousReport,
)


def get_school(request):
    """The requester's tenant school (delegates to results.tenant).

    A school-linked account is always pinned to its own school; only an
    account with no school may read across tenants.
    """
    from results.tenant import user_school_only

    return user_school_only(request.user)


def _scoped_student(pk, school):
    """Fetch a student constrained to the requester's school.

    Control Tower users may target any student (they manage all schools);
    everyone else can only reach students of their own school.
    """
    if school:
        return get_object_or_404(Student, pk=pk, school=school)
    return get_object_or_404(Student, pk=pk)


def _school_object(request, model, pk):
    """Fetch a record that carries its own ``school`` FK.

    A school account can never read or mutate another tenant's record by
    guessing its primary key; Control Tower (school is None) can reach any.
    """
    school = get_school(request)
    qs = model.objects.all()
    if school is not None:
        qs = qs.filter(school=school)
    return get_object_or_404(qs, pk=pk)


def _passport(request, pk):
    return _school_object(request, HealthPassport, pk)


def _passport_child(request, model, pk):
    """Fetch a passport child record (allergy, condition, …) by its parent."""
    school = get_school(request)
    qs = model.objects.all()
    if school is not None:
        qs = qs.filter(passport__school=school)
    return get_object_or_404(qs, pk=pk)


# ─── DASHBOARD ───────────────────────────────────────────────────────────────

@require_perm("can_access_health")
@login_required
@subscription_required
def dashboard(request):
    school = get_school(request)
    today = timezone.now().date()

    if school:
        passports = HealthPassport.objects.filter(school=school).select_related("student")
        visits = ClinicVisit.objects.filter(school=school).select_related("student", "attending_staff")
        medication = MedicationInventory.objects.filter(school=school)
        checkins = WellnessCheckIn.objects.filter(school=school).select_related("student")
        appointments = CounselorAppointment.objects.filter(school=school).select_related("student", "counselor")
        reports = AnonymousReport.objects.filter(school=school)
        consents = ConsentForm.objects.filter(school=school).select_related("student")
        students = Student.objects.filter(school=school)
        staff_users = User.objects.filter(school=school)
    else:
        passports = HealthPassport.objects.all().select_related("student")
        visits = ClinicVisit.objects.all().select_related("student", "attending_staff")
        medication = MedicationInventory.objects.all()
        checkins = WellnessCheckIn.objects.all().select_related("student")
        appointments = CounselorAppointment.objects.all().select_related("student", "counselor")
        reports = AnonymousReport.objects.all()
        consents = ConsentForm.objects.all().select_related("student")
        students = Student.objects.all()
        staff_users = User.objects.all()

    # ── KPIs ──
    total_passports = passports.count()
    today_visits = visits.filter(visit_datetime__date=today).count()
    low_stock_count = sum(1 for m in medication if m.is_low_stock)
    expiring_soon_count = sum(1 for m in medication if m.expiry_soon)
    flagged_checkins = checkins.filter(flagged_for_followup=True, reviewed_by__isnull=True).count()
    new_reports = reports.filter(status="new").count()
    upcoming_appointments = appointments.filter(
        appointment_datetime__date__gte=today, status="scheduled"
    ).count()
    overdue_followups = visits.filter(
        follow_up_date__lt=today, follow_up_done=False
    ).exclude(follow_up_date__isnull=True).count()

    # ── Recent data for tabs ──
    recent_visits = visits.order_by("-visit_datetime")[:20]
    low_stock_meds = [m for m in medication if m.is_low_stock or m.expiry_soon]
    flagged_wellness = checkins.filter(flagged_for_followup=True).order_by("-date")[:15]
    pending_appointments = appointments.filter(status="scheduled").order_by("appointment_datetime")[:15]
    new_anonymous = reports.filter(status="new").order_by("-date_submitted")[:10]
    students_without_passport = students.exclude(
        id__in=passports.values_list("student_id", flat=True)
    )

    # ── Ailment trend (top 5 diagnoses from visits last 30 days) ──
    from datetime import timedelta
    thirty_days_ago = today - timedelta(days=30)
    recent_diagnoses = (
        visits.filter(visit_datetime__date__gte=thirty_days_ago)
        .exclude(diagnosis="")
        .values("diagnosis")
        .annotate(count=Count("id"))
        .order_by("-count")[:5]
    )

    context = {
        "school": school,
        "today": today,
        # KPIs
        "total_passports": total_passports,
        "today_visits": today_visits,
        "low_stock_count": low_stock_count,
        "expiring_soon_count": expiring_soon_count,
        "flagged_checkins": flagged_checkins,
        "new_reports": new_reports,
        "upcoming_appointments": upcoming_appointments,
        "overdue_followups": overdue_followups,
        # Tab data
        "passports": passports.order_by("student__name")[:30],
        "recent_visits": recent_visits,
        "medication": medication.order_by("name"),
        "low_stock_meds": low_stock_meds,
        "flagged_wellness": flagged_wellness,
        "pending_appointments": pending_appointments,
        "new_anonymous": new_anonymous,
        "consents": consents.order_by("-date_signed")[:20],
        "recent_diagnoses": recent_diagnoses,
        "students": students,
        "staff_users": staff_users,
        "students_without_passport": students_without_passport,
        "urgency_visits": visits.filter(urgency__in=["urgent", "emergency"]).order_by("-visit_datetime")[:10],
    }
    return render(request, "health/dashboard.html", context)


# ─── HEALTH PASSPORT ─────────────────────────────────────────────────────────

@login_required
@subscription_required
def passport_create(request, student_pk):
    school = get_school(request)
    student = _scoped_student(student_pk, school)

    if hasattr(student, "health_passport"):
        return redirect("module_health:passport_detail", pk=student.health_passport.pk)

    if request.method == "POST":
        passport = HealthPassport.objects.create(
            school=school or student.school,
            student=student,
            blood_type=request.POST.get("blood_type", "unknown"),
            emergency_contact_name=request.POST.get("emergency_contact_name", ""),
            emergency_contact_phone=request.POST.get("emergency_contact_phone", ""),
            emergency_contact_relationship=request.POST.get("emergency_contact_relationship", ""),
            general_notes=request.POST.get("general_notes", ""),
            created_by=request.user,
        )
        messages.success(request, f"Health passport created for {student.name}.")
        return redirect("module_health:passport_detail", pk=passport.pk)

    return redirect("module_health:dashboard")


@login_required
@subscription_required
def passport_detail(request, pk):
    school = get_school(request)
    passport = (get_object_or_404(HealthPassport, pk=pk)
                if school is None else get_object_or_404(HealthPassport, pk=pk, school=school))
    context = {
        "passport": passport,
        "school": school,
        "allergies": passport.allergies.all(),
        "conditions": passport.chronic_conditions.all(),
        "immunizations": passport.immunizations.all(),
        "growth_metrics": passport.growth_metrics.all(),
        "visits": ClinicVisit.objects.filter(student=passport.student).order_by("-visit_datetime")[:10],
        "wellness": WellnessCheckIn.objects.filter(student=passport.student).order_by("-date")[:10],
    }
    return render(request, "health/passport_detail.html", context)


@login_required
@subscription_required
def passport_edit(request, pk):
    school = get_school(request)
    passport = (get_object_or_404(HealthPassport, pk=pk)
                if school is None else get_object_or_404(HealthPassport, pk=pk, school=school))

    if request.method == "POST":
        passport.blood_type = request.POST.get("blood_type", passport.blood_type)
        passport.emergency_contact_name = request.POST.get("emergency_contact_name", "")
        passport.emergency_contact_phone = request.POST.get("emergency_contact_phone", "")
        passport.emergency_contact_relationship = request.POST.get("emergency_contact_relationship", "")
        passport.general_notes = request.POST.get("general_notes", "")
        passport.save()
        messages.success(request, "Health passport updated.")
        return redirect("module_health:passport_detail", pk=passport.pk)

    return redirect("module_health:dashboard")


# ─── ALLERGIES ───────────────────────────────────────────────────────────────

@login_required
@subscription_required
def allergy_add(request, passport_pk):
    passport = _passport(request, passport_pk)
    if request.method == "POST":
        Allergy.objects.create(
            passport=passport,
            allergy_type=request.POST.get("allergy_type"),
            description=request.POST.get("description"),
            severity=request.POST.get("severity"),
            reactions=request.POST.get("reactions", ""),
            emergency_protocol=request.POST.get("emergency_protocol", ""),
        )
        messages.success(request, "Allergy record added.")
    return redirect("module_health:passport_detail", pk=passport_pk)


@login_required
@subscription_required
def allergy_delete(request, pk):
    allergy = _passport_child(request, Allergy, pk)
    passport_pk = allergy.passport.pk
    if request.method == "POST":
        allergy.delete()
        messages.success(request, "Allergy record removed.")
    return redirect("module_health:passport_detail", pk=passport_pk)


# ─── CHRONIC CONDITIONS ───────────────────────────────────────────────────────

@login_required
@subscription_required
def condition_add(request, passport_pk):
    passport = _passport(request, passport_pk)
    if request.method == "POST":
        ChronicCondition.objects.create(
            passport=passport,
            condition_type=request.POST.get("condition_type"),
            condition_name=request.POST.get("condition_name", ""),
            management_plan=request.POST.get("management_plan", ""),
            current_medication=request.POST.get("current_medication", ""),
            doctor_name=request.POST.get("doctor_name", ""),
            doctor_contact=request.POST.get("doctor_contact", ""),
        )
        messages.success(request, "Condition record added.")
    return redirect("module_health:passport_detail", pk=passport_pk)


@login_required
@subscription_required
def condition_delete(request, pk):
    condition = _passport_child(request, ChronicCondition, pk)
    passport_pk = condition.passport.pk
    if request.method == "POST":
        condition.delete()
        messages.success(request, "Condition record removed.")
    return redirect("module_health:passport_detail", pk=passport_pk)


# ─── IMMUNIZATIONS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def immunization_add(request, passport_pk):
    passport = _passport(request, passport_pk)
    if request.method == "POST":
        Immunization.objects.create(
            passport=passport,
            vaccine_name=request.POST.get("vaccine_name"),
            date_administered=request.POST.get("date_administered"),
            next_due_date=request.POST.get("next_due_date") or None,
            batch_number=request.POST.get("batch_number", ""),
            administered_by=request.POST.get("administered_by", ""),
            venue=request.POST.get("venue", ""),
            notes=request.POST.get("notes", ""),
        )
        messages.success(request, "Immunization record added.")
    return redirect("module_health:passport_detail", pk=passport_pk)


@login_required
@subscription_required
def immunization_delete(request, pk):
    immunization = _passport_child(request, Immunization, pk)
    passport_pk = immunization.passport.pk
    if request.method == "POST":
        immunization.delete()
        messages.success(request, "Immunization record removed.")
    return redirect("module_health:passport_detail", pk=passport_pk)


# ─── GROWTH METRICS ──────────────────────────────────────────────────────────

@login_required
@subscription_required
def growth_add(request, passport_pk):
    passport = _passport(request, passport_pk)
    if request.method == "POST":
        GrowthMetric.objects.create(
            passport=passport,
            date_recorded=request.POST.get("date_recorded"),
            height_cm=request.POST.get("height_cm") or None,
            weight_kg=request.POST.get("weight_kg") or None,
            percentile_notes=request.POST.get("percentile_notes", ""),
            recorded_by=request.user,
        )
        messages.success(request, "Growth record added.")
    return redirect("module_health:passport_detail", pk=passport_pk)


@login_required
@subscription_required
def growth_delete(request, pk):
    metric = _passport_child(request, GrowthMetric, pk)
    passport_pk = metric.passport.pk
    if request.method == "POST":
        metric.delete()
        messages.success(request, "Growth record removed.")
    return redirect("module_health:passport_detail", pk=passport_pk)


# ─── CLINIC VISITS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def visit_add(request):
    school = get_school(request)
    if request.method == "POST":
        visit = ClinicVisit.objects.create(
            school=school,
            student=_scoped_student(request.POST.get("student_id"), school),
            visit_datetime=request.POST.get("visit_datetime") or timezone.now(),
            symptoms=request.POST.get("symptoms", ""),
            temperature_celsius=request.POST.get("temperature_celsius") or None,
            pulse_bpm=request.POST.get("pulse_bpm") or None,
            blood_pressure=request.POST.get("blood_pressure", ""),
            urgency=request.POST.get("urgency", "non_urgent"),
            diagnosis=request.POST.get("diagnosis", ""),
            treatment_given=request.POST.get("treatment_given", ""),
            doctor_notes=request.POST.get("doctor_notes", ""),
            attending_staff=request.user,
            follow_up_date=request.POST.get("follow_up_date") or None,
            notification_note=request.POST.get("notification_note", ""),
        )
        messages.success(request, f"Clinic visit logged for {visit.student.name}.")
        return redirect("module_health:dashboard")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def visit_detail(request, pk):
    school = get_school(request)
    visit = (get_object_or_404(ClinicVisit, pk=pk)
             if school is None else get_object_or_404(ClinicVisit, pk=pk, school=school))
    context = {
        "visit": visit,
        "prescriptions": visit.prescriptions.all(),
    }
    return render(request, "health/visit_detail.html", context)


@login_required
@subscription_required
def visit_edit(request, pk):
    school = get_school(request)
    visit = (get_object_or_404(ClinicVisit, pk=pk)
             if school is None else get_object_or_404(ClinicVisit, pk=pk, school=school))
    if request.method == "POST":
        visit.diagnosis = request.POST.get("diagnosis", visit.diagnosis)
        visit.treatment_given = request.POST.get("treatment_given", visit.treatment_given)
        visit.doctor_notes = request.POST.get("doctor_notes", visit.doctor_notes)
        visit.urgency = request.POST.get("urgency", visit.urgency)
        fu = request.POST.get("follow_up_date")
        visit.follow_up_date = fu or visit.follow_up_date
        visit.follow_up_done = request.POST.get("follow_up_done") == "on"
        visit.parent_notified = request.POST.get("parent_notified") == "on"
        visit.save()
        messages.success(request, "Visit record updated.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def visit_delete(request, pk):
    school = get_school(request)
    visit = (get_object_or_404(ClinicVisit, pk=pk)
             if school is None else get_object_or_404(ClinicVisit, pk=pk, school=school))
    if request.method == "POST":
        visit.delete()
        messages.success(request, "Visit record deleted.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def prescription_add(request, visit_pk):
    school = get_school(request)
    visit = (get_object_or_404(ClinicVisit, pk=visit_pk)
             if school is None else get_object_or_404(ClinicVisit, pk=visit_pk, school=school))
    if request.method == "POST":
        Prescription.objects.create(
            visit=visit,
            medication_name=request.POST.get("medication_name"),
            dosage=request.POST.get("dosage", ""),
            frequency=request.POST.get("frequency", ""),
            duration_days=request.POST.get("duration_days") or None,
            notes=request.POST.get("notes", ""),
        )
        messages.success(request, "Prescription added.")
    return redirect("module_health:visit_detail", pk=visit_pk)


# ─── MEDICATION INVENTORY ─────────────────────────────────────────────────────

@login_required
@subscription_required
def medication_add(request):
    school = get_school(request)
    if request.method == "POST":
        MedicationInventory.objects.create(
            school=school,
            name=request.POST.get("name"),
            quantity=request.POST.get("quantity", 0),
            unit=request.POST.get("unit", "tablets"),
            expiry_date=request.POST.get("expiry_date") or None,
            manufacturer=request.POST.get("manufacturer", ""),
            reorder_level=request.POST.get("reorder_level", 10),
            location=request.POST.get("location", ""),
            notes=request.POST.get("notes", ""),
        )
        messages.success(request, "Medication added to inventory.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def medication_edit(request, pk):
    school = get_school(request)
    med = (get_object_or_404(MedicationInventory, pk=pk)
           if school is None else get_object_or_404(MedicationInventory, pk=pk, school=school))
    if request.method == "POST":
        med.name = request.POST.get("name", med.name)
        med.quantity = request.POST.get("quantity", med.quantity)
        med.unit = request.POST.get("unit", med.unit)
        med.expiry_date = request.POST.get("expiry_date") or med.expiry_date
        med.manufacturer = request.POST.get("manufacturer", med.manufacturer)
        med.reorder_level = request.POST.get("reorder_level", med.reorder_level)
        med.location = request.POST.get("location", med.location)
        med.notes = request.POST.get("notes", med.notes)
        med.save()
        messages.success(request, f"{med.name} updated.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def medication_delete(request, pk):
    med = _school_object(request, MedicationInventory, pk)
    if request.method == "POST":
        name = med.name
        med.delete()
        messages.success(request, f"{name} removed from inventory.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def medication_restock(request, pk):
    med = _school_object(request, MedicationInventory, pk)
    if request.method == "POST":
        qty = int(request.POST.get("quantity", 0))
        med.quantity += qty
        med.save()
        messages.success(request, f"Restocked {med.name} by {qty} {med.unit}.")
    return redirect("module_health:dashboard")


# ─── CONSENT FORMS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def consent_add(request):
    if request.method == "POST":
        from results.tenant import resolve_request_school

        # Never trust a browser-supplied school id: school users are pinned
        # to their own school, and only Control Tower may name one.
        school = resolve_request_school(request, request.POST.get("school_id"))
        ConsentForm.objects.create(
            school=school,
            student=_scoped_student(request.POST.get("student_id"), school),
            form_type=request.POST.get("form_type"),
            date_signed=request.POST.get("date_signed"),
            signed_by=request.POST.get("signed_by", ""),
            relationship=request.POST.get("relationship", ""),
            notes=request.POST.get("notes", ""),
            created_by=request.user,
        )
        messages.success(request, "Consent form recorded.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def consent_delete(request, pk):
    form = _school_object(request, ConsentForm, pk)
    if request.method == "POST":
        form.delete()
        messages.success(request, "Consent form removed.")
    return redirect("module_health:dashboard")


# ─── WELLNESS CHECK-INS ───────────────────────────────────────────────────────

@login_required
@subscription_required
def wellness_add(request):
    if request.method == "POST":
        from results.tenant import resolve_request_school

        school = resolve_request_school(request, request.POST.get("school_id"))
        WellnessCheckIn.objects.create(
            school=school,
            student=_scoped_student(request.POST.get("student_id"), school),
            date=request.POST.get("date") or timezone.now().date(),
            mood=request.POST.get("mood", "okay"),
            phq2_q1=int(request.POST.get("phq2_q1", 0)),
            phq2_q2=int(request.POST.get("phq2_q2", 0)),
            energy_level=int(request.POST.get("energy_level", 5)),
            notes=request.POST.get("notes", ""),
        )
        messages.success(request, "Wellness check-in recorded.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def wellness_delete(request, pk):
    checkin = _school_object(request, WellnessCheckIn, pk)
    if request.method == "POST":
        checkin.delete()
        messages.success(request, "Check-in removed.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def wellness_review(request, pk):
    checkin = _school_object(request, WellnessCheckIn, pk)
    if request.method == "POST":
        checkin.reviewed_by = request.user
        checkin.flagged_for_followup = False
        checkin.save()
        messages.success(request, f"Check-in for {checkin.student.name} marked as reviewed.")
    return redirect("module_health:dashboard")


# ─── COUNSELOR APPOINTMENTS ───────────────────────────────────────────────────

@login_required
@subscription_required
def appointment_add(request):
    if request.method == "POST":
        from results.tenant import resolve_request_school

        school = resolve_request_school(request, request.POST.get("school_id"))
        CounselorAppointment.objects.create(
            school=school,
            student=_scoped_student(request.POST.get("student_id"), school),
            counselor=request.user,
            appointment_datetime=request.POST.get("appointment_datetime"),
            status="scheduled",
        )
        messages.success(request, "Appointment scheduled.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def appointment_complete(request, pk):
    appt = _school_object(request, CounselorAppointment, pk)
    if request.method == "POST":
        appt.status = "completed"
        appt.session_notes = request.POST.get("session_notes", "")
        appt.action_plan = request.POST.get("action_plan", "")
        appt.follow_up_required = request.POST.get("follow_up_required") == "on"
        appt.save()
        messages.success(request, "Appointment marked complete.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def appointment_delete(request, pk):
    appt = _school_object(request, CounselorAppointment, pk)
    if request.method == "POST":
        appt.delete()
        messages.success(request, "Appointment removed.")
    return redirect("module_health:dashboard")


# ─── ANONYMOUS REPORTS ────────────────────────────────────────────────────────

# ─── PDF EXPORT ──────────────────────────────────────────────────────────────

@login_required
@subscription_required
def passport_pdf(request, pk):
    passport = _passport(request, pk)
    visits = ClinicVisit.objects.filter(student=passport.student).order_by("-visit_datetime")[:10]
    from .models import Prescription
    recent_prescriptions = Prescription.objects.filter(
        visit__student=passport.student
    ).select_related("visit").order_by("-visit__visit_datetime")[:10]

    context = {
        "passport": passport,
        "allergies": passport.allergies.all(),
        "conditions": passport.chronic_conditions.all(),
        "immunizations": passport.immunizations.all(),
        "growth_metrics": passport.growth_metrics.all(),
        "visits": visits,
        "recent_prescriptions": recent_prescriptions,
        "generated_date": timezone.now().strftime("%d %B %Y %H:%M"),
    }

    template = get_template("health/passport_pdf.html")
    html = template.render(context, request)

    response = HttpResponse(content_type="application/pdf")
    filename = f"health_passport_{passport.student.student_id}.pdf"
    response["Content-Disposition"] = f'attachment; filename="{filename}"'

    if PISA_AVAILABLE:
        pisa_status = pisa.CreatePDF(html, dest=response, encoding="UTF-8")
        if pisa_status.err:
            return HttpResponse("Error generating PDF. Please try again.", status=500)
        return response

    # Fallback: return HTML if pisa unavailable
    return HttpResponse(html, content_type="text/html")


@login_required
def anonymous_report_add(request):
    """No subscription gate — any logged-in user can submit."""
    school = get_school(request)
    if request.method == "POST":
        school_obj = school
        # Never guess a tenant: a user with no school cannot file a report
        # into another school's record book.
        if school_obj:
            AnonymousReport.objects.create(
                school=school_obj,
                category=request.POST.get("category", "other"),
                content=request.POST.get("content", ""),
            )
            messages.success(request, "Report submitted anonymously.")
    return redirect("module_health:dashboard")


@login_required
@subscription_required
def anonymous_report_review(request, pk):
    report = _school_object(request, AnonymousReport, pk)
    if request.method == "POST":
        report.status = request.POST.get("status", "under_review")
        report.admin_notes = request.POST.get("admin_notes", "")
        report.reviewed_by = request.user
        report.reviewed_at = timezone.now()
        report.save()
        messages.success(request, "Report updated.")
    return redirect("module_health:dashboard")
