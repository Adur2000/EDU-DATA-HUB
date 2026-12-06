"""PlanActivator — atomically activate a plan after a successful payment.

Builds on the proven ``results.plans.apply_plan_to_school`` so the
SchoolSubscription, denormalised School fields, billing config and the
feature-access matrix all update exactly the way the rest of the system
expects. Money is booked by the PaymentOrchestrator (single ledger writer);
this service owns *entitlement*: expiry, audit log, notifications and the
async confirmation emails.
"""
import logging
from datetime import date, timedelta

from django.db import transaction
from django.utils import timezone

from ..models import PlanActivationLog, UpgradeDowngrade

logger = logging.getLogger(__name__)

#: Billing-cycle → days (mirrors results.plans.CYCLE_DAYS for this app's cycles).
CYCLE_DAYS = {"monthly": 30, "per_term": 90, "term": 120, "quarterly": 90, "yearly": 365}


class PlanLimitExceeded(Exception):
    """Raised when the school's current usage cannot fit the new plan."""

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or {}


class PlanActivator:
    # ------------------------------------------------------------- helpers
    @staticmethod
    def _validate_capacity(school, plan):
        """A downgrade/switch cannot be activated while usage exceeds caps."""
        from results.models import Student, Teacher

        problems = {}
        students = Student.objects.filter(school=school).count()
        teachers = Teacher.objects.filter(school=school).count()
        if plan.max_students and students > plan.max_students:
            problems["students"] = {"current": students, "limit": plan.max_students}
        if plan.max_teachers and teachers > plan.max_teachers:
            problems["teachers"] = {"current": teachers, "limit": plan.max_teachers}
        if problems:
            raise PlanLimitExceeded(
                "Current usage exceeds this plan's limits — upgrade instead, or "
                "reduce usage before switching.",
                details=problems,
            )

    @classmethod
    def _validity(cls, school, plan, start_from_today=False):
        """Return (start_date, end_date) for the new period.

        Renewals while still active extend from the current expiry (no lost
        days, no overlap). Upgrades and lapsed subscriptions start today.
        """
        days = CYCLE_DAYS.get(plan.billing_cycle, 120)
        today = date.today()
        sub = getattr(school, "schoolsubscription", None)
        current_end = sub.end_date if sub else None
        still_active = bool(
            not start_from_today and current_end and current_end >= today
            and (sub.is_active if sub is not None else False)
        )
        start = current_end + timedelta(days=1) if still_active else today
        return start, start + timedelta(days=days)

    # ------------------------------------------------------------- activate
    @classmethod
    def activate(cls, school, plan, invoice=None, payment_attempt=None,
                 activated_by="system", amount_paid=None, payment_method="",
                 start_from_today=False):
        """Activate/renew ``plan`` for ``school`` inside one transaction.

        Returns the created ``PlanActivationLog``. Raises ``PlanLimitExceeded``
        when the school's usage cannot fit the plan (nothing is changed).
        """
        from results.models import AuditLog, Notification, TuitionEntitlement
        from results.plans import apply_plan_to_school, validate_plan_for_school

        cls._validate_capacity(school, plan)
        # A tuition-only customer and a full-school customer are different
        # products. Refuse a cross-product activation before money is booked.
        validate_plan_for_school(plan, school)

        with transaction.atomic():
            school = type(school).objects.select_for_update().get(pk=school.pk)
            from results.models import SubscriptionPlan

            previous_plan = (
                SubscriptionPlan.objects.filter(pk=school.schoolsubscription.plan_id).first()
                if getattr(school, "schoolsubscription", None) else None
            )
            previous_expiry = (
                school.schoolsubscription.end_date
                if getattr(school, "schoolsubscription", None) else school.subscription_expiry
            )

            start_date, end_date = cls._validity(school, plan, start_from_today)
            updated_by = payment_attempt.initiated_by if payment_attempt else None
            apply_plan_to_school(
                plan, school, start_date=start_date, end_date=end_date,
                updated_by=updated_by,
            )

            amount = amount_paid
            if amount is None:
                amount = invoice.amount if invoice else plan.price
            method = payment_method or (payment_attempt.payment_method if payment_attempt else "")

            log = PlanActivationLog.objects.create(
                school=school, plan=plan, invoice=invoice,
                payment_attempt=payment_attempt, activated_by=str(activated_by),
                previous_plan=previous_plan, previous_expiry=(
                    timezone.make_aware(
                        timezone.datetime.combine(previous_expiry, timezone.datetime.min.time())
                    ) if previous_expiry else None
                ),
                new_expiry=timezone.make_aware(
                    timezone.datetime.combine(end_date, timezone.datetime.min.time())
                ),
                amount_paid=amount, payment_method=method,
            )

            AuditLog.objects.create(
                user=None if activated_by == "system" else
                (payment_attempt.initiated_by if payment_attempt else None),
                school=school,
                action=f"Subscription activated: {plan.name} until {end_date:%d %b %Y}",
                action_type="plan_activation",
                model_name="PlanActivationLog",
                object_id=str(log.pk),
            )

            if plan.audience == "tuition":
                entitlement = TuitionEntitlement.objects.filter(school=school).first()
                AuditLog.objects.create(
                    user=updated_by, school=school,
                    action=(f"Tuition Management activated: {plan.name} "
                            f"({entitlement.get_plan_display() if entitlement else plan.tuition_tier}) "
                            f"until {end_date:%d %b %Y}"),
                    action_type="tuition_activation", module="tuition",
                    model_name="TuitionEntitlement",
                    object_id=str(entitlement.pk) if entitlement else "",
                )
                Notification.objects.create(
                    school=school,
                    message=(f"Your Tuition Management plan {plan.name} is active "
                             f"until {end_date.strftime('%d %b %Y')}. The tuition "
                             "room is now unlocked."),
                )
            else:
                Notification.objects.create(
                    school=school,
                    message=(f"Your {plan.name} plan is now active until "
                             f"{end_date.strftime('%d %b %Y')}. Thank you for staying with us!"),
                )

            # Async email dispatch — queue rows only, never SMTP in-request.
            from ..tasks import queue_confirmation_emails
            queue_confirmation_emails(log.pk)

        logger.info("Activated %s for school %s until %s", plan, school.pk, end_date)
        return log

    # --------------------------------------------------------- group plans
    @classmethod
    def activate_group(cls, group, plan, invoice=None, payment_attempt=None,
                       activated_by="system", amount_paid=None,
                       payment_method="", start_from_today=False):
        """Activate/renew a multi-campus group's plan from one payment.

        The group is the billing subject: ``results.groups.apply_plan_to_group``
        cascades the plan to every member school (subscription dates, capacity
        and the module matrix) inside this transaction, so a paid group invoice
        unlocks all its campuses without anybody pressing Activate.

        Returns the single ``PlanActivationLog`` row for the group.
        """
        from results.groups import apply_plan_to_group, validate_plan_for_group
        from results.models import AuditLog, Notification

        validate_plan_for_group(plan, group)
        # Every campus must still fit the plan's per-school caps; refusing the
        # whole payment leaves nothing half-activated.
        for member in group.schools.all():
            cls._validate_capacity(member, plan)

        with transaction.atomic():
            group = type(group).objects.select_for_update().get(pk=group.pk)
            previous_plan = group.plan
            previous_expiry = group.end_date

            today = date.today()
            days = CYCLE_DAYS.get(plan.billing_cycle, 120)
            still_active = bool(
                not start_from_today and previous_expiry
                and previous_expiry >= today
                and group.status in ("active", "trial"))
            start_date = previous_expiry + timedelta(days=1) if still_active else today
            end_date = start_date + timedelta(days=days)

            amount = amount_paid
            if amount is None:
                amount = invoice.amount if invoice else plan.price
            method = payment_method or (
                payment_attempt.payment_method if payment_attempt else "")
            reference = (
                (invoice.payment_reference if invoice else "")
                or (payment_attempt.provider_reference if payment_attempt else ""))

            apply_plan_to_group(
                plan, group, start_date=start_date, end_date=end_date,
                updated_by=(payment_attempt.initiated_by
                            if payment_attempt else None),
                amount_paid=amount, payment_reference=reference,
            )

            log = PlanActivationLog.objects.create(
                school=None, group=group, plan=plan, invoice=invoice,
                payment_attempt=payment_attempt, activated_by=str(activated_by),
                previous_plan=previous_plan,
                previous_expiry=(
                    timezone.make_aware(timezone.datetime.combine(
                        previous_expiry, timezone.datetime.min.time()))
                    if previous_expiry else None),
                new_expiry=timezone.make_aware(timezone.datetime.combine(
                    end_date, timezone.datetime.min.time())),
                amount_paid=amount, payment_method=method,
            )

            AuditLog.objects.create(
                user=(payment_attempt.initiated_by if payment_attempt else None),
                school=None,
                action=(f"Group plan activated: {group.name} — {plan.name} "
                        f"until {end_date:%d %b %Y}"),
                action_type="plan_activation", module="billing",
                model_name="PlanActivationLog", object_id=str(log.pk),
            )

            # Each campus understands it is covered by the group's payment.
            Notification.objects.bulk_create([
                Notification(
                    school=member,
                    message=(f"{group.name}: your {plan.name} group plan is now "
                             f"active until {end_date:%d %b %Y}. All included "
                             "modules are unlocked."))
                for member in group.schools.all()
            ])

            from ..tasks import queue_confirmation_emails
            queue_confirmation_emails(log.pk)

        logger.info("Activated group %s on %s until %s", group.pk, plan, end_date)
        return log

    # ------------------------------------------------------------ upgrades
    @classmethod
    def upgrade(cls, school, new_plan, invoice=None, payment_attempt=None,
                activated_by="system"):
        """Mid-cycle upgrade: credit unused days, charge the difference,
        restart validity from today."""
        old_plan = (
            school.schoolsubscription.plan if getattr(school, "schoolsubscription", None)
            else None
        )
        if old_plan is None or old_plan.pk == new_plan.pk:
            return cls.activate(school, new_plan, invoice, payment_attempt, activated_by)

        days = CYCLE_DAYS.get(old_plan.billing_cycle, 120)
        sub = school.schoolsubscription
        remaining = max(0, (sub.end_date - date.today()).days) if sub.end_date else 0
        credit = round(float(old_plan.price) * remaining / days, 2)
        charge = max(0.0, round(float(new_plan.price) - credit, 2))

        UpgradeDowngrade.record(
            school=school, direction=UpgradeDowngrade.Direction.UPGRADE,
            from_plan=old_plan, to_plan=new_plan,
            prorated_credit=credit, amount_charged=charge,
        )
        if payment_attempt is not None:
            payment_attempt.meta = {**(payment_attempt.meta or {}), "start_from_today": True}
            payment_attempt.save(update_fields=["meta"])

        return cls.activate(
            school, new_plan, invoice=invoice, payment_attempt=payment_attempt,
            activated_by=activated_by, amount_paid=charge,
            payment_method="upgrade_prorated", start_from_today=True,
        )

    # ---------------------------------------------------------- downgrades
    @classmethod
    def downgrade(cls, school, new_plan, activated_by="system"):
        """Downgrades apply at the end of the current cycle only."""
        sub = getattr(school, "schoolsubscription", None)
        if sub and sub.end_date and sub.end_date >= date.today():
            cls._validate_capacity(school, new_plan)
            UpgradeDowngrade.record(
                school=school, direction=UpgradeDowngrade.Direction.DOWNGRADE,
                from_plan=sub.plan, to_plan=new_plan,
                scheduled_for=sub.end_date,
            )
            return None
        return cls.activate(school, new_plan, activated_by=activated_by)
