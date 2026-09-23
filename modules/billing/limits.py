"""Tenant limit guards — students and teachers cannot outgrow their plan.

Built on the existing ``results.plans.plan_limit_reached`` helper so the cap
comes from the school's active SubscriptionPlan exactly as the add-forms
already enforce. Raising ``PlanLimitExceeded`` here protects every write path
(ORM, admin, imports), not just the forms.
"""
from django.core.exceptions import ValidationError

from results.plans import plan_limit_reached

from modules.billing.services.plan_activator import PlanLimitExceeded


def _kind(model):
    return "teachers" if model.__name__.lower() == "teacher" else "students"


def enforce_plan_limit(sender, instance, **kwargs):
    """pre_save hook: block NEW rows that would exceed the plan's cap.

    Updates to existing rows are always allowed (e.g. editing a name must
    never fail because the school is at capacity).
    """
    if kwargs.get("raw"):
        return  # raw load (fixtures/loaddata): never enforce limits
    if instance.pk and sender.objects.filter(pk=instance.pk).exists():
        return  # update, not a new admission
    school = getattr(instance, "school", None)
    if school is None:
        return
    kind = _kind(sender)
    if plan_limit_reached(school, kind):
        limit = _current_limit(school, kind)
        raise PlanLimitExceeded(
            f"Plan limit reached: your subscription allows {limit} {kind}. "
            "Upgrade your plan to add more.",
            details={kind: {"limit": limit}},
        )


def _current_limit(school, kind):
    from results.plans import plan_for_school

    plan, _ = plan_for_school(school)
    if plan is None:
        return "a"
    return plan.max_teachers if kind == "teachers" else plan.max_students
