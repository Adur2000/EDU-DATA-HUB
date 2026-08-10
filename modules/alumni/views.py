"""Module 9: Alumni Management & Fundraising — views.

Follows the same conventions as modules/sports: every per-school view is
scoped via school=, superusers fall back to the first school, and each view
is gated by login + a valid school subscription.
"""
import json
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.db.models import Avg, Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from xhtml2pdf import pisa

from results.decorators import subscription_required
from results.models import School, Student, Teacher
from results.utils.school import get_school

from .models import (
    Alumni, AlumniCareer, AlumniContact, AlumniEducation, AlumniPhoto, AlumniStory,
    CareerEvent, Donation, DonationCampaign, DonorRecognition, HallOfFame,
    InternshipReferral, JobOpportunity, MentorMenteeMatch, MentorshipFeedback,
    MentorshipProgram, MentorshipSession, Newsletter, NewsletterRecipient, Pledge,
    Reunion, ReunionRSVP, SchoolHistoryEvent, Survey, SurveyResponse, YearbookEntry,
)
from .services import (
    handle_stk_callback, match_mentors, notify, process_mpesa_stk_push, query_stk_status,
    record_donation, send_newsletter,
)

INDUSTRY_CHOICES = AlumniCareer._meta.get_field("industry").choices
PURPOSE_CHOICES = DonationCampaign._meta.get_field("purpose").choices


def alumni_gate(view_func):
    return login_required(subscription_required(view_func))


def school_for(request):
    return get_school(request.user)


def scoped(queryset, school):
    return queryset if school is None else queryset.filter(school=school)


def school_or_first(request):
    school = school_for(request)
    if not school and request.user.is_superuser:
        school = School.objects.first()
    return school


def _alumni(school):
    return Alumni.objects.filter(school=school).order_by("-graduation_year", "name") if school \
        else Alumni.objects.all().order_by("-graduation_year", "name")


def _students(school):
    return Student.objects.filter(school=school).order_by("name") if school else Student.objects.all().order_by("name")


def _teachers(school):
    return Teacher.objects.filter(school=school).order_by("full_name") if school else Teacher.objects.all().order_by("full_name")


# =========================================================
# DASHBOARD
# =========================================================
@require_perm("can_access_alumni")
@alumni_gate
def dashboard(request):
    school = school_or_first(request)
    alumni = _alumni(school)
    verified = alumni.filter(verification_status__in=["student_id", "teacher", "admin"])
    campaigns = scoped(DonationCampaign.objects.filter(is_active=True), school)
    donations = scoped(Donation.objects.all(), school)
    raised = donations.filter(status="paid").aggregate(t=Sum("amount"))["t"] or 0
    active_matches = scoped(MentorMenteeMatch.objects.filter(status="active"), school)
    featured = alumni.filter(is_featured=True)[:6]
    recent_donations = donations.select_related("alumni", "campaign")[:8]
    upcoming_reunions = scoped(Reunion.objects.filter(date__gte=date.today()), school)[:5]
    upcoming_events = scoped(CareerEvent.objects.filter(date__gte=date.today()), school)[:5]
    recent_stories = scoped(AlumniStory.objects.filter(is_published=True), school)[:4]

    # Demographic mini-bars (alumni per graduation decade)
    decades = {}
    for a in alumni:
        d = f"{(a.graduation_year // 10) * 10}s"
        decades[d] = decades.get(d, 0) + 1
    year_data = sorted(decades.items())
    max_decade = max((v for _, v in year_data), default=0)

    ctx = {
        "school": school,
        "alumni_count": alumni.count(),
        "verified_count": verified.count(),
        "raised": raised,
        "campaigns": campaigns,
        "campaign_count": campaigns.count(),
        "active_match_count": active_matches.count(),
        "reunion_rsvps": sum(r.rsvp_count for r in scoped(Reunion.objects.all(), school)),
        "featured": featured,
        "recent_donations": recent_donations,
        "upcoming_reunions": upcoming_reunions,
        "upcoming_events": upcoming_events,
        "recent_stories": recent_stories,
        "year_data": year_data,
        "max_decade": max_decade,
    }
    return render(request, "alumni/dashboard.html", ctx)


