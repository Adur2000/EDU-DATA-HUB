"""Offers, promotions and automatic school eligibility for the Control Tower.

This module is the commercial layer that sits on top of the existing plan
catalog, subscriptions, subscription invoices and product entitlements. It
deliberately does **not** touch plan prices, payment callbacks or the
subscription activation service: a campaign only describes a promotion and
records which existing schools qualify, with the evidence behind each
decision.

All eligibility decisions are made server-side from database rows. School
IDs posted by the browser are never trusted — they are only used to look up
rows that this campaign already evaluated.
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings as dj_settings
from django.contrib import messages
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags

from .models import (
    AuditLog,
    Notification,
    OfferCampaign,
    OfferEvaluation,
    OfferRedemption,
    OfferRule,
    School,
    SchoolAdmin,
    SchoolControl,
    SchoolFeatureAccess,
    SchoolSubscription,
    Student,
    SubscriptionPlan,
)

# ─────────────────────────────────────────────────────────────────────────────
# Condition catalog
# ─────────────────────────────────────────────────────────────────────────────

FIELD_META = {
    "school_name": {
        "group": "A. School information",
        "operators": ["contains", "eq", "ne"],
        "hint": "e.g. Hillside",
        "source": "School.name",
    },
    "school_code": {
        "group": "A. School information",
        "operators": ["eq", "contains", "ne"],
        "hint": "e.g. SCH0004",
        "source": "School.code",
    },
    "tenant_mode": {
        "group": "A. School information",
        "operators": ["eq"],
        "hint": "tuition_only / full_school",
        "source": "School.tenant_mode",
    },
    "school_status": {
        "group": "A. School information",
        "operators": ["eq", "ne"],
        "hint": "active / suspended",
        "source": "SchoolControl.is_suspended",
    },
    "school_age_days": {
        "group": "A. School information",
        "operators": ["gte", "lte"],
        "hint": "number of days",
        "source": "School.created_at",
    },
    "plan_name": {
        "group": "B. Subscription information",
        "operators": ["eq", "in"],
        "hint": "plan name, or comma-separated names",
        "source": "SchoolSubscription.plan",
    },
    "subscription_status": {
        "group": "B. Subscription information",
        "operators": ["eq", "ne"],
        "hint": "active / expired / trial / none",
        "source": "SchoolSubscription",
    },
    "subscription_ends_within": {
        "group": "B. Subscription information",
        "operators": ["lte", "gte"],
        "hint": "days from today",
        "source": "SchoolSubscription.end_date",
    },
    "subscription_starts_within": {
        "group": "B. Subscription information",
        "operators": ["lte", "gte"],
        "hint": "days ago",
        "source": "SchoolSubscription.start_date",
    },
    "billing_cycle": {
        "group": "B. Subscription information",
        "operators": ["eq"],
        "hint": "monthly / quarterly / term / yearly",
        "source": "SubscriptionPlan.billing_cycle",
    },
    "has_subscription": {
        "group": "B. Subscription information",
        "operators": ["is_true", "is_false"],
        "hint": "",
        "source": "SchoolSubscription",
    },
    "outstanding_invoices": {
        "group": "C. Payment information",
        "operators": ["eq", "lte", "gte"],
        "hint": "invoice count (0 = none outstanding)",
        "source": "SubscriptionInvoice status sent/overdue",
    },
    "has_successful_payment": {
        "group": "C. Payment information",
        "operators": ["is_true", "is_false"],
        "hint": "",
        "source": "SubscriptionInvoice status paid",
    },
    "prior_redemptions": {
        "group": "C. Payment information",
        "operators": ["eq", "lte", "gte"],
        "hint": "how many offers the school has redeemed",
        "source": "OfferRedemption",
    },
    "product_adoption": {
        "group": "D. Product adoption",
        "operators": ["eq"],
        "hint": "school / tuition",
        "source": "SubscriptionPlan.audience",
    },
    "uses_module": {
        "group": "D. Product adoption",
        "operators": ["is_true", "is_false"],
        "hint": "module key, e.g. tuition, sports, accounting",
        "source": "SchoolFeatureAccess",
    },
    "is_new_customer": {
        "group": "E. Customer relationship",
        "operators": ["is_true", "is_false"],
        "hint": "",
        "source": "no paid SubscriptionInvoice",
    },
    "previously_expired": {
        "group": "E. Customer relationship",
        "operators": ["is_true", "is_false"],
        "hint": "",
        "source": "current subscription past end date",
    },
    "student_count": {
        "group": "A. School information",
        "operators": ["gte", "lte", "eq"],
        "hint": "student count",
        "source": "Student",
    },
}

# Conditions the commercial spec asks for that this database cannot verify yet.
UNSUPPORTED_CONDITIONS = [
    "Renewal count history (no renewal ledger exists)",
    "Geographic location (no county/town field on School)",
    "Referral source (no referral record linked to schools)",
    "Delivery confirmation for email (provider does not report it)",
    "EduSport / Tuition module usage telemetry (only the enabled flag exists)",
]

STATUS_META = {
    "eligible": {"label": "Eligible", "cls": "ok"},
    "not_eligible": {"label": "Not eligible", "cls": "bad"},
    "review": {"label": "Review required", "cls": "warn"},
    "already_redeemed": {"label": "Already redeemed", "cls": "muted"},
    "offer_expired": {"label": "Offer expired", "cls": "muted"},
    "pending": {"label": "Pending", "cls": "neutral"},
}

LIFECYCLE = [
    ("draft", "Draft"),
    ("conditions", "Conditions configured"),
    ("evaluated", "Eligibility evaluated"),
    ("reviewed", "Audience reviewed"),
    ("submitted", "Submitted for approval"),
    ("approved", "Approved"),
    ("scheduled", "Scheduled"),
    ("active", "Active"),
    ("expired", "Expired"),
    ("archived", "Archived"),
]


# ─────────────────────────────────────────────────────────────────────────────
# Small parsing helpers
# ─────────────────────────────────────────────────────────────────────────────

def _dec(raw, default="0"):
    try:
        return Decimal(str(raw).replace(",", "").strip() or default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _int(raw, default=0):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


def _date(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return timezone.datetime.strptime(raw, "%Y-%m-%d").date()
    except ValueError:
        return None


def _slug_code(name):
    base = "".join(ch for ch in (name or "").upper() if ch.isalnum())[:10]
    base = base or "OFFER"
    candidate = base
    n = 2
    while OfferCampaign.objects.filter(code=candidate).exists():
        candidate = f"{base}{n}"
        n += 1
    return candidate


def _settings_url(campaign=None, anchor=""):
    url = reverse("settings") + "?tab=offers"
    if campaign is not None:
        url += f"&offer={campaign.pk}"
    return url + anchor


def _audit(user, action, obj, details="", school=None):
    AuditLog.objects.create(
        user=user, school=school, action=action, action_type="offer_campaign",
        module="billing", model_name=obj.__class__.__name__,
        object_id=str(obj.pk), action_details=(details or "")[:255],
    )


# ─────────────────────────────────────────────────────────────────────────────
# School evidence bundle — batched reads, no per-school queries
# ─────────────────────────────────────────────────────────────────────────────

def _school_contexts(schools):
    ids = [s.pk for s in schools]
    subs = {
        s.school_id: s
        for s in SchoolSubscription.objects.filter(school_id__in=ids)
        .select_related("plan")
    }
    controls = {
        c.school_id: c for c in SchoolControl.objects.filter(school_id__in=ids)
    }
    access = {
        a.school_id: a for a in SchoolFeatureAccess.objects.filter(school_id__in=ids)
    }
    paid, outstanding = set(), {}
    if _billing_available():
        from modules.billing.models import SubscriptionInvoice
        paid = set(
            SubscriptionInvoice.objects.filter(
                school_id__in=ids, status="paid")
            .values_list("school_id", flat=True))
        outstanding = dict(
            SubscriptionInvoice.objects.filter(
                school_id__in=ids, status__in=("sent", "overdue"))
            .values("school_id").annotate(n=Count("id"))
            .values_list("school_id", "n")
        )
    students = dict(
        Student.objects.filter(school_id__in=ids)
        .values("school_id").annotate(n=Count("id"))
        .values_list("school_id", "n")
    )
    redemptions = dict(
        OfferRedemption.objects.filter(school_id__in=ids)
        .values("school_id").annotate(n=Count("id"))
        .values_list("school_id", "n")
    )
    return {
        "subs": subs, "controls": controls, "access": access, "paid": paid,
        "outstanding": outstanding, "students": students,
        "redemptions": redemptions, "today": timezone.localdate(),
    }


def _billing_available():
    try:
        import modules.billing.models  # noqa: F401
        return True
    except Exception:
        return False


def _feature_field(access, key):
    if access is None:
        return None
    return getattr(access, key, None)


def _status_value(sub, today):
    if sub is None:
        return "none"
    if sub.end_date and sub.end_date < today:
        return "expired"
    if sub.plan_type == "trial":
        return "trial"
    if sub.is_active:
        return "active"
    return "inactive"


def _evaluate_rule(rule, school, ctx):
    """Return (state, actual) where state is True / False / None (unknown)."""
    today = ctx["today"]
    sub = ctx["subs"].get(school.pk)
    plan = sub.plan if sub else None
    control = ctx["controls"].get(school.pk)
    access = ctx["access"].get(school.pk)
    raw = (rule.value or "").strip()
    op = rule.operator
    field = rule.field

    def compare(actual, expected, numeric=False):
        if expected == "":
            return None
        if numeric:
            try:
                a = Decimal(str(actual))
                b = Decimal(expected.replace(",", "").strip())
            except (InvalidOperation, ValueError):
                return None
            if op in ("gte",):
                return a >= b
            if op in ("lte",):
                return a <= b
            return a == b
        a = ("" if actual is None else str(actual)).strip().lower()
        b = str(expected).strip().lower()
        if op == "contains":
            return b in a
        if op == "ne":
            return a != b
        if op == "in":
            choices = [x.strip().lower() for x in b.split(",") if x.strip()]
            return a in choices
        return a == b

    if field == "school_name":
        return compare(school.name, raw), school.name
    if field == "school_code":
        return compare(school.code or "", raw), school.code or "—"
    if field == "tenant_mode":
        return compare(school.tenant_mode, raw), school.get_tenant_mode_display()
    if field == "school_status":
        actual = "suspended" if (control and control.is_suspended) else "active"
        return compare(actual, raw), actual.title()
    if field == "school_age_days":
        if not school.created_at:
            return None, "No registration date"
        age = max((timezone.now() - school.created_at).days, 0)
        return compare(age, raw, numeric=True), f"{age} days"
    if field == "plan_name":
        if plan is None:
            return None, "No plan assigned"
        return compare(plan.name, raw), plan.name
    if field == "subscription_status":
        actual = _status_value(sub, today)
        return compare(actual, raw), actual.title()
    if field == "subscription_ends_within":
        if sub is None or not sub.end_date:
            return None, "No subscription end date"
        days = (sub.end_date - today).days
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            return None, "Invalid day count"
        if op == "lte":
            ok = days <= limit
        else:
            ok = days >= limit
        return ok, f"{days} days left"
    if field == "subscription_starts_within":
        if sub is None:
            return None, "No subscription record"
        days = (today - sub.start_date).days
        try:
            limit = int(raw)
        except (TypeError, ValueError):
            return None, "Invalid day count"
        ok = days <= limit if op == "lte" else days >= limit
        return ok, f"started {days} days ago"
    if field == "billing_cycle":
        if plan is None:
            return None, "No plan / billing cycle"
        return compare(plan.billing_cycle, raw), plan.get_billing_cycle_display()
    if field == "has_subscription":
        actual = sub is not None
        return (actual if op == "is_true" else not actual), ("Yes" if actual else "No")
    if field == "outstanding_invoices":
        n = ctx["outstanding"].get(school.pk, 0)
        return compare(n, raw, numeric=True), f"{n} outstanding"
    if field == "has_successful_payment":
        actual = school.pk in ctx["paid"]
        return (actual if op == "is_true" else not actual), ("Yes" if actual else "No")
    if field == "prior_redemptions":
        n = ctx["redemptions"].get(school.pk, 0)
        return compare(n, raw, numeric=True), f"{n} previous redemption(s)"
    if field == "product_adoption":
        if plan is None:
            return None, "No product / plan"
        return compare(plan.audience or "school", raw), plan.get_audience_display()
    if field == "uses_module":
        if access is None or not raw:
            return None, "No module configuration" if access is None else "Choose a module key"
        value = _feature_field(access, raw)
        if value is None:
            return None, f"Unknown module '{raw}'"
        return (bool(value) if op == "is_true" else not bool(value)), (
            "Enabled" if value else "Disabled")
    if field == "is_new_customer":
        actual = school.pk not in ctx["paid"]
        return (actual if op == "is_true" else not actual), (
            "New customer" if actual else "Existing customer")
    if field == "previously_expired":
        actual = bool(sub and sub.end_date and sub.end_date < today)
        return (actual if op == "is_true" else not actual), (
            "Expired" if actual else "Not expired")
    if field == "student_count":
        n = ctx["students"].get(school.pk, 0)
        return compare(n, raw, numeric=True), f"{n} students"
    return None, "Unsupported condition"


def _explain(campaign):
    """Plain-language sentence for the current rule tree."""
    rules = list(campaign.rules.all())
    if not rules:
        return "No conditions configured yet — every school would be a candidate."
    groups = {}
    for r in rules:
        groups.setdefault(r.group_no, []).append(r)
    joiner = " AND " if campaign.rule_logic == "all" else " OR "
    group_bits = []
    for _, group in sorted(groups.items()):
        bits = []
        for r in group:
            label = r.get_field_display()
            op = r.get_operator_display()
            if r.operator in ("is_true", "is_false"):
                bits.append(f"{label} {op}")
            else:
                bits.append(f"{label} {op} {r.value or '—'}")
        group_bits.append("(" + " AND ".join(bits) + ")")
    return f"Target schools where {joiner.join(group_bits)}."


# ─────────────────────────────────────────────────────────────────────────────
# The eligibility engine
# ─────────────────────────────────────────────────────────────────────────────

def evaluate_campaign(campaign, user, only_school=None):
    """Evaluate every school against the campaign's current rule version."""
    rules = list(campaign.rules.all())
    if not rules:
        raise ValueError("Add at least one eligibility condition before evaluating.")

    version = campaign.rule_version or 1
    schools_qs = School.objects.all().order_by("name")
    if only_school is not None:
        schools_qs = schools_qs.filter(pk=only_school.pk)
    if campaign.product_scope == "tuition":
        schools_qs = schools_qs.filter(tenant_mode="tuition_only")
    elif campaign.product_scope == "school":
        schools_qs = schools_qs.exclude(tenant_mode="tuition_only")

    schools = list(schools_qs.only(
        "id", "name", "code", "tenant_mode", "created_at", "subscription_expiry",
        "subscription_plan"))
    ctx = _school_contexts(schools)

    groups = {}
    for r in rules:
        groups.setdefault(r.group_no, []).append(r)

    plans = list(campaign.plans.all())
    default_plan = plans[0] if plans else None
    today = ctx["today"]
    expires_today = campaign.ends_at is not None and campaign.ends_at < today
    redeemed_school_ids = set(
        OfferRedemption.objects.filter(campaign=campaign)
        .values_list("school_id", flat=True))

    rows = []
    for school in schools:
        sub = ctx["subs"].get(school.pk)
        plan = (sub.plan if sub and sub.plan else None) or default_plan
        if plan is None:
            plan = SubscriptionPlan.objects.filter(is_active=True).order_by("price").first()
        original, discount, final = campaign.price_quote(
            plan.price if plan else 0)

        detail = []
        group_states = []
        for group_no, group_rules in sorted(groups.items()):
            rule_states = []
            for rule in group_rules:
                passed, actual = _evaluate_rule(rule, school, ctx)
                rule_states.append(passed)
                detail.append({
                    "group": group_no,
                    "condition": rule.get_field_display(),
                    "operator": rule.get_operator_display(),
                    "value": rule.value,
                    "actual": actual,
                    "passed": passed,
                })
            if any(s is False for s in rule_states):
                group_states.append(False)
            elif any(s is None for s in rule_states):
                group_states.append(None)
            else:
                group_states.append(True)

        if campaign.rule_logic == "any":
            if any(s is True for s in group_states):
                verdict = True
            elif any(s is None for s in group_states):
                verdict = None
            else:
                verdict = False
        else:
            if any(s is False for s in group_states):
                verdict = False
            elif any(s is None for s in group_states):
                verdict = None
            else:
                verdict = True

        # Only redemptions of *this* campaign count towards its per-school
        # limit. A school that redeemed a different offer must not be
        # silently marked "already redeemed" here.
        redeemed = school.pk in redeemed_school_ids
        prior = 1 if redeemed else 0
        limit = campaign.per_school_limit or 1

        if redeemed or (campaign.status in ("active", "scheduled", "approved")
                        and prior >= limit):
            status = "already_redeemed"
            reason = "This school has already redeemed the offer."
        elif campaign.is_expired or expires_today:
            status = "offer_expired"
            reason = "The campaign has ended."
        elif verdict is True:
            status = "eligible"
            reason = "All mandatory conditions passed."
        elif verdict is False:
            failed = [d["condition"] for d in detail if d["passed"] is False]
            status = "not_eligible"
            reason = "Failed: " + ", ".join(dict.fromkeys(failed))[:200]
        else:
            missing = [d["condition"] for d in detail if d["passed"] is None]
            status = "review"
            reason = "Missing information: " + ", ".join(dict.fromkeys(missing))[:180]
            if plan is None:
                reason = "No plan could be matched for this school."

        row = {
            "campaign": campaign, "rule_version": version, "school": school,
            "status": status, "reason": reason, "detail": detail,
            "plan_name": plan.name if plan else "—",
            "subscription_status": _status_value(sub, today),
            "subscription_expiry": sub.end_date if sub else school.subscription_expiry,
            "plan_price": original, "promo_price": final,
            "discount_amount": discount,
            "selected": status == "eligible",
        }
        rows.append(row)

    # Replace the snapshot atomically: a failure between the delete and the
    # insert must never leave the Control Tower and the schools looking at an
    # empty audience for a campaign that plainly has matching schools.
    with transaction.atomic():
        OfferEvaluation.objects.filter(
            campaign=campaign, rule_version=version).delete()
        OfferEvaluation.objects.bulk_create(
            [OfferEvaluation(**row) for row in rows], batch_size=500)

    # A live or approved campaign keeps its lifecycle position; only the
    # pre-publication stages move to "evaluated".
    if campaign.status in ("draft", "conditions", "evaluated", "reviewed"):
        campaign.status = "evaluated"
        campaign.save(update_fields=["status", "updated_at"])
    else:
        campaign.save(update_fields=["updated_at"])
    _audit(user, f"Offer eligibility evaluated: {campaign.name}", campaign,
           f"version={version}; evaluated={len(rows)}; "
           f"eligible={sum(1 for r in rows if r['status'] == 'eligible')}")
    return rows


