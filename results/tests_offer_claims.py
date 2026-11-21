"""School claims, Control Tower approvals and benefit activation tests."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    Notification, OfferBenefit, OfferCampaign, OfferClaim, OfferEvaluation,
    OfferRedemption, OfferRule, School, SchoolAdmin, SchoolSubscription,
    SubscriptionPlan,
)
from .offer_claims import activate_due_benefits, unlock_opportunities
from .offers import evaluate_campaign


class ClaimWorkflowTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.ceo = User.objects.create_user(
            username="claim-ceo", password="x", role="ceo", is_staff=True)
        self.plan = SubscriptionPlan.objects.create(
            name="Claim Plan", plan_type="claim_plan", price=12000,
            billing_cycle="term")
        self.school = School.objects.create(name="Claim Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "plan_type": "paid", "is_active": True,
                      "start_date": date.today() - timedelta(days=30),
                      "end_date": date.today() + timedelta(days=120)})
        self.admin = User.objects.create_user(
            username="claim-admin", password="x", role="admin",
            school=self.school)
        SchoolAdmin.objects.get_or_create(user=self.admin,
                                         defaults={"school": self.school})

        self.other_school = School.objects.create(name="Other Academy")
        self.other_admin = User.objects.create_user(
            username="other-admin", password="x", role="admin",
            school=self.other_school)

        self.campaign = OfferCampaign.objects.create(
            name="Claim promo", code="CLAIM20", status="active",
            discount_type="percentage", discount_value=20,
            starts_at=date.today(), ends_at=date.today() + timedelta(days=30),
            max_redemptions=5, per_school_limit=1)
        self.campaign.plans.set([self.plan])
        OfferRule.objects.create(
            campaign=self.campaign, field="subscription_status",
            operator="eq", value="active", group_no=1)
        OfferRule.objects.create(
            campaign=self.campaign, field="plan_name",
            operator="eq", value=self.plan.name, group_no=1)
        evaluate_campaign(self.campaign, self.ceo)
        self.campaign.refresh_from_db()

    # ── helpers ──────────────────────────────────────────────────────────────
    def _school_url(self):
        return reverse("module_documentation:payment_settings")

    def _claim(self, **kwargs):
        defaults = dict(
            reference="CLM-TEST-0001", campaign=self.campaign,
            school=self.school, rule_version=self.campaign.rule_version,
            status="submitted", activation_method="immediate",
            plan=self.plan, plan_name=self.plan.name,
            original_amount=Decimal("12000"), discount_amount=Decimal("2400"),
            final_amount=Decimal("9600"), created_by=self.admin)
        defaults.update(kwargs)
        return OfferClaim.objects.create(**defaults)

    def _ceo_post(self, action, claim, note=""):
        self.client.force_login(self.ceo)
        return self.client.post(
            reverse("settings"),
            {"action": action, "claim_id": claim.pk, "note": note})

    # ── school side ─────────────────────────────────────────────────────────
    def test_school_sees_available_offer_and_can_submit_claim(self):
        self.client.force_login(self.admin)
        page = self.client.get(self._school_url())
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Subscription &amp; Offers Centre")
        self.assertContains(page, "Claim promo")

        response = self.client.post(self._school_url(), {
            "action": "offer_claim_submit",
            "campaign_id": self.campaign.pk,
            "activation_method": "immediate",
            "note": "Please approve",
        })
        self.assertEqual(response.status_code, 302)
        claim = OfferClaim.objects.get(school=self.school,
                                       campaign=self.campaign)
        self.assertEqual(claim.status, "submitted")
        self.assertTrue(claim.reference.startswith("CLM-"))
        self.assertEqual(claim.discount_amount, Decimal("2400.00"))
        self.assertFalse(OfferBenefit.objects.filter(claim=claim).exists())
        self.assertTrue(Notification.objects.filter(
            school=self.school, message__icontains="awaiting").exists())

    def test_duplicate_claim_is_rejected(self):
        self._claim()
        self.client.force_login(self.admin)
        self.client.post(self._school_url(), {
            "action": "offer_claim_submit",
            "campaign_id": self.campaign.pk,
            "activation_method": "immediate",
        })
        self.assertEqual(OfferClaim.objects.filter(
            school=self.school, campaign=self.campaign).count(), 1)

    def test_scheduled_claim_requires_a_date_inside_the_campaign(self):
        self.client.force_login(self.admin)
        self.client.post(self._school_url(), {
            "action": "offer_claim_submit",
            "campaign_id": self.campaign.pk,
            "activation_method": "scheduled",
            "requested_date": (date.today() - timedelta(days=1)).isoformat(),
        })
        self.assertFalse(OfferClaim.objects.filter(campaign=self.campaign).exists())

        future = (date.today() + timedelta(days=10)).isoformat()
        self.client.post(self._school_url(), {
            "action": "offer_claim_submit",
            "campaign_id": self.campaign.pk,
            "activation_method": "scheduled",
            "requested_date": future,
        })
        claim = OfferClaim.objects.get(campaign=self.campaign)
        self.assertEqual(claim.requested_date, date.today() + timedelta(days=10))

    def test_expired_campaign_cannot_be_claimed(self):
        self.campaign.ends_at = date.today() - timedelta(days=1)
        self.campaign.save(update_fields=["ends_at"])
        self.client.force_login(self.admin)
        self.client.post(self._school_url(), {
            "action": "offer_claim_submit",
            "campaign_id": self.campaign.pk,
            "activation_method": "immediate",
        })
        self.assertFalse(OfferClaim.objects.filter(campaign=self.campaign).exists())

    def test_school_cannot_withdraw_another_schools_claim(self):
        claim = self._claim()
        self.client.force_login(self.other_admin)
        self.client.post(self._school_url(), {
            "action": "offer_claim_withdraw", "claim_id": claim.pk})
        claim.refresh_from_db()
        self.assertEqual(claim.status, "submitted")

    # ── approval ────────────────────────────────────────────────────────────
    def test_ceo_sees_claim_in_offers_workspace(self):
        claim = self._claim()
        self.client.force_login(self.ceo)
        page = self.client.get(reverse("settings") + "?tab=offers")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Claimed offers &amp; approvals")
        self.assertContains(page, claim.reference)

    def test_immediate_approval_activates_benefit_and_records_redemption(self):
        claim = self._claim()
        self._ceo_post("offer_claim_approve", claim, "Approved")
        claim.refresh_from_db()
        self.assertEqual(claim.status, "active")
        benefit = OfferBenefit.objects.get(claim=claim)
        self.assertEqual(benefit.state, "active")
        self.assertTrue(OfferRedemption.objects.filter(
            campaign=self.campaign, school=self.school).exists())
        self.assertTrue(Notification.objects.filter(
            school=self.school, message__icontains="now active").exists())

    def test_future_approval_schedules_and_later_activates(self):
        start = date.today() + timedelta(days=5)
        claim = self._claim(activation_method="scheduled", requested_date=start)
        self._ceo_post("offer_claim_approve", claim, "")
        claim.refresh_from_db()
        self.assertEqual(claim.status, "scheduled")
        benefit = OfferBenefit.objects.get(claim=claim)
        self.assertEqual(benefit.state, "scheduled")
        self.assertFalse(OfferRedemption.objects.filter(campaign=self.campaign).exists())

        benefit.starts_on = date.today()
        benefit.save(update_fields=["starts_on"])
        activate_due_benefits()
        benefit.refresh_from_db()
        claim.refresh_from_db()
        self.assertEqual(benefit.state, "active")
        self.assertEqual(claim.status, "active")
        self.assertEqual(OfferRedemption.objects.filter(
            campaign=self.campaign).count(), 1)

    def test_approval_respects_campaign_redemption_limit(self):
        OfferRedemption.objects.create(
            campaign=self.campaign, school=self.other_school,
            original_amount=12000, discount_amount=2400, final_amount=9600)
        self.campaign.max_redemptions = 1
        self.campaign.save(update_fields=["max_redemptions"])
        claim = self._claim()
        self._ceo_post("offer_claim_approve", claim)
        claim.refresh_from_db()
        self.assertEqual(claim.status, "submitted")
        self.assertFalse(OfferBenefit.objects.filter(claim=claim).exists())

    def test_rejection_requires_a_reason_and_notifies_school(self):
        claim = self._claim()
        self._ceo_post("offer_claim_reject", claim, "")
        claim.refresh_from_db()
        self.assertEqual(claim.status, "submitted")
        self._ceo_post("offer_claim_reject", claim, "Duplicate promotion")
        claim.refresh_from_db()
        self.assertEqual(claim.status, "rejected")
        self.assertIn("Duplicate", claim.control_note)
        self.assertTrue(Notification.objects.filter(
            school=self.school, message__icontains="Duplicate promotion").exists())

    def test_non_ceo_cannot_approve(self):
        claim = self._claim()
        self.client.force_login(self.admin)
        self.client.post(reverse("settings"), {
            "action": "offer_claim_approve", "claim_id": claim.pk})
        claim.refresh_from_db()
        self.assertEqual(claim.status, "submitted")

    # ── unlock engine ───────────────────────────────────────────────────────
    def test_unlock_opportunities_explain_missing_conditions(self):
        OfferRule.objects.create(
            campaign=self.campaign, field="plan_name", operator="eq",
            value="A plan this school does not have", group_no=1)
        self.campaign.rule_version += 1
        self.campaign.save(update_fields=["rule_version"])
        evaluate_campaign(self.campaign, self.ceo)
        rows = unlock_opportunities(self.school)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIn(row["status"], ("almost", "not_eligible"))
        self.assertTrue(row["blocked"])
        self.assertIn("Satisfy:", row["next_step"])
        self.assertFalse(row["evaluation"].status == "eligible")
