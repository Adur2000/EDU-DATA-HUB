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
from decimal import Decimal

from django.db.models import BooleanField

from .models import (
    School,
    SchoolSubscription,
    SubscriptionPlan,
    SchoolBillingConfig,
    SchoolFeatureAccess,
    Student,
    Teacher,
    TuitionEntitlement,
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
    # ---- School-group products (multi-campus customers) -------------
    # `max_schools` is the seat allowance: it decides how many schools the
    # group may run, and results.groups refuses to add one more.
    dict(
        plan_type="group_starter", name="Group Starter", price=45000,
        billing_cycle="term", trial_days=14, max_students=600,
        max_teachers=50, max_schools=3, support_level="basic", sort_order=8,
        audience="group",
        description="Up to 3 schools on one account: core academics, fees, "
                    "communication, library and transport.",
        modules=CORE_MODULES + ["communication", "library", "transport",
                                "health"]),
    dict(
        plan_type="group_growth", name="Group Growth", price=120000,
        billing_cycle="term", trial_days=0, max_students=1200,
        max_teachers=150, max_schools=10, support_level="priority",
        sort_order=9, audience="group",
        description="Up to 10 schools with finance, HR, accounting, analytics "
                    "and priority support across the group.",
        modules=CORE_MODULES + ["communication", "library", "transport",
                                "health", "accounting", "hr", "assets",
                                "sports", "alumni"]),
    dict(
        plan_type="group_enterprise", name="Group Enterprise", price=350000,
        billing_cycle="yearly", trial_days=0, max_students=0,
        max_teachers=0, max_schools=0, support_level="dedicated",
        sort_order=10, audience="group",
        description="Unlimited schools, every module, unlimited capacity and "
                    "a dedicated group manager.",
        modules=CORE_MODULES + EXTENDED_MODULES),
    # Tuition Management-only products. These plans deliberately include only
    # the tuition module; a tuition-only tenant must never receive the full
    # school platform just because it paid for the tuition room.
    dict(
        plan_type="tuition_basic", name="Tuition Basic", price=4500,
        billing_cycle="term", trial_days=14, max_students=0, max_teachers=0,
        support_level="basic", sort_order=5, audience="tuition",
        tuition_tier="basic",
        description="Standalone tuition centre: tuition room, students, tutors, "
                    "sessions and receipts.",
        modules=["tuition"]),
    dict(
        plan_type="tuition_standard", name="Tuition Standard", price=8500,
        billing_cycle="term", trial_days=14, max_students=0, max_teachers=0,
        support_level="priority", sort_order=6, audience="tuition",
        tuition_tier="standard",
        description="Growing tuition centre with the complete tuition workflow "
                    "and priority support.",
        modules=["tuition"]),
    dict(
        plan_type="tuition_premium", name="Tuition Premium", price=12500,
        billing_cycle="term", trial_days=14, max_students=0, max_teachers=0,
        support_level="dedicated", sort_order=7, audience="tuition",
        tuition_tier="premium",
        description="Multi-branch tuition business: the full tuition suite with "
                    "a dedicated manager.",
        modules=["tuition"]),
]


def seed_default_plans():
    """Create the built-in tiers when they are missing (never overwrites edits)."""
    for data in DEFAULT_PLANS:
        SubscriptionPlan.objects.get_or_create(
            plan_type=data["plan_type"], defaults=data)


def plan_for_school(school, sub=None):
    """Return (SubscriptionPlan|None, SchoolSubscription|None) for a school.

    A grouped school is sold through its group, so the group's plan is the
    truth for display and capacity even before the cascade has written the
    school's own subscription row. Pass ``sub`` when the caller already holds
    the row for this request (the plan-limit middleware does).
    """
    if sub is None:
        sub = SchoolSubscription.objects.filter(school=school) \
            .select_related("plan").first()
    group = getattr(school, "group", None)
    if group is not None and group.plan_id:
        return group.plan, sub
    if sub is None:
        return None, None
    if sub.plan is not None:
        return sub.plan, sub
    return SubscriptionPlan.objects.filter(plan_type=sub.plan_type).first(), sub


