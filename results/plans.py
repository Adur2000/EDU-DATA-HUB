"""Subscription plan engine.

The CEO defines plans (price, billing cycle, capacity, module preset) in the
advanced System Settings page. Assigning a plan to a school creates its
SchoolSubscription, syncs the denormalized School fields, updates the billing
config and applies the plan's module preset to the school's feature-access
matrix — so the plan is genuinely enforced across the whole system:
student/teacher caps in the add-forms, module visibility in the sidebar and
expiry via the existing @subscription_required decorator.
"""
from datetime import date, timedelta

from django.db.models import BooleanField

from .models import (
    School,
    SchoolSubscription,
    SubscriptionPlan,
    SchoolBillingConfig,
    SchoolFeatureAccess,
    Student,
    Teacher,
)

CYCLE_DAYS = {"monthly": 30, "quarterly": 90, "term": 120, "yearly": 365}

CORE_MODULES = [
    "students", "teachers", "attendance", "exams", "results", "classes",
    "timetable", "fees", "analytics", "staff", "events", "documents",
    "accounts", "teacher_attendance", "export_results",
]
EXTENDED_MODULES = [
    "transport", "health", "communication", "library", "sports", "alumni",
    "erp", "accounting", "hr", "tuition", "assets",
]

MODULE_CHOICES = [
    (m, m.replace("_", " ").title()) for m in CORE_MODULES + EXTENDED_MODULES
]

DEFAULT_PLANS = [
    dict(
        plan_type="trial", name="Free Trial", price=0, billing_cycle="monthly",
        trial_days=14, max_students=200, max_teachers=20,
        support_level="basic", sort_order=1,
        description="14-day free trial. Core academics, attendance and results.",
        modules=CORE_MODULES + ["communication", "library"]),
    dict(
        plan_type="starter", name="Starter", price=5000, billing_cycle="term",
        trial_days=0, max_students=500, max_teachers=40,
        support_level="basic", sort_order=2,
        description="For growing schools: core academics plus communication, "
                    "library and transport.",
        modules=CORE_MODULES + ["communication", "library", "transport"]),
    dict(
        plan_type="growth", name="Growth", price=12000, billing_cycle="term",
        trial_days=0, max_students=1500, max_teachers=100,
        support_level="priority", sort_order=3,
        description="Health, library and full finance for established schools.",
        modules=CORE_MODULES + ["communication", "library", "transport",
                                "health", "accounting", "hr"]),
    dict(
        plan_type="enterprise", name="Enterprise", price=30000,
        billing_cycle="yearly", trial_days=0, max_students=0, max_teachers=0,
        support_level="dedicated", sort_order=4,
        description="Everything unlocked: all modules, unlimited capacity and "
                    "a dedicated manager.",
        modules=CORE_MODULES + EXTENDED_MODULES),
]


def seed_default_plans():
    """Create the built-in tiers when they are missing (never overwrites edits)."""
    for data in DEFAULT_PLANS:
        SubscriptionPlan.objects.get_or_create(
            plan_type=data["plan_type"], defaults=data)


def plan_for_school(school):
    """Return (SubscriptionPlan|None, SchoolSubscription|None) for a school."""
    sub = SchoolSubscription.objects.filter(school=school) \
        .select_related("plan").first()
    if sub is None:
        return None, None
    if sub.plan is not None:
        return sub.plan, sub
    return SubscriptionPlan.objects.filter(plan_type=sub.plan_type).first(), sub


def plan_limit_reached(school, kind="students"):
    """True when the school's current plan caps this kind and the cap is hit."""
    plan, sub = plan_for_school(school)
    if plan is None or sub is None:
        return False
    if not sub.is_active or not sub.is_valid():
        return False
    if kind == "students" and plan.max_students:
        return Student.objects.filter(school=school).count() >= plan.max_students
    if kind == "teachers" and plan.max_teachers:
        return Teacher.objects.filter(school=school).count() >= plan.max_teachers
    return False


def apply_plan_to_school(plan, school, start_date=None, end_date=None):
    """Assign a plan to a school and apply it across the system.

    - Creates/updates the SchoolSubscription (start/end from billing cycle).
    - Syncs the denormalized School subscription fields.
    - Updates the school's billing config from the plan defaults.
    - Applies the plan's module preset to the feature-access matrix, which is
      what gates every school user's sidebar and reports.
    """
    start = start_date or date.today()
    end = end_date or start + timedelta(
        days=CYCLE_DAYS.get(plan.billing_cycle, 120))

    type_map = {"trial": "trial", "custom": "custom"}
    mapped = type_map.get(plan.plan_type, "paid")

    sub, _ = SchoolSubscription.objects.update_or_create(
        school=school,
        defaults={
            "plan": plan,
            "plan_type": mapped,
            "start_date": start,
            "end_date": end,
            "is_active": True,
        })

    school.subscription_plan = mapped
    school.subscription_expiry = end
    school.save(update_fields=["subscription_plan", "subscription_expiry"])

    billing, _ = SchoolBillingConfig.objects.get_or_create(school=school)
    billing.subscription_fee = plan.price
    billing.trial_days = plan.trial_days
    billing.max_students = plan.max_students
    billing.is_active = True
    billing.save()

    access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
    for fld in SchoolFeatureAccess._meta.get_fields():
        if not isinstance(fld, BooleanField):
            continue
        setattr(access, fld.name, fld.name in plan.modules)
    access.save()

    return sub
