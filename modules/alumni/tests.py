import json
import os
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import School, Student, Teacher

from .models import (
    Alumni, AlumniCareer, Donation, DonationCampaign, DonorRecognition, MentorMenteeMatch,
    MentorshipProgram, Newsletter, Pledge,
)
from .services import match_mentors, record_donation, send_newsletter

User = get_user_model()


class AlumniDashboardTests(TestCase):
    """The dashboard is a real control centre: live KPIs, the campaign
    spotlight, money queues and one-click actions."""

    def setUp(self):
        self.school = School.objects.create(name="Dash Academy")
        self.user = User.objects.create_superuser(username="dash_admin", email="d@x.test", password="x")
        self.client.force_login(self.user)
        self.campaign = DonationCampaign.objects.create(
            school=self.school, title="New Science Laboratory Fund",
            purpose="crowdfunding", target_amount=5000000)
        self.grace = Alumni.objects.create(
            school=self.school, name="Grace Mwangi", graduation_year=2008,
            email="grace@x.test", current_location="Nairobi", is_featured=True,
            verification_status="admin")
        AlumniCareer.objects.create(alumni=self.grace, employer="Safaricom",
                                    job_title="Software engineer", industry="technology")
        self.pending_alum = Alumni.objects.create(
            school=self.school, name="Unverified Kid", graduation_year=2016,
            email="kid@x.test")
        paid = Donation.objects.create(
            school=self.school, campaign=self.campaign, alumni=self.grace,
            donor_name="Grace Mwangi", amount=120000, status="paid")
        record_donation(paid)
        Donation.objects.create(
            school=self.school, campaign=self.campaign, donor_name="Anonymous",
            amount=10000, status="pending", is_anonymous=True)
        Pledge.objects.create(school=self.school, alumni=self.grace,
                              donor_name="Grace Mwangi", amount=5000, frequency="monthly")

    def test_dashboard_builds_the_whole_control_centre(self):
        resp = self.client.get(reverse("module_alumni:dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Alumni registered")
        self.assertContains(resp, "Campaign spotlight")
        self.assertContains(resp, "New Science Laboratory Fund")
        self.assertContains(resp, "2%")           # KES 120K of a KES 5M goal
        self.assertContains(resp, ">Paid<")
        self.assertContains(resp, ">Pending<")
        self.assertContains(resp, "Gold")          # donor tier on the paid gift
        self.assertContains(resp, "50% verified")
        self.assertContains(resp, "Anonymous gift")  # guest donor label, no crash
        self.assertContains(resp, "Software engineer, Nairobi")

    def test_needs_attention_wires_real_queues(self):
        resp = self.client.get(reverse("module_alumni:dashboard"))
        self.assertContains(resp, "1 donation waiting to be confirmed")
        self.assertContains(resp, "1 alumni waiting for verification")
        self.assertContains(resp, "1 pledge due this month")
        self.assertContains(resp, reverse("module_alumni:fundraising") + "#donations")
        self.assertContains(resp, reverse("module_alumni:alumni_list") + "?verification=unverified")
        self.assertContains(resp, reverse("module_alumni:fundraising") + "#pledges")

    def test_quick_actions_open_the_right_engagement_tab(self):
        body = self.client.get(reverse("module_alumni:dashboard")).content.decode()
        for tab in ["newsletters", "reunions", "stories", "jobs"]:
            self.assertIn(f"?tab={tab}", body)

    def test_unverified_filter_narrows_the_directory(self):
        resp = self.client.get(reverse("module_alumni:alumni_list"), {"verification": "unverified"})
        self.assertContains(resp, "Unverified Kid")
        self.assertNotContains(resp, "Grace Mwangi")
        self.assertContains(resp, "Showing <strong>unverified</strong> alumni only")

    def test_verifying_clears_the_queue(self):
        self.client.post(reverse("module_alumni:alumni_verify", args=[self.pending_alum.id]),
                         {"method": "teacher"})
        self.pending_alum.refresh_from_db()
        self.assertEqual(self.pending_alum.verification_status, "teacher")
        resp = self.client.get(reverse("module_alumni:dashboard"))
        self.assertNotContains(resp, "waiting for verification")

    def test_start_a_campaign_from_the_dashboard(self):
        resp = self.client.post(reverse("module_alumni:campaign_create"), {
            "title": "Library Renewal", "target_amount": "2000000",
            "purpose": "infrastructure", "deadline": "2027-06-30",
            "description": "Stock and refit the library.",
        })
        self.assertRedirects(resp, reverse("module_alumni:fundraising"))
        campaign = DonationCampaign.objects.get(title="Library Renewal")
        self.assertTrue(campaign.is_active)
        self.assertEqual(float(campaign.target_amount), 2000000)
        self.assertEqual(campaign.get_purpose_display(), "Infrastructure")
        self.assertContains(self.client.get(reverse("module_alumni:dashboard")), "Library Renewal")

    def test_campaign_needs_a_title_and_a_target(self):
        resp = self.client.post(reverse("module_alumni:campaign_create"),
                                {"title": "", "target_amount": "0"})
        self.assertRedirects(resp, reverse("module_alumni:fundraising"))
        self.assertEqual(DonationCampaign.objects.count(), 1)

    def test_cash_donation_can_be_banked_immediately(self):
        resp = self.client.post(reverse("module_alumni:donation_create"), {
            "amount": "15000", "payment_method": "Cash", "status": "paid",
            "donor_name": "Cash Donor", "campaign_id": self.campaign.id,
            "notes": "Received at the office",
        })
        self.assertRedirects(resp, reverse("module_alumni:fundraising"))
        donation = Donation.objects.get(donor_name="Cash Donor")
        self.assertEqual(donation.status, "paid")
        self.assertEqual(donation.payment_method, "Cash")
        self.assertTrue(donation.receipt_number.startswith("ALM-"))
        self.assertEqual(float(self.campaign.raised), 135000)

    def test_bank_donation_can_stay_pending(self):
        self.client.post(reverse("module_alumni:donation_create"), {
            "amount": "9000", "payment_method": "Bank transfer", "status": "pending",
            "donor_name": "Bank Donor",
        })
        donation = Donation.objects.get(donor_name="Bank Donor")
        self.assertEqual(donation.status, "pending")
        self.assertEqual(donation.payment_method, "Bank transfer")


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

    # ---------------- M-Pesa Daraja (mocked) ----------------
    MPESA_ENV = {
        "MPESA_CONSUMER_KEY": "ck", "MPESA_CONSUMER_SECRET": "cs",
        "MPESA_BUSINESS_SHORT_CODE": "174379", "MPESA_PASSKEY": "pk",
    }

    def _donation(self):
        alumni = self._alumni()
        return Donation.objects.create(school=self.school, alumni=alumni, amount=5000,
                                       phone="0712345678", status="pending")

    def test_stk_push_sent_when_configured(self):
        from .services import process_mpesa_stk_push
        donation = self._donation()
        with patch.dict(os.environ, self.MPESA_ENV), \
             patch("modules.alumni.services.requests.get") as mock_get, \
             patch("modules.alumni.services.requests.post") as mock_post:
            mock_get.return_value.json.return_value = {"access_token": "tok123", "expires_in": 3600}
            mock_post.return_value.json.return_value = {
                "ResponseCode": "0", "CheckoutRequestID": "ws_CO_12345",
                "MerchantRequestID": "7909-1"}
            success, _msg = process_mpesa_stk_push(donation, callback_url="https://x.test/cb/")
        self.assertTrue(success)
        donation.refresh_from_db()
        self.assertEqual(donation.checkout_request_id, "ws_CO_12345")
        # The STK payload must use the normalized 254 phone number
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["PartyA"], "254712345678")
        self.assertIn("stkpush/v1/processrequest", mock_post.call_args.args[0])

    def test_stk_push_stays_pending_without_phone(self):
        from .services import process_mpesa_stk_push
        donation = Donation.objects.create(school=self.school, amount=5000, status="pending", phone="")
        with patch.dict(os.environ, self.MPESA_ENV):
            success, msg = process_mpesa_stk_push(donation)
        self.assertFalse(success)
        self.assertIn("phone number", msg.lower())
        donation.refresh_from_db()
        self.assertEqual(donation.status, "pending")

    def test_stk_status_query_confirms_payment(self):
        from .services import query_stk_status
        donation = self._donation()
        donation.checkout_request_id = "ws_CO_12345"
        donation.save()
        with patch.dict(os.environ, self.MPESA_ENV), \
             patch("modules.alumni.services.requests.get") as mock_get, \
             patch("modules.alumni.services.requests.post") as mock_post:
            mock_get.return_value.json.return_value = {"access_token": "tok123", "expires_in": 3600}
            mock_post.return_value.json.return_value = {"ResultCode": "0", "ResultDesc": "ok"}
            success, _msg = query_stk_status(donation)
        self.assertTrue(success)
        donation.refresh_from_db()
        self.assertEqual(donation.status, "paid")
        self.assertTrue(donation.receipt_number.startswith("ALM-"))

    def test_callback_marks_donation_paid(self):
        donation = self._donation()
        donation.checkout_request_id = "ws_CO_CALLBACK"
        donation.save()
        payload = {
            "Body": {"stkCallback": {
                "MerchantRequestID": "7909-1", "CheckoutRequestID": "ws_CO_CALLBACK",
                "ResultCode": 0, "ResultDesc": "The service request is processed successfully.",
                "CallbackMetadata": {"Item": [
                    {"Name": "Amount", "Value": 5000},
                    {"Name": "MpesaReceiptNumber", "Value": "QK4A1B2C3D"},
                ]},
            }}
        }
        resp = self.client.post(reverse("module_alumni:mpesa_callback"),
                                data=json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        donation.refresh_from_db()
        self.assertEqual(donation.status, "paid")
        self.assertEqual(donation.transaction_code, "QK4A1B2C3D")
        self.assertTrue(donation.receipt_number.startswith("ALM-"))