def ensure_evaluations(campaign, user=None):
    """Evaluate a campaign when its current rule version has no snapshot.

    The Control Tower's qualifying-schools list and the school's Subscription
    & Offers Centre both read the same snapshot. A campaign whose conditions
    were saved but never evaluated would otherwise look empty to the Control
    Tower while the rules plainly match schools, so both sides call this
    before reading eligibility. It only writes when a snapshot is missing.
    """
    if campaign is None:
        return False
    if not campaign.rules.exists():
        return False
    if campaign.evaluations.filter(
            rule_version=campaign.rule_version).exists():
        return False
    try:
        evaluate_campaign(campaign, user)
    except ValueError:
        return False
    return True


# ─────────────────────────────────────────────────────────────────────────────
# Notifications
# ─────────────────────────────────────────────────────────────────────────────

def notify_eligible(campaign, user):
    """Create one in-app notification and one email per eligible, selected school."""
    from django.db.models import Q
    evals = campaign.evaluations.filter(
        Q(notified_at__isnull=True) | Q(email_sent_at__isnull=True),
        rule_version=campaign.rule_version, status="eligible", selected=True,
    ).select_related("school")
    in_app = emails = failed = 0
    subject = campaign.notification_subject or f"New offer: {campaign.name}"
    for ev in evals:
        school = ev.school
        body = campaign.notification_message or (
            f"{school.name} is eligible for {campaign.name} "
            f"({campaign.discount_label()}). Offer code: {campaign.code}. "
            f"Valid until {campaign.ends_at:%d %b %Y}." if campaign.ends_at else
            f"{school.name} is eligible for {campaign.name} "
            f"({campaign.discount_label()}). Offer code: {campaign.code}.")
        if ev.notified_at is None:
            Notification.objects.create(actor=user, school=school, message=body[:2000])
            in_app += 1
        admin_emails = list(
            SchoolAdmin.objects.filter(school=school)
            .exclude(user__email="").values_list("user__email", flat=True))
        if school.email and school.email not in admin_emails:
            admin_emails.append(school.email)
        sent_any = False
        for email in dict.fromkeys(admin_emails):
            try:
                send_mail(subject, body, dj_settings.DEFAULT_FROM_EMAIL or None,
                          [email], fail_silently=False)
                sent_any = True
                emails += 1
            except Exception:
                failed += 1
        now = timezone.now()
        ev.notified_at = ev.notified_at or now
        if sent_any:
            ev.email_sent_at = now
        ev.save(update_fields=["notified_at", "email_sent_at"])
    campaign.notifications_sent_at = timezone.now()
    campaign.save(update_fields=["notifications_sent_at", "updated_at"])
    _audit(user, f"Offer notifications sent: {campaign.name}", campaign,
           f"in_app={in_app}; emails={emails}; failed={failed}")
    return in_app, emails, failed


