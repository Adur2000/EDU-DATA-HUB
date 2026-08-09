from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import School, Student, Teacher

from .models import (
    Alumni, AlumniCareer, Donation, DonationCampaign, DonorRecognition, MentorMenteeMatch,
    MentorshipProgram, Newsletter,
)
from .services import match_mentors, record_donation, send_newsletter

User = get_user_model()


class AlumniModuleTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Test Academy")
        self.school2 = School.objects.create(name="Other Academy")
        self.user = User.objects.create_superuser(username="alumni_admin", email="a@s.test", password="x")
        self.student = Student.objects.create(school=self.school, name="Achieng", student_id="S001")
        self.teacher = Teacher.objects.create(school=self.school, full_name="Ms. Njeri")
        self.client.force_login(self.user)

    def _alumni(self, name="Wanjiku", school=None, year=2015):
        return Alumni.objects.create(
            school=school or self.school, name=name, graduation_year=year,
            email=f"{name.lower()}@mail.com", newsletter_opt_in=True,
            verification_status="admin",
        )

    # ---------------- Pages render ----------------
    def test_all_pages_render(self):
        alumni = self._alumni()
        self.client.post(reverse("module_alumni:alumni_verify", args=[alumni.id]),
                         {"method": "teacher", "verified_by": self.teacher.id})
        for name in ["module_alumni:dashboard", "module_alumni:alumni_list", "module_alumni:alumni_create",
                     "module_alumni:engagement", "module_alumni:fundraising", "module_alumni:mentorship",
                     "module_alumni:analytics", "module_alumni:legacy"]:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, f"{name} -> {resp.status_code}")
        self.assertEqual(self.client.get(reverse("module_alumni:alumni_detail", args=[alumni.id])).status_code, 200)

    # ---------------- Alumni database ----------------
    def test_create_alumni_with_privacy_defaults(self):
        resp = self.client.post(reverse("module_alumni:alumni_create"), {
            "name": "Kamau", "graduation_year": "2018", "former_class": "Form 4 North",
            "email": "kamau@mail.com", "current_location": "Nairobi",
            "institution": "KU", "course": "Economics", "employer": "KCB", "job_title": "Analyst",
            "industry": "business",
        })
        self.assertRedirects(resp, reverse("module_alumni:alumni_detail", args=[Alumni.objects.get(name="Kamau").id]))
        a = Alumni.objects.get(name="Kamau")
        self.assertTrue(a.show_location and a.show_career and a.show_education)
        self.assertFalse(a.show_email)  # contact privacy is opt-in
        self.assertEqual(a.educations.first().institution, "KU")
        self.assertEqual(a.careers.first().industry, "business")

    def test_alumni_verified_via_student_id(self):
        alumni = Alumni.objects.create(school=self.school, name="Biko", graduation_year=2016,
                                       former_student_id="S001")
        resp = self.client.post(reverse("module_alumni:alumni_verify", args=[alumni.id]),
                                {"method": "student_id", "former_student_id": "S001"})
        self.assertRedirects(resp, reverse("module_alumni:alumni_detail", args=[alumni.id]))
        alumni.refresh_from_db()
        self.assertEqual(alumni.verification_status, "student_id")
        self.assertEqual(alumni.student, self.student)

    def test_verification_fails_for_unknown_id(self):
        alumni = Alumni.objects.create(school=self.school, name="Otieno", graduation_year=2016,
                                       verification_status="unverified")
        resp = self.client.post(reverse("module_alumni:alumni_verify", args=[alumni.id]),
                                {"method": "student_id", "former_student_id": "NOPE"})
        self.assertRedirects(resp, reverse("module_alumni:alumni_detail", args=[alumni.id]))
        alumni.refresh_from_db()
        self.assertEqual(alumni.verification_status, "unverified")

    def test_alumni_scoped_per_school(self):
        self._alumni("Mine", school=self.school)
        self._alumni("Theirs", school=self.school2)
        resp = self.client.get(reverse("module_alumni:alumni_list"))
        self.assertContains(resp, "Mine")
        self.assertNotContains(resp, "Theirs")

    # ---------------- Fundraising ----------------
    def test_donation_flow_confirm_and_receipt(self):
        alumni = self._alumni()
        campaign = DonationCampaign.objects.create(
            school=self.school, title="New Science Lab", purpose="crowdfunding", target_amount=100000)
        self.client.post(reverse("module_alumni:donation_create"), {
            "alumni_id": alumni.id, "campaign_id": campaign.id, "amount": "5000", "donation_type": "one_time",
        })
        donation = Donation.objects.get(alumni=alumni)
        self.assertEqual(donation.status, "pending")  # M-Pesa keys not configured -> pending
        self.client.post(reverse("module_alumni:donation_confirm", args=[donation.id]),
                         {"transaction_code": "SFC123XYZ"})
        donation.refresh_from_db()
        self.assertEqual(donation.status, "paid")
        self.assertTrue(donation.receipt_number.startswith("ALM-"))
        campaign.refresh_from_db()
        self.assertEqual(float(campaign.raised), 5000.0)
        self.assertTrue(DonorRecognition.objects.filter(name=alumni.name).exists())
        # Receipt PDF renders
        resp = self.client.get(reverse("module_alumni:receipt_pdf", args=[donation.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_campaign_progress(self):
        campaign = DonationCampaign.objects.create(
            school=self.school, title="Library Expansion", purpose="infrastructure", target_amount=20000)
        alumni = self._alumni()
        d = Donation.objects.create(school=self.school, campaign=campaign, alumni=alumni, amount=5000, status="paid")
        record_donation(d)
        campaign.refresh_from_db()
        self.assertEqual(campaign.progress_pct, 25)
        self.assertEqual(campaign.donor_count, 1)

    # ---------------- Mentorship ----------------
    def test_mentor_matching_ranks_career_alumni(self):
        program = MentorshipProgram.objects.create(
            school=self.school, name="Tech Mentorship", career_category="technology")
        good = self._alumni("Njeri")
        AlumniCareer.objects.create(alumni=good, employer="Safaricom", job_title="Engineer",
                                    industry="technology", is_current=True)
        ok = self._alumni("Wairimu")
        AlumniCareer.objects.create(alumni=ok, employer="KPLC", job_title="HR", industry="business")
        candidates = match_mentors(self.student, program=program, career_interest="software")
        self.assertEqual(candidates[0], good)

    def test_create_match_and_log_session(self):
        program = MentorshipProgram.objects.create(
            school=self.school, name="Tech Mentorship", career_category="technology")
        mentor = self._alumni("Njeri")
        self.client.post(reverse("module_alumni:match_create"), {
            "program_id": program.id, "mentee_id": self.student.id,
            "career_interest": "software", "mentor_id": mentor.id,
        })
        match = MentorMenteeMatch.objects.get(mentor=mentor, mentee=self.student)
        self.assertEqual(match.status, "pending")
        self.client.post(reverse("module_alumni:match_status", args=[match.id]), {"status": "active"})
        match.refresh_from_db()
        self.assertEqual(match.status, "active")
        self.client.post(reverse("module_alumni:session_add", args=[match.id]),
                         {"date": str(date.today()), "duration_minutes": "45", "topics_covered": "Coding"})
        self.assertEqual(match.sessions.count(), 1)

    # ---------------- Newsletter ----------------
    def test_newsletter_send_creates_recipients(self):
        alumni = self._alumni("Njeri")
        newsletter = Newsletter.objects.create(
            school=self.school, title="News", subject="Hello", body="Body", created_by=self.user)
        count = send_newsletter(newsletter, request_user=self.user)
        self.assertEqual(count, 1)
        self.assertIsNotNone(newsletter.sent_at)
        self.assertEqual(newsletter.recipients.filter(alumni=alumni).count(), 1)