# =========================================================
# ALUMNI DATABASE
# =========================================================
@alumni_gate
def alumni_list(request):
    school = school_or_first(request)
    qs = _alumni(school).select_related("student")

    q = request.GET.get("q", "").strip()
    year = request.GET.get("year", "").strip()
    location = request.GET.get("location", "").strip()
    industry = request.GET.get("industry", "").strip()

    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(former_student_id__icontains=q) | Q(email__icontains=q))
    if year:
        qs = qs.filter(graduation_year=year)
    if location:
        qs = qs.filter(current_location__icontains=location)
    if industry:
        qs = qs.filter(careers__industry=industry)

    years = Alumni.objects.filter(school=school).values_list("graduation_year", flat=True).distinct().order_by("-graduation_year") if school \
        else Alumni.objects.values_list("graduation_year", flat=True).distinct().order_by("-graduation_year")

    ctx = {
        "school": school,
        "alumni": qs.distinct(),
        "years": list(years),
        "industry_choices": INDUSTRY_CHOICES,
        "filters": {"q": q, "year": year, "location": location, "industry": industry},
    }
    return render(request, "alumni/alumni.html", ctx)


@alumni_gate
def alumni_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        if not name:
            messages.error(request, "Name is required.")
            return redirect("module_alumni:alumni_list")
        try:
            grad_year = int(request.POST.get("graduation_year") or date.today().year)
        except ValueError:
            grad_year = date.today().year
        alumni = Alumni.objects.create(
            school=school,
            name=name,
            former_student_id=request.POST.get("former_student_id", "").strip(),
            graduation_year=grad_year,
            former_class=request.POST.get("former_class", "").strip(),
            email=request.POST.get("email", "").strip(),
            phone=request.POST.get("phone", "").strip(),
            current_location=request.POST.get("current_location", "").strip(),
            linkedin=request.POST.get("linkedin", "").strip(),
            bio=request.POST.get("bio", "").strip(),
            milestones=request.POST.get("milestones", "").strip(),
            show_email=request.POST.get("show_email") == "on",
            show_phone=request.POST.get("show_phone") == "on",
            show_location=request.POST.get("show_location") != "off",
            show_career=request.POST.get("show_career") != "off",
            show_education=request.POST.get("show_education") != "off",
            newsletter_opt_in=request.POST.get("newsletter_opt_in") != "off",
        )
        # Optional first education / career rows
        institution = request.POST.get("institution", "").strip()
        if institution:
            AlumniEducation.objects.create(
                alumni=alumni, institution=institution,
                course=request.POST.get("course", "").strip(),
                year_graduated=request.POST.get("edu_year") or None,
            )
        employer = request.POST.get("employer", "").strip()
        if employer:
            AlumniCareer.objects.create(
                alumni=alumni, employer=employer,
                job_title=request.POST.get("job_title", "").strip(),
                industry=request.POST.get("industry", "other"),
            )
        notify(request.user, school, f"🎓 New alumni record added: {alumni.name} ({alumni.graduation_year}).")
        messages.success(request, f"Alumni {alumni.name} added.")
        return redirect("module_alumni:alumni_detail", alumni_id=alumni.id)

    ctx = {
        "school": school,
        "industry_choices": INDUSTRY_CHOICES,
        "default_year": date.today().year,
    }
    return render(request, "alumni/alumni_form.html", ctx)


@alumni_gate
def alumni_detail(request, alumni_id):
    school = school_or_first(request)
    alumni = get_object_or_404(scoped(Alumni.objects.select_related("student", "verified_by"), school), id=alumni_id)
    ctx = {
        "school": school,
        "alumni": alumni,
        "educations": alumni.educations.all(),
        "careers": alumni.careers.all(),
        "contacts": alumni.contacts.all(),
        "donations": alumni.donations.all(),
        "stories": alumni.stories.all(),
        "hall_entries": alumni.hall_of_fame_entries.all(),
    }
    return render(request, "alumni/alumni_detail.html", ctx)