# ─────────────────────────────────────────────────────────────────────────────
# POST handling
# ─────────────────────────────────────────────────────────────────────────────

ALLOWED_ACTIONS = {
    "offer_save", "offer_delete", "offer_evaluate", "offer_select",
    "offer_exception", "offer_transition", "offer_notify", "offer_redeem",
}


def handle_offers(request):
    """Handle every offer action and export. Returns a response or None."""
    from . import offer_claims as _claims

    user = request.user
    if request.GET.get("offers_export") == "claims":
        return _claims.export_claims(request)
    if request.GET.get("offers_export"):
        return _export(request)

    if request.method != "POST":
        return None
    action = request.POST.get("action", "")
    if action.startswith("offer_claim_"):
        return _claims.handle_claim_decision(request)
    if action not in ALLOWED_ACTIONS:
        return None

    # ── Create / update campaign ───────────────────────────────────────────
    if action == "offer_save":
        campaign = None
        if request.POST.get("offer_id"):
            campaign = OfferCampaign.objects.filter(
                pk=request.POST.get("offer_id")).first()
        created = campaign is None
        if created:
            campaign = OfferCampaign()

        name = (request.POST.get("name") or "").strip()
        if not name:
            messages.error(request, "Offer name is required.")
            return redirect(_settings_url())

        campaign.name = name[:160]
        campaign.reference = (request.POST.get("reference") or "").strip()[:60]
        code = (request.POST.get("code") or "").strip().upper()
        if not code:
            code = _slug_code(name) if created else campaign.code
        if OfferCampaign.objects.filter(code=code).exclude(
                pk=campaign.pk).exists():
            messages.error(request, f"Offer code '{code}' is already in use.")
            return redirect(_settings_url(None if created else campaign))
        campaign.code = code[:40]
        campaign.description = request.POST.get("description", "") or ""
        campaign.terms = request.POST.get("terms", "") or ""
        campaign.category = request.POST.get("category", "acquisition")
        campaign.status = campaign.status if not created else "draft"
        campaign.audience_mode = request.POST.get("audience_mode", "automatic")
        campaign.product_scope = request.POST.get("product_scope", "any")
        campaign.discount_type = request.POST.get("discount_type", "percentage")
        campaign.discount_value = _dec(request.POST.get("discount_value"))
        campaign.max_discount_amount = _dec(request.POST.get("max_discount_amount"))
        campaign.min_purchase = _dec(request.POST.get("min_purchase"))
        campaign.max_redemptions = _int(request.POST.get("max_redemptions"))
        campaign.per_school_limit = max(_int(request.POST.get("per_school_limit"), 1), 1)
        campaign.first_period_only = "first_period_only" in request.POST
        campaign.allow_stacking = "allow_stacking" in request.POST
        campaign.billing_cycle = (request.POST.get("billing_cycle") or "").strip()
        campaign.starts_at = _date(request.POST.get("starts_at"))
        campaign.ends_at = _date(request.POST.get("ends_at"))
        campaign.rule_logic = request.POST.get("rule_logic", "all")
        campaign.notification_subject = (
            request.POST.get("notification_subject") or "").strip()[:200]
        campaign.notification_message = request.POST.get("notification_message", "") or ""
        if request.FILES.get("banner"):
            campaign.banner = request.FILES["banner"]
        if created:
            campaign.created_by = user
        campaign.save()

        # Plans
        plan_ids = request.POST.getlist("plans")
        campaign.plans.set(SubscriptionPlan.objects.filter(pk__in=plan_ids))

        # Rules — replace the tree, and bump the version if it was published
        # or evaluated so an approved audience is never silently rewritten.
        new_rules = []
        fields = request.POST.getlist("rule_field")
        ops = request.POST.getlist("rule_operator")
        values = request.POST.getlist("rule_value")
        groups = request.POST.getlist("rule_group")
        for i, field_name in enumerate(fields):
            if not field_name:
                continue
            new_rules.append((
                _int(groups[i] if i < len(groups) else 1, 1) or 1,
                field_name,
                ops[i] if i < len(ops) else "eq",
                (values[i] if i < len(values) else "").strip(),
            ))
        old_signature = list(campaign.rules.values_list(
            "group_no", "field", "operator", "value"))
        had_snapshot = campaign.evaluations.exists()
        if new_rules != old_signature:
            campaign.rules.all().delete()
            OfferRule.objects.bulk_create([
                OfferRule(campaign=campaign, group_no=g, field=f, operator=o,
                          value=v)
                for g, f, o, v in new_rules])
            if had_snapshot:
                campaign.rule_version = (campaign.rule_version or 1) + 1
            if campaign.status in ("evaluated", "reviewed", "submitted", "approved",
                                   "scheduled", "active"):
                campaign.status = "conditions"
        if new_rules and campaign.status == "draft":
            campaign.status = "conditions"
        campaign.save(update_fields=["rule_version", "status", "updated_at"])

        # Conditions are useless until they are applied to the school
        # database: evaluate straight away so the qualifying-schools list and
        # the schools' offers centre both see the same audience.
        ensure_evaluations(campaign, user)
        campaign.refresh_from_db()

        _audit(user, f"Offer campaign {'created' if created else 'updated'}: "
                     f"{campaign.name}", campaign,
               f"code={campaign.code}; discount={campaign.discount_type}"
               f"/{campaign.discount_value}; rules={len(new_rules)}; "
               f"audience={campaign.audience_mode}")
        messages.success(
            request,
            f"Offer '{campaign.name}' {'created' if created else 'saved'} — "
            f"{len(new_rules)} condition{'s' if len(new_rules) != 1 else ''}.")
        return redirect(_settings_url(campaign))

    campaign = OfferCampaign.objects.filter(
        pk=request.POST.get("offer_id")).first()
    if campaign is None:
        messages.error(request, "That offer could not be found.")
        return redirect(_settings_url())

    # ── Evaluate ───────────────────────────────────────────────────────────
    if action == "offer_evaluate":
        try:
            rows = evaluate_campaign(campaign, user)
        except ValueError as exc:
            messages.error(request, str(exc))
            return redirect(_settings_url(campaign))
        eligible = sum(1 for r in rows if r["status"] == "eligible")
        review = sum(1 for r in rows if r["status"] == "review")
        messages.success(
            request,
            f"Evaluated {len(rows)} schools: {eligible} eligible, "
            f"{review} need review, {sum(1 for r in rows if r['status'] == 'not_eligible')} excluded.")
        return redirect(_settings_url(campaign))

    # ── Save audience selection ────────────────────────────────────────────
    if action == "offer_select":
        ids = [_int(x) for x in request.POST.getlist("selected")]
        qs = campaign.evaluations.filter(rule_version=campaign.rule_version)
        # Only genuinely eligible schools can be selected.
        qs.filter(pk__in=ids, status="eligible").update(selected=True)
        qs.filter(status="eligible").exclude(pk__in=ids).update(selected=False)
        if campaign.status == "evaluated":
            campaign.status = "reviewed"
            campaign.save(update_fields=["status", "updated_at"])
        selected = qs.filter(selected=True).count()
        _audit(user, f"Offer audience saved: {campaign.name}", campaign,
               f"selected={selected}")
        messages.success(request, f"Audience saved — {selected} school(s) selected.")
        return redirect(_settings_url(campaign, "#eligibility"))

    # ── Authorised exception for REVIEW rows only ──────────────────────────
    if action == "offer_exception":
        ev = campaign.evaluations.filter(
            pk=request.POST.get("evaluation_id"),
            rule_version=campaign.rule_version).first()
        reason = (request.POST.get("exception_reason") or "").strip()
        if ev is None:
            messages.error(request, "Evaluation row not found.")
        elif ev.status != "review":
            messages.error(
                request,
                "Only rows marked Review required can receive an exception — a "
                "school that failed a mandatory condition cannot be forced in.")
        elif not reason:
            messages.error(request, "An exception reason is required.")
        else:
            ev.status = "eligible"
            ev.selected = True
            ev.reason = "Approved exception: " + reason[:200]
            ev.exception_reason = reason
            ev.exception_by = user
            ev.save(update_fields=["status", "selected", "reason",
                                   "exception_reason", "exception_by"])
            _audit(user, f"Offer exception approved: {ev.school.name}", campaign,
                   reason, school=ev.school)
            messages.success(request, f"Exception approved for {ev.school.name}.")
        return redirect(_settings_url(campaign, "#eligibility"))

    # ── Lifecycle transitions ──────────────────────────────────────────────
    if action == "offer_transition":
        target = request.POST.get("to", "")
        transitions = {
            "submitted": ("evaluated", "reviewed"),
            "approved": ("submitted",),
            "active": ("approved", "scheduled"),
            "scheduled": ("approved",),
            "archived": ("draft", "conditions", "evaluated", "reviewed",
                         "submitted", "approved", "scheduled", "active", "expired"),
        }
        if target not in transitions:
            messages.error(request, "Unknown campaign transition.")
            return redirect(_settings_url(campaign))
        if campaign.status not in transitions[target]:
            if not (target == "active" and campaign.status == "active"):
                messages.error(
                    request,
                    f"Cannot move this campaign from '{campaign.get_status_display()}' "
                    f"to '{dict(LIFECYCLE).get(target, target)}'.")
                return redirect(_settings_url(campaign))
        if target in ("active", "scheduled"):
            if not campaign.evaluations.filter(
                    rule_version=campaign.rule_version,
                    status="eligible", selected=True).exists():
                messages.error(
                    request,
                    "Select at least one eligible school before publishing.")
                return redirect(_settings_url(campaign, "#eligibility"))
            today = timezone.localdate()
            target = "scheduled" if (campaign.starts_at and campaign.starts_at > today) else "active"
            campaign.published_at = campaign.published_at or timezone.now()
        campaign.status = "expired" if (target == "active" and campaign.is_expired) else target
        campaign.save(update_fields=["status", "published_at", "updated_at"])
        _audit(user, f"Offer status → {campaign.get_status_display()}: {campaign.name}",
               campaign, f"from={request.POST.get('from', '')}; to={campaign.status}")
        messages.success(request, f"Campaign moved to {campaign.get_status_display()}.")
        return redirect(_settings_url(campaign))

    # ── Notify ─────────────────────────────────────────────────────────────
    if action == "offer_notify":
        if campaign.status not in ("active", "scheduled"):
            messages.error(request, "Launch the campaign before notifying schools.")
            return redirect(_settings_url(campaign))
        in_app, emails, failed = notify_eligible(campaign, user)
        if in_app == 0:
            messages.warning(request, "No un-notified eligible schools remain.")
        else:
            messages.success(
                request,
                f"Notified {in_app} school(s) in-app and delivered {emails} email(s)."
                + (f" {failed} email(s) failed and will retry on the next run."
                   if failed else ""))
        return redirect(_settings_url(campaign))

    # ── Record a redemption (once per school) ──────────────────────────────
    if action == "offer_redeem":
        ev = campaign.evaluations.filter(
            pk=request.POST.get("evaluation_id"),
            rule_version=campaign.rule_version).first()
        if ev is None:
            messages.error(request, "Evaluation row not found.")
            return redirect(_settings_url(campaign))
        if campaign.status not in ("active", "scheduled"):
            messages.error(request, "Only an active campaign can be redeemed.")
            return redirect(_settings_url(campaign))
        if campaign.ends_at and campaign.ends_at < timezone.localdate():
            messages.error(request, "This campaign has expired.")
            return redirect(_settings_url(campaign))
        if OfferRedemption.objects.filter(campaign=campaign, school=ev.school).exists():
            messages.error(request, f"{ev.school.name} already redeemed this offer.")
            return redirect(_settings_url(campaign, "#eligibility"))
        if not ev.selected or ev.status != "eligible":
            messages.error(request, "Only a selected eligible school can redeem.")
            return redirect(_settings_url(campaign, "#eligibility"))
        limit = campaign.per_school_limit or 1
        if OfferRedemption.objects.filter(campaign=campaign,
                                          school=ev.school).count() >= limit:
            messages.error(request, "Per-school redemption limit reached.")
            return redirect(_settings_url(campaign, "#eligibility"))
        if campaign.max_redemptions:
            with transaction.atomic():
                campaign_locked = OfferCampaign.objects.select_for_update().get(
                    pk=campaign.pk)
                used = OfferRedemption.objects.filter(
                    campaign=campaign_locked).count()
                if used >= campaign.max_redemptions:
                    messages.error(
                        request,
                        f"Redemption limit reached ({campaign.max_redemptions}).")
                    return redirect(_settings_url(campaign, "#eligibility"))
        plan = (SchoolSubscription.objects.filter(school=ev.school)
                .select_related("plan").first())
        plan = plan.plan if plan else campaign.plans.first()
        try:
            with transaction.atomic():
                OfferRedemption.objects.create(
                    campaign=campaign, school=ev.school, evaluation=ev,
                    plan=plan, original_amount=ev.plan_price,
                    discount_amount=ev.discount_amount,
                    final_amount=ev.promo_price,
                    reference=f"{campaign.code}-{ev.school_id}",
                    recorded_by=user)
                ev.status = "already_redeemed"
                ev.save(update_fields=["status"])
        except Exception as exc:  # pragma: no cover - guarded by tests
            import logging
            logging.getLogger(__name__).exception("Offer redemption failed")
            messages.error(request, f"Redemption could not be recorded: {exc}")
            return redirect(_settings_url(campaign, "#eligibility"))
        _audit(user, f"Offer redeemed: {ev.school.name}", campaign,
               f"original={ev.plan_price}; discount={ev.discount_amount}; "
               f"final={ev.promo_price}", school=ev.school)
        messages.success(request, f"Redemption recorded for {ev.school.name}.")
        return redirect(_settings_url(campaign, "#eligibility"))

    # ── Delete (drafts only) ───────────────────────────────────────────────
    if action == "offer_delete":
        if campaign.status == "draft" and not campaign.redemptions.exists():
            name = campaign.name
            campaign.delete()
            _audit(user, f"Offer campaign deleted: {name}", campaign,
                   "draft deleted")
            messages.success(request, f"Offer '{name}' deleted.")
        else:
            messages.error(request, "Only a draft campaign can be deleted.")
        return redirect(_settings_url())


