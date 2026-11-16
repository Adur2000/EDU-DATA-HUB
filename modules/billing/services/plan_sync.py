"""PlanSyncService — propagate Control Tower plan edits to active schools.

Safe-sync strategy (see the Control Tower plan editor spec):

1. Only **active** subscriptions on this plan are touched
   (``is_active=True`` and ``end_date >= today``) — lapsed schools pick the
   edited plan up at their next activation.
2. Limits and the feature-access matrix are re-applied instantly via
   ``results.plans.apply_plan_to_school``.
3. The subscription's existing ``start_date`` / ``end_date`` are passed
   straight back through, so a plan edit **never** moves a school's validity:
   price and billing-cycle changes only take effect on the next invoice /
   renewal.
4. Historical invoices and the immutable ``LedgerEntry`` journal are never
   touched — money already booked stays booked.
5. Every sync writes an ``AuditLog`` entry ("Plan [Name] edited by [Admin].
   Synced to [X] active schools.").
"""
import logging
from datetime import date

from django.db import transaction

logger = logging.getLogger(__name__)


class PlanSyncService:
    """Applies plan edits to the schools currently subscribed to the plan."""

    @classmethod
    @transaction.atomic
    def sync_active_subscriptions(cls, plan, edited_by=None):
        """Re-apply ``plan`` to every active subscription of that plan.

        Returns the number of schools synced. Safe to call on every save —
        it is idempotent and never alters validity dates.
        """
        from results.models import AuditLog, SchoolSubscription
        from results.plans import apply_plan_to_school

        today = date.today()
        subs = list(
            SchoolSubscription.objects.select_related("school").filter(
                plan=plan, is_active=True, end_date__gte=today
            )
        )

        synced = 0
        for sub in subs:
            # Preserve the school's current period: only limits, billing
            # cache and the module matrix are refreshed.
            apply_plan_to_school(
                plan, sub.school,
                start_date=sub.start_date,
                end_date=sub.end_date,
                updated_by=edited_by,
            )
            synced += 1

        who = getattr(edited_by, "username", None) or "system"
        AuditLog.objects.create(
            user=edited_by if getattr(edited_by, "pk", None) else None,
            school=None,
            action=(f"Plan {plan.name} edited by {who}. "
                    f"Synced to {synced} active schools."),
            action_type="plan_sync",
            module="billing",
            model_name="SubscriptionPlan",
            object_id=str(plan.pk),
            action_details=(
                f"price={plan.price}, cycle={plan.billing_cycle}, "
                f"max_students={plan.max_students}, "
                f"max_teachers={plan.max_teachers}, "
                f"modules={len(plan.modules)}"),
        )
        logger.info("Plan %s synced to %s active schools", plan.pk, synced)
        return synced