@alumni_gate
def alumni_edit(request, alumni_id):
    school = school_or_first(request)
    alumni = get_object_or_404(scoped(Alumni.objects.all(), school), id=alumni_id)
    if request.method == "POST":
        alumni.former_student_id = request.POST.get("former_student_id", alumni.former_student_id).strip()
        alumni.current_location = request.POST.get("current_location", alumni.current_location).strip()
        alumni.linkedin = request.POST.get("linkedin", alumni.linkedin).strip()
        alumni.bio = request.POST.get("bio", alumni.bio).strip()
        alumni.milestones = request.POST.get("milestones", alumni.milestones).strip()
        alumni.show_email = request.POST.get("show_email") == "on"
        alumni.show_phone = request.POST.get("show_phone") == "on"
        alumni.show_location = request.POST.get("show_location") != "off"
        alumni.show_career = request.POST.get("show_career") != "off"
        alumni.show_education = request.POST.get("show_education") != "off"
        alumni.newsletter_opt_in = request.POST.get("newsletter_opt_in") != "off"
        alumni.is_featured = request.POST.get("is_featured") == "on"
        alumni.save()
        messages.success(request, "Profile updated.")
        return redirect("module_alumni:alumni_detail", alumni_id=alumni.id)
    ctx = {"school": school, "alumni": alumni}
    return render(request, "alumni/alumni_form.html", ctx)


@alumni_gate
def alumni_verify(request, alumni_id):
    school = school_or_first(request)
    alumni = get_object_or_404(scoped(Alumni.objects.all(), school), id=alumni_id)
    if request.method == "POST":
        method = request.POST.get("method", "teacher")
        teacher_id = request.POST.get("verified_by") or None
        notes = request.POST.get("verification_notes", "").strip()
        if method == "student_id":
            sid = request.POST.get("former_student_id", alumni.former_student_id).strip()
            match = Student.objects.filter(school=school, student_id=sid).first()
            if match:
                alumni.student = match
                alumni.former_student_id = sid
                alumni.verification_status = "student_id"
                alumni.verification_notes = notes or f"Verified against student ID {sid}"
                alumni.save()
                messages.success(request, f"Verified via old student ID {sid}.")
            else:
                messages.error(request, f"No current student found with ID '{sid}'. Try teacher verification.")
        else:
            teacher = Teacher.objects.filter(id=teacher_id).first() if teacher_id else \
                Teacher.objects.filter(user=request.user).first()
            alumni.verified_by = teacher
            alumni.verification_status = "teacher"
            alumni.verification_notes = notes or "Verified by a teacher"
            alumni.save()
            messages.success(request, "Verified by teacher.")
        notify(request.user, school, f"✅ Alumni verified: {alumni.name} ({alumni.get_verification_status_display()}).")
        return redirect("module_alumni:alumni_detail", alumni_id=alumni.id)
    ctx = {
        "school": school,
        "alumni": alumni,
        "teachers": _teachers(school),
    }
    return render(request, "alumni/alumni_verify.html", ctx)


# =========================================================
# ENGAGEMENT & COMMUNICATION
# =========================================================
@alumni_gate
def engagement(request):
    school = school_or_first(request)
    ctx = {
        "school": school,
        "newsletters": scoped(Newsletter.objects.all(), school),
        "reunions": scoped(Reunion.objects.all(), school),
        "surveys": scoped(Survey.objects.all(), school),
        "stories": scoped(AlumniStory.objects.all(), school),
        "jobs": scoped(JobOpportunity.objects.all(), school),
        "alumni_list": _alumni(school),
    }
    return render(request, "alumni/engagement.html", ctx)


@alumni_gate
def newsletter_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        newsletter = Newsletter.objects.create(
            school=school, title=request.POST.get("title", "").strip(),
            subject=request.POST.get("subject", "").strip(),
            body=request.POST.get("body", "").strip(),
            created_by=request.user,
        )
        messages.success(request, f"Newsletter '{newsletter.title}' drafted.")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def newsletter_send(request, newsletter_id):
    school = school_or_first(request)
    newsletter = get_object_or_404(scoped(Newsletter.objects.all(), school), id=newsletter_id)
    sent = send_newsletter(newsletter, request_user=request.user)
    messages.success(request, f"Newsletter sent to {sent} opted-in alumni.")
    return redirect("module_alumni:engagement")


