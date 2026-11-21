"""Offers & Promotions Centre regression tests.

Covers the eligibility engine, snapshot versioning, selection safety,
redemption limits and Control Tower access.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import (
    Notification, OfferCampaign, OfferEvaluation, OfferRedemption, OfferRule,
    School, SchoolSubscription, SubscriptionPlan,
)
from .offers import evaluate_campaign


class OfferEngineTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.ceo = User.objects.create_user(
            username="offer-ceo", password="x", role="ceo", is_staff=True)
        self.admin = User.objects.create_user(
            username="offer-admin", password="x", role="admin")
        self.plan = SubscriptionPlan.objects.create(
            name="Offer Standard", plan_type="offer_standard", price=10000,
            billing_cycle="term")
        self.school = School.objects.create(name="Eligible Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan": self.plan, "plan_type": "paid", "is_active": True,
                      "start_date": date.today() - timedelta(days=30),
                      "end_date": date.today() + timedelta(days=40)})
        self.other = School.objects.create(name="Distant School")
        SchoolSubscription.objects.update_or_create(
            school=self.other,
            defaults={"plan": None, "is_active": True,
                      "start_date": date.today() - timedelta(days=300),
                      "end_date": date.today() + timedelta(days=300)})

    def _campaign(self, **kwargs):
        defaults = dict(name="Term offer", code="TERM15",
                        discount_type="percentage", discount_value=15,
                        starts_at=date.today(), ends_at=date.today() + timedelta(days=30))
        defaults.update(kwargs)
        campaign = OfferCampaign.objects.create(**defaults)
        campaign.plans.set([self.plan])
        return campaign

    def _rule(self, campaign, field, operator, value="", group=1):
        return OfferRule.objects.create(
            campaign=campaign, field=field, operator=operator, value=value,
            group_no=group)

    def test_all_conditions_pass_marks_school_eligible(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", self.plan.name)
        self._rule(c, "subscription_status", "eq", "active")
        rows = evaluate_campaign(c, self.ceo)
        self.school.refresh_from_db()
        row = next(r for r in rows if r["school"].pk == self.school.pk)
        self.assertEqual(row["status"], "eligible")
        self.assertEqual(row["promo_price"], Decimal("8500.00"))
        self.assertEqual(OfferEvaluation.objects.filter(
            campaign=c, school=self.school, status="eligible").count(), 1)

    def test_one_failed_condition_excludes_school(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", "Some Other Plan")
        rows = evaluate_campaign(c, self.ceo)
        row = next(r for r in rows if r["school"].pk == self.school.pk)
        self.assertEqual(row["status"], "not_eligible")
        self.assertIn("Failed:", row["reason"])

    def test_missing_subscription_information_requires_review(self):
        SchoolSubscription.objects.filter(school=self.other).delete()
        c = self._campaign()
        self._rule(c, "subscription_ends_within", "lte", "60")
        rows = evaluate_campaign(c, self.ceo)
        row = next(r for r in rows if r["school"].pk == self.other.pk)
        self.assertEqual(row["status"], "review")
        self.assertIn("Missing information", row["reason"])

    def test_expired_campaign_never_yields_eligible(self):
        c = self._campaign(ends_at=date.today() - timedelta(days=1))
        self._rule(c, "plan_name", "eq", self.plan.name)
        rows = evaluate_campaign(c, self.ceo)
        row = next(r for r in rows if r["school"].pk == self.school.pk)
        self.assertEqual(row["status"], "offer_expired")

    def test_already_redeemed_school_is_locked(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        OfferRedemption.objects.create(
            campaign=c, school=self.school, original_amount=10000,
            discount_amount=1500, final_amount=8500)
        rows = evaluate_campaign(c, self.ceo)
        row = next(r for r in rows if r["school"].pk == self.school.pk)
        self.assertEqual(row["status"], "already_redeemed")

    def test_tuition_scope_excludes_full_school_tenants(self):
        c = self._campaign(product_scope="tuition")
        self._rule(c, "plan_name", "eq", self.plan.name)
        rows = evaluate_campaign(c, self.ceo)
        self.assertEqual(rows, [])

    def test_changing_conditions_bumps_rule_version(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        first_version = c.rule_version
        self.client.force_login(self.ceo)
        self.client.post(reverse("settings"), {
            "action": "offer_save", "offer_id": c.pk, "name": c.name,
            "code": c.code, "discount_type": "percentage",
            "discount_value": "20", "rule_group": ["1", "1"],
            "rule_field": ["plan_name", "subscription_status"],
            "rule_operator": ["eq", "eq"],
            "rule_value": [self.plan.name, "active"],
            "plans": [self.plan.pk],
        })
        c.refresh_from_db()
        self.assertEqual(c.rule_version, first_version + 1)
        # Saving conditions now applies them immediately.
        self.assertEqual(c.status, "evaluated")
        self.assertTrue(c.evaluations.filter(
            rule_version=c.rule_version, school=self.school).exists())

    def test_selection_cannot_include_ineligible_school(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", "Never Matches")
        evaluate_campaign(c, self.ceo)
        ev = c.evaluations.filter(school=self.school).first()
        self.assertEqual(ev.status, "not_eligible")
        self.client.force_login(self.ceo)
        self.client.post(reverse("settings"), {
            "action": "offer_select", "offer_id": c.pk, "selected": [ev.pk]})
        ev.refresh_from_db()
        self.assertFalse(ev.selected)

    def test_redemption_limit_is_enforced(self):
        c = self._campaign(max_redemptions=1, status="active",
                           starts_at=date.today())
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        ev = c.evaluations.filter(school=self.school).first()
        self.assertEqual(ev.status, "eligible")
        ev.selected = True
        ev.save()
        self.client.force_login(self.ceo)
        url = reverse("settings")
        self.client.post(url, {"action": "offer_redeem", "offer_id": c.pk,
                               "evaluation_id": ev.pk})
        self.assertEqual(OfferRedemption.objects.filter(campaign=c).count(), 1)
        ev.refresh_from_db()
        self.assertEqual(ev.status, "already_redeemed")

    def test_notifications_are_not_duplicated(self):
        c = self._campaign(status="active", starts_at=date.today())
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        c.evaluations.update(selected=True)
        self.client.force_login(self.ceo)
        url = reverse("settings")
        self.client.post(url, {"action": "offer_notify", "offer_id": c.pk})
        self.assertEqual(Notification.objects.filter(school=self.school).count(), 1)
        self.client.post(url, {"action": "offer_notify", "offer_id": c.pk})
        self.assertEqual(Notification.objects.filter(school=self.school).count(), 1)

    def test_discount_is_capped_by_maximum_amount(self):
        c = self._campaign(discount_value=50, max_discount_amount=1000)
        original, discount, final = c.price_quote(Decimal("10000"))
        self.assertEqual(original, Decimal("10000"))
        self.assertEqual(discount, Decimal("1000.00"))
        self.assertEqual(final, Decimal("9000.00"))

    def test_control_tower_offers_tab_renders_for_ceo_only(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        self.client.force_login(self.ceo)
        response = self.client.get(reverse("settings") + "?tab=offers")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Offers &amp; Promotions Centre")
        self.assertContains(response, "School eligibility workspace")
        self.assertContains(response, "Evaluate eligible schools")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("settings") + "?tab=offers")
        self.assertEqual(response.status_code, 302)

    def test_export_returns_excel(self):
        c = self._campaign()
        self._rule(c, "plan_name", "eq", self.plan.name)
        evaluate_campaign(c, self.ceo)
        self.client.force_login(self.ceo)
        response = self.client.get(
            reverse("settings") + f"?tab=offers&offer={c.pk}&offers_export=all")
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])

    def test_saving_conditions_evaluates_the_audience_immediately(self):
        """A campaign saved with conditions must show its qualifying schools."""
        self.client.force_login(self.ceo)
        self.client.post(reverse("settings"), {
            "action": "offer_save", "name": "Student offer", "code": "STUDENT2",
            "discount_type": "percentage", "discount_value": "10",
            "rule_group": ["1"], "rule_field": ["plan_name"],
            "rule_operator": ["eq"], "rule_value": [self.plan.name],
            "plans": [self.plan.pk],
        })
        c = OfferCampaign.objects.get(code="STUDENT2")
        self.assertEqual(c.status, "evaluated")
        ev = c.evaluations.filter(
            rule_version=c.rule_version, school=self.school).first()
        self.assertIsNotNone(ev)
        self.assertEqual(ev.status, "eligible")
        response = self.client.get(
            reverse("settings") + f"?tab=offers&offer={c.pk}")
        self.assertContains(response, "Eligible Academy")

    def test_school_sees_launched_offer_without_control_tower_visit(self):
        from .offer_claims import claimable_offers
        c = self._campaign(status="active")
        self._rule(c, "plan_name", "eq", self.plan.name)
        rows = claimable_offers(self.school)
        self.assertEqual([row["campaign"].pk for row in rows], [c.pk])
        self.assertTrue(OfferEvaluation.objects.filter(
            campaign=c, rule_version=c.rule_version, school=self.school,
            status="eligible").exists())

    def test_selected_audience_only_shows_picked_schools(self):
        from .offer_claims import claimable_offers
        c = self._campaign(status="active", audience_mode="selected")
        self._rule(c, "plan_name", "eq", self.plan.name)
        # Eligible schools are pre-selected, so the offer is claimable.
        self.assertEqual([row["campaign"].pk for row in claimable_offers(self.school)],
                         [c.pk])
        # Deselecting the school in a hand-picked audience hides the offer.
        c.evaluations.update(selected=False)
        self.assertEqual(claimable_offers(self.school), [])
        # An automatic audience follows the rules, not the selection flag.
        c.audience_mode = "automatic"
        c.save(update_fields=["audience_mode"])
        self.assertEqual([row["campaign"].pk for row in claimable_offers(self.school)],
                         [c.pk])

    def test_redeeming_another_campaign_does_not_disqualify_a_school(self):
        old = self._campaign(code="OLD15")
        OfferRedemption.objects.create(
            campaign=old, school=self.school, original_amount=10000,
            discount_amount=1500, final_amount=8500)
        c = self._campaign(code="NEW20")
        self._rule(c, "plan_name", "eq", self.plan.name)
        rows = evaluate_campaign(c, self.ceo)
        row = next(r for r in rows if r["school"].pk == self.school.pk)
        self.assertEqual(row["status"], "eligible")