# ─────────────────────────────────────────────────────────────────────────────
# Excel export
# ─────────────────────────────────────────────────────────────────────────────

def _export(request):
    from openpyxl import Workbook
    campaign = OfferCampaign.objects.filter(
        pk=request.GET.get("offer")).first()
    which = request.GET.get("offers_export")
    wb = Workbook()
    ws = wb.active
    ws.title = "Eligibility"
    headers = ["School", "Code", "Plan", "Status", "Reason",
               "Original price", "Discount", "Promotional price",
               "Selected", "Notified"]
    ws.append(headers)
    evals = OfferEvaluation.objects.select_related("school")
    if campaign:
        evals = evals.filter(campaign=campaign,
                             rule_version=campaign.rule_version)
    if which == "eligible":
        evals = evals.filter(status="eligible")
    for ev in evals.order_by("school__name"):
        ws.append([
            ev.school.name, ev.school.code or "", ev.plan_name,
            ev.get_status_display(), ev.reason,
            float(ev.plan_price), float(ev.discount_amount),
            float(ev.promo_price), "Yes" if ev.selected else "No",
            ev.notified_at.strftime("%Y-%m-%d %H:%M") if ev.notified_at else "",
        ])
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = (
        f'attachment; filename="offer-eligibility-{campaign.code if campaign else "all"}.xlsx"')
    wb.save(response)
    return response