@alumni_gate
def reunion_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        try:
            reunion = Reunion.objects.create(
                school=school, title=request.POST.get("title", "").strip(),
                date=request.POST.get("date") or date.today(),
                venue=request.POST.get("venue", "").strip(),
                description=request.POST.get("description", "").strip(),
                capacity=int(request.POST.get("capacity") or 100),
                created_by=request.user,
            )
            notify(request.user, school, f"🎉 Reunion created: {reunion.title} on {reunion.date}.")
            messages.success(request, "Reunion created — invite alumni to RSVP.")
        except Exception:
            messages.error(request, "Could not create reunion — check the date format.")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def rsvp_toggle(request, rsvp_id):
    school = school_or_first(request)
    rsvp = get_object_or_404(scoped(ReunionRSVP.objects.all(), school), id=rsvp_id)
    rsvp.attending = not rsvp.attending
    rsvp.save()
    messages.success(request, "RSVP updated.")
    return redirect("module_alumni:engagement")


@alumni_gate
def survey_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        questions = [ln.strip() for ln in request.POST.get("questions", "").splitlines() if ln.strip()]
        survey = Survey.objects.create(
            school=school, title=request.POST.get("title", "").strip(),
            description=request.POST.get("description", "").strip(),
            questions=questions,
        )
        messages.success(request, f"Survey '{survey.title}' created with {len(questions)} questions.")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def survey_publish(request, survey_id):
    school = school_or_first(request)
    survey = get_object_or_404(scoped(Survey.objects.all(), school), id=survey_id)
    survey.is_published = not survey.is_published
    survey.save()
    messages.success(request, "Survey " + ("published." if survey.is_published else "unpublished."))
    return redirect("module_alumni:engagement")


@alumni_gate
def survey_submit(request, survey_id):
    school = school_or_first(request)
    survey = get_object_or_404(scoped(Survey.objects.all(), school), id=survey_id)
    if request.method == "POST":
        alumni_id = request.POST.get("alumni_id") or None
        alumni = Alumni.objects.filter(id=alumni_id, school=school).first() if alumni_id else None
        answers = {q: request.POST.get(f"q{i}", "") for i, q in enumerate(survey.questions)}
        SurveyResponse.objects.create(survey=survey, alumni=alumni, answers=answers)
        messages.success(request, "Response recorded. Asante!")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def story_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        story = AlumniStory.objects.create(
            school=school, alumni=alumni,
            title=request.POST.get("title", "").strip(),
            content=request.POST.get("content", "").strip(),
            image=request.FILES.get("image"),
        )
        notify(request.user, school, f"✨ Alumni story published: {story.title}.")
        messages.success(request, "Story published.")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def story_feature(request, story_id):
    school = school_or_first(request)
    story = get_object_or_404(scoped(AlumniStory.objects.all(), school), id=story_id)
    story.is_featured = not story.is_featured
    story.save()
    messages.success(request, "Story " + ("featured." if story.is_featured else "unfeatured."))
    return redirect("module_alumni:engagement")


@alumni_gate
def job_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        JobOpportunity.objects.create(
            school=school, posted_by=alumni,
            title=request.POST.get("title", "").strip(),
            company=request.POST.get("company", "").strip(),
            job_type=request.POST.get("job_type", "full_time"),
            location=request.POST.get("location", "").strip(),
            description=request.POST.get("description", "").strip(),
            apply_link=request.POST.get("apply_link", "").strip(),
        )
        notify(request.user, school, "💼 A new job opportunity was posted for students & alumni.")
        messages.success(request, "Job posted.")
        return redirect("module_alumni:engagement")
    return redirect("module_alumni:engagement")


@alumni_gate
def job_toggle(request, job_id):
    school = school_or_first(request)
    job = get_object_or_404(scoped(JobOpportunity.objects.all(), school), id=job_id)
    job.is_active = not job.is_active
    job.save()
    messages.success(request, "Job " + ("re-activated." if job.is_active else "closed."))
    return redirect("module_alumni:engagement")