def expected_audience_for_school(school):
    """The only plan family a tenant may be placed on."""
    return "tuition" if getattr(school, "tenant_mode", "full_school") == "tuition_only" else "school"


def validate_plan_for_school(plan, school):
    """Raise ValueError when a plan belongs to the wrong product.

    This is the money-side guardrail: a full-school plan must never be used to
    open a tuition-only tenant, and a tuition plan must never replace a
    school's whole platform subscription.
    """
    expected = expected_audience_for_school(school)
    actual = getattr(plan, "audience", "school") or "school"
    if expected == "school" and actual == "group":
        # A group plan is sold to the group and cascaded to its members, so it
        # may only reach a school that actually belongs to a group.
        if not getattr(school, "group_id", None):
            raise ValueError(
                "This is a School Group plan. Add the school to a group first "
                "(Control Tower → Add School → School groups), or choose a "
                "single-school plan."
            )
        return
    if actual != expected:
        if expected == "tuition":
            raise ValueError(
                "This is a full-school plan. Choose a Tuition Management-only "
                "plan for this customer."
            )
        raise ValueError(
            "This is a Tuition Management-only plan. Choose a full-school plan "
            "for this customer."
        )


def sync_tuition_entitlement(plan, school, start_date, end_date, updated_by=None):
    """Keep a paid tuition plan and its product entitlement in lock-step.

    ``TuitionEntitlement`` is the authoritative gate for the tuition room, so
    activation/renewal must write it in the same transaction as the platform
    subscription. This is what makes a tuition payment unlock the portal
    without a second manual step in Control Tower.
    """
    if getattr(plan, "audience", "school") != "tuition":
        return None
    status = "trial" if plan.plan_type == "trial" else "active"
    tier = getattr(plan, "tuition_tier", None) or "standard"
    entitlement, _ = TuitionEntitlement.objects.update_or_create(
        school=school,
        defaults={
            "status": status,
            "plan": tier,
            "start_date": start_date,
            "end_date": end_date,
            "notes": (f"Auto-activated by {plan.name} · "
                      f"{start_date:%d %b %Y} to {end_date:%d %b %Y}"),
            "updated_by": updated_by,
        },
    )
    return entitlement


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


def apply_plan_to_school(plan, school, start_date=None, end_date=None,
                         updated_by=None):
    """Assign a plan to a school and apply it across the system.

    - Creates/updates the SchoolSubscription (start/end from billing cycle).
    - Syncs the denormalized School subscription fields.
    - Updates the school's billing config from the plan defaults.
    - Applies the plan's module preset to the feature-access matrix, which is
      what gates every school user's sidebar and reports.
    """
    # Money guardrail: every caller, including future ones, must match the
    # plan family to the tenant product before anything is activated.
    validate_plan_for_school(plan, school)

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
    # A grouped school is paid for once, by its group — never billed the group
    # price a second time on its own account.
    billing.subscription_fee = Decimal("0") if school.group_id else plan.price
    billing.trial_days = plan.trial_days
    billing.max_students = plan.max_students
    billing.is_active = True
    billing.save()

    access, _ = SchoolFeatureAccess.objects.get_or_create(school=school)
    for fld in SchoolFeatureAccess._meta.get_fields():
        if not isinstance(fld, BooleanField):
            continue
        setattr(access, fld.name, fld.name in plan.modules)
    if getattr(plan, "audience", "school") == "tuition":
        # The product entitlement is the gate for a tuition-only tenant; the
        # module flag alone is not enough when an explicit row exists.
        access.tuition = True
    access.save()

    sync_tuition_entitlement(plan, school, start, end, updated_by=updated_by)
    return sub