# ─────────────────────────────────────────────────────────────────────────────
# Context for the settings template
# ─────────────────────────────────────────────────────────────────────────────

def _lifecycle_state(campaign):
    if campaign is None:
        return [{"key": k, "label": label, "state": ""} for k, label in LIFECYCLE]
    keys = [k for k, _ in LIFECYCLE]
    current = campaign.effective_status()
    idx = keys.index(current) if current in keys else 0
    out = []
    for i, (key, label) in enumerate(LIFECYCLE):
        out.append({"key": key, "label": label,
                    "state": "now" if i == idx else "done" if i < idx else ""})
    return out


def build_context(request):
    from .offer_claims import claims_context as _claims_context

    campaigns = list(OfferCampaign.objects.all())
    # Self-heal campaigns whose conditions were saved before evaluation ran,
    # so the Control Tower never shows an empty audience for a live rule tree.
    for _campaign in campaigns:
        ensure_evaluations(_campaign)
    campaign_rows = []
    for c in campaigns:
        latest = c.evaluations.filter(rule_version=c.rule_version)
        counts = {row["status"]: row["n"] for row in
                  latest.values("status").annotate(n=Count("id"))}
        campaign_rows.append({
            "campaign": c,
            "eligible": counts.get("eligible", 0),
            "review": counts.get("review", 0),
            "excluded": counts.get("not_eligible", 0),
            "notified": latest.filter(notified_at__isnull=False).count(),
            "redemptions": c.redemptions.count(),
            "selected": latest.filter(selected=True).count(),
            "plans": ", ".join(p.name for p in c.plans.all()) or "—",
            "discount": c.discount_label(),
        })

    selected_campaign = None
    if request.GET.get("offer"):
        selected_campaign = OfferCampaign.objects.filter(
            pk=request.GET.get("offer")).first()
    if selected_campaign is None and request.GET.get("tab") == "offers" \
            and not request.GET.get("new"):
        selected_campaign = campaigns[0] if campaigns else None

    evaluations = OfferEvaluation.objects.none()
    eval_page = None
    eval_counts = {}
    eval_qs = OfferEvaluation.objects.none()
    if selected_campaign:
        eval_qs = OfferEvaluation.objects.select_related("school").filter(
            campaign=selected_campaign,
            rule_version=selected_campaign.rule_version)
        for row in eval_qs.values("status").annotate(n=Count("id")):
            eval_counts[row["status"]] = row["n"]
        f_status = request.GET.get("e_status", "")
        f_plan = request.GET.get("e_plan", "")
        f_q = (request.GET.get("e_q") or "").strip()
        f_sort = request.GET.get("e_sort", "name")
        evaluations = eval_qs
        if f_status:
            evaluations = evaluations.filter(status=f_status)
        if f_plan:
            evaluations = evaluations.filter(plan_name=f_plan)
        if f_q:
            from django.db.models import Q
            evaluations = evaluations.filter(
                Q(school__name__icontains=f_q) | Q(school__code__icontains=f_q))
        if f_sort == "expiry":
            evaluations = evaluations.order_by("school__subscription_expiry")
        elif f_sort == "price":
            evaluations = evaluations.order_by("-plan_price")
        else:
            evaluations = evaluations.order_by("school__name")

        from django.core.paginator import Paginator
        eval_page = Paginator(evaluations, 25).get_page(request.GET.get("page"))

    plans = list(SubscriptionPlan.objects.filter(is_active=True).order_by(
        "audience", "price"))
    plan_names = sorted(set(
        eval_qs.values_list("plan_name", flat=True).distinct()))

    redemptions = OfferRedemption.objects.select_related(
        "campaign", "school").order_by("-redeemed_at")[:25]
    if selected_campaign:
        redemptions = OfferRedemption.objects.select_related(
            "campaign", "school").filter(
            campaign=selected_campaign).order_by("-redeemed_at")[:25]

    totals = {
        "campaigns": len(campaigns),
        "active": sum(1 for c in campaigns if c.status == "active"),
        "drafts": sum(1 for c in campaigns if c.status == "draft"),
        "scheduled": sum(1 for c in campaigns if c.status == "scheduled"),
        "expired": sum(1 for c in campaigns if c.effective_status() == "expired"),
        "eligible": OfferEvaluation.objects.filter(
            status="eligible").values("school_id").distinct().count(),
        "notified": OfferEvaluation.objects.filter(
            notified_at__isnull=False).values("school_id").distinct().count(),
        "views": OfferEvaluation.objects.filter(viewed_at__isnull=False).count(),
        "redemptions": OfferRedemption.objects.count(),
        "discount": OfferRedemption.objects.aggregate(
            s=Sum("discount_amount"))["s"] or 0,
        "revenue": OfferRedemption.objects.aggregate(
            s=Sum("final_amount"))["s"] or 0,
    }

    analytics = {}
    if selected_campaign:
        latest = eval_qs
        analytics = {
            "evaluated": latest.count(),
            "eligible": latest.filter(status="eligible").count(),
            "notified": latest.filter(notified_at__isnull=False).count(),
            "views": latest.filter(viewed_at__isnull=False).count(),
            "checkouts": latest.filter(checkout_at__isnull=False).count(),
            "redemptions": selected_campaign.redemptions.count(),
            "discount": selected_campaign.redemptions.aggregate(
                s=Sum("discount_amount"))["s"] or 0,
            "revenue": selected_campaign.redemptions.aggregate(
                s=Sum("final_amount"))["s"] or 0,
        }
        analytics["conversion"] = (
            round(analytics["redemptions"] * 100 / analytics["eligible"], 1)
            if analytics["eligible"] else 0)

    estimates = {}
    if selected_campaign:
        eligible_qs = eval_qs.filter(status="eligible")
        base = eligible_qs.aggregate(total=Sum("plan_price"))["total"] or 0
        disc = eligible_qs.aggregate(total=Sum("discount_amount"))["total"] or 0
        n = eligible_qs.count()
        estimates = {
            "schools": n,
            "original_value": base,
            "discount": disc,
            "final_value": base - disc,
            "scenarios": [
                {"rate": rate, "revenue": float(base - disc) * rate / 100,
                 "schools": round(n * rate / 100)}
                for rate in (10, 25, 50)
            ],
        }

    status_cards = [
        {"key": key, **meta, "count": eval_counts.get(key, 0)}
        for key, meta in STATUS_META.items()
    ]

    return {
        "offers": campaign_rows,
        "offer_selected": selected_campaign,
        "offer_plans": plans,
        "offer_evaluations": eval_page,
        "offer_eval_counts": eval_counts,
        "offer_status_cards": status_cards,
        "offer_plan_names": plan_names,
        "offer_totals": totals,
        "offer_redemptions": redemptions,
        "offer_analytics": analytics,
        "offer_estimates": estimates,
        "offer_selected_count": (eval_qs.filter(selected=True).count()
                                  if selected_campaign else 0),
        "offer_selected_plan_ids": (
            list(selected_campaign.plans.values_list("id", flat=True))
            if selected_campaign else []),
        "offer_fields": [
            {"key": k, **v} for k, v in FIELD_META.items()
        ],
        "offer_operators": [
            {"key": key, "label": label} for key, label in OfferRule.OPERATORS
        ],
        "offer_field_groups": sorted({v["group"] for v in FIELD_META.values()}),
        "offer_unsupported": UNSUPPORTED_CONDITIONS,
        "offer_status_meta": STATUS_META,
        "offer_lifecycle": _lifecycle_state(selected_campaign),
        "offer_discount_types": OfferCampaign.DISCOUNT_TYPES,
        "offer_categories": OfferCampaign.CATEGORIES,
        "offer_audience_modes": OfferCampaign.AUDIENCE_MODES,
        "offer_product_scopes": OfferCampaign.PRODUCT_SCOPES,
        "offer_logic_choices": OfferCampaign.LOGIC_CHOICES,
        "offer_status_choices": OfferCampaign.STATUS_CHOICES,
        "offer_billing_cycles": SubscriptionPlan.BILLING_CYCLES,
        "offer_rules": list(selected_campaign.rules.all()) if selected_campaign else [],
        "offer_explanation": _explain(selected_campaign) if selected_campaign else "",
        "offer_audit": AuditLog.objects.filter(
            action_type__in=("offer_campaign", "offer_claim")
        ).order_by("-timestamp")[:20],
        **_claims_context(request),
        "offer_new": request.GET.get("new") == "1",
        "offer_nav": "offers",
    }