# =========================================================
# FUNDRAISING & DONATIONS
# =========================================================
@alumni_gate
def fundraising(request):
    school = school_or_first(request)
    campaigns = scoped(DonationCampaign.objects.all(), school)
    donations = scoped(Donation.objects.all(), school).select_related("alumni", "campaign")
    total_raised = donations.filter(status="paid").aggregate(t=Sum("amount"))["t"] or 0
    pending = donations.filter(status="pending").count()
    paid = donations.filter(status="paid").count()
    conversion = round(100 * paid / (paid + pending)) if (paid + pending) else 0
    donor_wall = scoped(DonorRecognition.objects.all(), school)[:20]
    pledges = scoped(Pledge.objects.filter(status__in=["active", "paused"]), school)

    ctx = {
        "school": school,
        "campaigns": campaigns,
        "donations": donations[:25],
        "pending_count": pending,
        "total_raised": total_raised,
        "conversion": conversion,
        "donor_wall": donor_wall,
        "pledges": pledges,
        "alumni_list": _alumni(school),
        "purpose_choices": PURPOSE_CHOICES,
    }
    return render(request, "alumni/fundraising.html", ctx)


@alumni_gate
def donation_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        campaign = DonationCampaign.objects.filter(id=request.POST.get("campaign_id"), school=school).first()
        try:
            amount = float(request.POST.get("amount") or 0)
            if amount <= 0:
                raise ValueError
        except ValueError:
            messages.error(request, "Enter a valid donation amount in KES.")
            return redirect("module_alumni:fundraising")
        donation = Donation.objects.create(
            school=school, campaign=campaign, alumni=alumni,
            donor_name=request.POST.get("donor_name", "").strip() or (alumni.name if alumni else ""),
            donor_email=request.POST.get("donor_email", "").strip() or (alumni.email if alumni else ""),
            phone=request.POST.get("phone", "").strip(),
            amount=amount,
            donation_type=request.POST.get("donation_type", "one_time"),
            payment_method="M-Pesa",
            is_anonymous=request.POST.get("is_anonymous") == "on",
        )
        callback_url = request.build_absolute_uri(reverse("module_alumni:mpesa_callback"))
        success, msg = process_mpesa_stk_push(donation, callback_url=callback_url)
        notify(request.user, school,
               f"💳 Donation of KES {amount} initiated for {donation.donor_name or 'a donor'}.")
        if success:
            messages.success(request, msg)
        else:
            messages.warning(request, msg)
        return redirect("module_alumni:fundraising")
    return redirect("module_alumni:fundraising")


@alumni_gate
def donation_confirm(request, donation_id):
    school = school_or_first(request)
    donation = get_object_or_404(scoped(Donation.objects.all(), school), id=donation_id)
    if request.method == "POST":
        donation.transaction_code = request.POST.get("transaction_code", donation.transaction_code)
        donation.status = "paid"
        donation.save()
        record_donation(donation)  # receipt, donor recognition, thank-you email
        messages.success(request, f"Payment confirmed — receipt {donation.receipt_number} issued.")
        return redirect("module_alumni:fundraising")
    return redirect("module_alumni:fundraising")


@alumni_gate
def donation_check(request, donation_id):
    """Poll Daraja for the STK push result for a pending donation."""
    school = school_or_first(request)
    donation = get_object_or_404(scoped(Donation.objects.all(), school), id=donation_id)
    if request.method == "POST":
        success, msg = query_stk_status(donation)
        if success:
            messages.success(request, msg)
        else:
            messages.warning(request, msg)
    return redirect("module_alumni:fundraising")


@csrf_exempt
@require_POST
def mpesa_callback(request):
    """Daraja callback endpoint — Safaricom POSTs the STK push result here.

    Intentionally public (no login): Safaricom's servers call it directly.
    Returns the JSON acknowledgement Daraja expects so it stops retrying.
    """
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = {}
    donation, receipt = handle_stk_callback(payload)
    if donation and receipt:
        notify(request.user if request.user.is_authenticated else None, donation.school,
               f"✅ M-Pesa payment confirmed via callback — receipt {donation.receipt_number}.")
    return HttpResponse(json.dumps({"ResultCode": 0, "ResultDesc": "Success"}),
                        content_type="application/json")


@alumni_gate
def pledge_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        try:
            amount = float(request.POST.get("amount") or 0)
            if amount <= 0:
                raise ValueError
        except ValueError:
            messages.error(request, "Enter a valid pledge amount.")
            return redirect("module_alumni:fundraising")
        Pledge.objects.create(
            school=school, alumni=alumni,
            donor_name=request.POST.get("donor_name", "").strip() or (alumni.name if alumni else ""),
            donor_email=request.POST.get("donor_email", "").strip(),
            amount=amount,
            frequency=request.POST.get("frequency", "monthly"),
            purpose=request.POST.get("purpose", "general"),
        )
        notify(request.user, school, "🤝 A new donation pledge was recorded.")
        messages.success(request, "Pledge recorded — thank you!")
        return redirect("module_alumni:fundraising")
    return redirect("module_alumni:fundraising")


@alumni_gate
def receipt_pdf(request, donation_id):
    school = school_or_first(request)
    donation = get_object_or_404(scoped(Donation.objects.all(), school), id=donation_id)
    if donation.status != "paid":
        messages.error(request, "Receipts are only available for confirmed donations.")
        return redirect("module_alumni:fundraising")
    html = render_to_string("alumni/pdf/receipt.html", {"donation": donation, "school": donation.school})
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="receipt-{donation.receipt_number}.pdf"'
    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse("Receipt generation failed.", status=500)
    return response


# =========================================================
# MENTORSHIP PROGRAM
# =========================================================
@alumni_gate
def mentorship(request):
    school = school_or_first(request)
    programs = scoped(MentorshipProgram.objects.filter(is_active=True), school)
    matches = scoped(MentorMenteeMatch.objects.all(), school).select_related("mentor", "mentee", "program")
    career_events = scoped(CareerEvent.objects.all(), school)
    referrals = scoped(InternshipReferral.objects.all(), school)

    ctx = {
        "school": school,
        "programs": programs,
        "matches": matches,
        "career_events": career_events,
        "referrals": referrals,
        "students": _students(school),
        "alumni": _alumni(school),
        "program_choices": MentorshipProgram._meta.get_field("career_category").choices,
        "event_type_choices": CareerEvent._meta.get_field("event_type").choices,
    }
    return render(request, "alumni/mentorship.html", ctx)


@alumni_gate
def match_create(request):
    school = school_or_first(request)
    if request.method != "POST":
        return redirect("module_alumni:mentorship")
    program = MentorshipProgram.objects.filter(id=request.POST.get("program_id"), school=school).first()
    mentee = Student.objects.filter(id=request.POST.get("mentee_id"), school=school).first()
    career_interest = request.POST.get("career_interest", "").strip()
    if not program or not mentee:
        messages.error(request, "Choose a program and a student.")
        return redirect("module_alumni:mentorship")

    mentor_id = request.POST.get("mentor_id")
    if mentor_id:
        mentor = Alumni.objects.filter(id=mentor_id, school=school).first()
        if not mentor:
            messages.error(request, "Mentor not found.")
            return redirect("module_alumni:mentorship")
        MentorMenteeMatch.objects.get_or_create(
            program=program, mentor=mentor, mentee=mentee,
            defaults={"school": school, "career_interest": career_interest},
        )
        notify(request.user, school, f"🧑‍🏫 Mentorship match proposed: {mentor.name} → {mentee.name}.")
        messages.success(request, "Match created — pending confirmation.")
        return redirect("module_alumni:mentorship")

    # First step: show ranked mentor suggestions from the matching algorithm
    candidates = match_mentors(mentee, program=program, career_interest=career_interest)
    if not candidates:
        messages.warning(request, "No verified alumni mentors found for this category yet.")
        return redirect("module_alumni:mentorship")
    ctx = {
        "school": school,
        "candidates": candidates,
        "program": program,
        "mentee": mentee,
        "career_interest": career_interest,
        "programs": scoped(MentorshipProgram.objects.filter(is_active=True), school),
        "matches": scoped(MentorMenteeMatch.objects.all(), school).select_related("mentor", "mentee", "program"),
        "career_events": scoped(CareerEvent.objects.all(), school),
        "referrals": scoped(InternshipReferral.objects.all(), school),
        "students": _students(school),
        "alumni": _alumni(school),
        "program_choices": MentorshipProgram._meta.get_field("career_category").choices,
        "event_type_choices": CareerEvent._meta.get_field("event_type").choices,
    }
    return render(request, "alumni/mentorship.html", ctx)


@alumni_gate
def match_status(request, match_id):
    school = school_or_first(request)
    match = get_object_or_404(scoped(MentorMenteeMatch.objects.all(), school), id=match_id)
    new_status = request.POST.get("status", "active")
    if new_status in ["pending", "active", "completed", "declined"]:
        match.status = new_status
        match.save()
        messages.success(request, f"Match marked as {match.get_status_display().lower()}.")
    return redirect("module_alumni:mentorship")


@alumni_gate
def session_add(request, match_id):
    school = school_or_first(request)
    match = get_object_or_404(scoped(MentorMenteeMatch.objects.all(), school), id=match_id)
    if request.method == "POST":
        MentorshipSession.objects.create(
            match=match,
            date=request.POST.get("date") or date.today(),
            duration_minutes=int(request.POST.get("duration_minutes") or 30),
            topics_covered=request.POST.get("topics_covered", "").strip(),
            notes=request.POST.get("notes", "").strip(),
        )
        messages.success(request, "Session logged.")
    return redirect("module_alumni:mentorship")


@alumni_gate
def feedback_add(request, match_id):
    school = school_or_first(request)
    match = get_object_or_404(scoped(MentorMenteeMatch.objects.all(), school), id=match_id)
    if request.method == "POST":
        MentorshipFeedback.objects.create(
            match=match,
            rating=int(request.POST.get("rating") or 5),
            comment=request.POST.get("comment", "").strip(),
        )
        messages.success(request, "Feedback recorded.")
    return redirect("module_alumni:mentorship")


@alumni_gate
def career_event_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        speaker = Alumni.objects.filter(id=request.POST.get("speaker_id"), school=school).first()
        CareerEvent.objects.create(
            school=school, title=request.POST.get("title", "").strip(),
            date=request.POST.get("date") or date.today(),
            venue=request.POST.get("venue", "").strip(),
            speaker=speaker,
            event_type=request.POST.get("event_type", "talk"),
            description=request.POST.get("description", "").strip(),
        )
        notify(request.user, school, "🗣️ A career event was scheduled for students.")
        messages.success(request, "Career event scheduled.")
        return redirect("module_alumni:mentorship")
    return redirect("module_alumni:mentorship")


@alumni_gate
def referral_create(request):
    school = school_or_first(request)
    if request.method == "POST":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        student = Student.objects.filter(id=request.POST.get("student_id"), school=school).first()
        if alumni and student:
            InternshipReferral.objects.create(
                school=school, alumni=alumni, student=student,
                company=request.POST.get("company", "").strip(),
                role=request.POST.get("role", "").strip(),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Internship referral logged.")
        else:
            messages.error(request, "Referral needs both an alumni and a student.")
        return redirect("module_alumni:mentorship")
    return redirect("module_alumni:mentorship")


# =========================================================
# ANALYTICS & REPORTING
# =========================================================
@alumni_gate
def analytics(request):
    school = school_or_first(request)
    alumni = _alumni(school)
    donations = scoped(Donation.objects.all(), school)
    matches = scoped(MentorMenteeMatch.objects.all(), school)
    newsletters = scoped(Newsletter.objects.all(), school)
    reunions = scoped(Reunion.objects.all(), school)
    surveys = scoped(Survey.objects.all(), school)

    # Demographics
    year_dist = list(alumni.values("graduation_year").annotate(c=Count("id")).order_by("-graduation_year")[:10])
    industry_rows = AlumniCareer.objects.filter(alumni__school=school).values("industry").annotate(c=Count("id")).order_by("-c")[:8] if school \
        else AlumniCareer.objects.values("industry").annotate(c=Count("id")).order_by("-c")[:8]
    labels = dict(INDUSTRY_CHOICES)
    industry_dist = [(labels.get(r["industry"], r["industry"]), r["c"]) for r in industry_rows]
    location_dist = list(alumni.exclude(current_location="").values("current_location").annotate(c=Count("id")).order_by("-c")[:8])

    # Fundraising
    paid = donations.filter(status="paid")
    total_raised = paid.aggregate(t=Sum("amount"))["t"] or 0
    total_donors = paid.values("alumni").distinct().count()
    campaign_perf = list(scoped(DonationCampaign.objects.all(), school)
                         .annotate(paid_amt=Sum("donations__amount", filter=Q(donations__status="paid"))))
    donor_conversion = 0
    if donations.exists():
        donor_conversion = round(100 * paid.count() / donations.count())

    # Mentorship
    mentor_success = matches.exclude(status="declined").count()
    avg_rating = matches.exclude(status="declined").aggregate(r=Avg("feedback__rating"))["r"] or 0

    # Engagement
    newsletter_opens = sum(n.open_count for n in newsletters)
    newsletter_recipients = sum(n.recipient_count for n in newsletters)
    open_rate = round(100 * newsletter_opens / newsletter_recipients) if newsletter_recipients else 0
    rsvp_total = sum(r.rsvp_count for r in reunions)
    survey_responses = sum(s.response_count for s in surveys)

    ctx = {
        "school": school,
        "year_dist": year_dist,
        "industry_dist": industry_dist,
        "location_dist": location_dist,
        "total_raised": total_raised,
        "total_donors": total_donors,
        "donor_conversion": donor_conversion,
        "campaign_perf": campaign_perf,
        "mentor_matches": matches.count(),
        "mentor_success": mentor_success,
        "avg_rating": round(avg_rating, 1),
        "open_rate": open_rate,
        "rsvp_total": rsvp_total,
        "survey_responses": survey_responses,
        "alumni_count": alumni.count(),
        "verified_count": alumni.filter(verification_status__in=["student_id", "teacher", "admin"]).count(),
    }
    return render(request, "alumni/analytics.html", ctx)


# =========================================================
# LEGACY & SCHOOL HISTORY
# =========================================================
@alumni_gate
def legacy(request):
    school = school_or_first(request)
    ctx = {
        "school": school,
        "yearbook": scoped(YearbookEntry.objects.all(), school),
        "timeline": scoped(SchoolHistoryEvent.objects.all(), school),
        "gallery": scoped(AlumniPhoto.objects.all(), school),
        "hall": scoped(HallOfFame.objects.all(), school).select_related("alumni"),
        "alumni": _alumni(school),
    }
    return render(request, "alumni/legacy.html", ctx)


@alumni_gate
def legacy_add(request):
    school = school_or_first(request)
    if request.method != "POST":
        return redirect("module_alumni:legacy")
    kind = request.POST.get("kind", "")
    try:
        year = int(request.POST.get("year") or date.today().year)
    except ValueError:
        year = date.today().year
    if kind == "yearbook":
        YearbookEntry.objects.create(
            school=school, year=year, class_name=request.POST.get("class_name", "").strip(),
            title=request.POST.get("title", "").strip(),
            description=request.POST.get("description", "").strip(),
            image=request.FILES.get("image"),
        )
        messages.success(request, "Yearbook entry added.")
    elif kind == "timeline":
        SchoolHistoryEvent.objects.create(
            school=school, year=year, title=request.POST.get("title", "").strip(),
            description=request.POST.get("description", "").strip(),
            image=request.FILES.get("image"),
        )
        messages.success(request, "Timeline event added.")
    elif kind == "gallery":
        AlumniPhoto.objects.create(
            school=school, year=year, category=request.POST.get("category", "general"),
            caption=request.POST.get("caption", "").strip(),
            image=request.FILES.get("image"),
            uploaded_by=request.user,
        )
        messages.success(request, "Photo added to the gallery.")
    elif kind == "hall":
        alumni = Alumni.objects.filter(id=request.POST.get("alumni_id"), school=school).first()
        if alumni:
            HallOfFame.objects.create(
                school=school, alumni=alumni, year=year,
                title=request.POST.get("title", "").strip(),
                citation=request.POST.get("citation", "").strip(),
                photo=request.FILES.get("image"),
            )
            messages.success(request, f"{alumni.name} inducted into the Hall of Fame.")
        else:
            messages.error(request, "Choose a verified alumni for the Hall of Fame.")
    return redirect("module_alumni:legacy")
