"""School-side offer claims, approvals and benefit activation.

This is the bridge between a Control Tower campaign (with its stored
eligibility snapshots) and a school administrator: the school can only see
campaigns whose latest evaluation says it is eligible, claims never change a
subscription, and only an authorised approval creates a benefit.

Everything is scoped by the signed-in tenant server-side — school IDs posted
by the browser are never trusted.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal

from django.conf import settings as dj_settings
from django.contrib import messages
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from .offers import ensure_evaluations
from .models import (
    AuditLog,
    Notification,
    OfferBenefit,
    OfferCampaign,
    OfferClaim,
    OfferEvaluation,
    OfferRedemption,
    School,
    SchoolAdmin,
    SchoolSubscription,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────

def _today():
    return timezone.localdate()


def _money(value):
    return Decimal(value or 0)


def _reference():
    year = _today().year
    prefix = f"CLM-{year}-"
    last = (OfferClaim.objects.filter(reference__startswith=prefix)
            .order_by("-reference").values_list("reference", flat=True).first())
    seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{seq:04d}"


def _notify_school(school, message, subject=None):
    """In-app notification + best-effort email to every school admin."""
    Notification.objects.create(actor=None, school=school, message=message[:2000])
    emails = list(
        SchoolAdmin.objects.filter(school=school)
        .exclude(user__email="").values_list("user__email", flat=True))
    if school.email and school.email not in emails:
        emails.append(school.email)
    sent = 0
    for email in dict.fromkeys(emails):
        try:
            send_mail(subject or "Your EduData Hub offer update", message,
                      dj_settings.DEFAULT_FROM_EMAIL or None, [email],
                      fail_silently=False)
            sent += 1
        except Exception:
            logger.warning("Offer email to %s failed", email, exc_info=True)
    return sent


def _audit(user, action, details="", school=None, model="OfferClaim", object_id=""):
    AuditLog.objects.create(
        user=user, school=school, action=action, action_type="offer_claim",
        module="billing", model_name=model, object_id=str(object_id or ""),
        action_details=(details or "")[:255],
    )


def _evaluation_for(school, campaign):
    return (OfferEvaluation.objects.filter(
        school=school, campaign=campaign,
        rule_version=campaign.rule_version).first())


def _has_redemption(school, campaign):
    return OfferRedemption.objects.filter(
        campaign=campaign, school=school).exists()


def _open_claim(school, campaign):
    return (OfferClaim.objects.filter(school=school, campaign=campaign)
            .filter(status__in=OfferClaim.OPEN_STATUSES).first())


# ─────────────────────────────────────────────────────────────────────────────
# School dashboard data
# ─────────────────────────────────────────────────────────────────────────────

def claimable_offers(school):
    """Live campaigns this school's stored evaluation marks as eligible."""
    today = _today()
    campaigns = list(OfferCampaign.objects
                     .filter(status__in=("active", "scheduled"))
                     .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=today))
                     .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=today))
                     .prefetch_related("plans"))
    for campaign in campaigns:
        ensure_evaluations(campaign)
    campaign_ids = [c.pk for c in campaigns]
    evals = {
        e.campaign_id: e for e in OfferEvaluation.objects.filter(
            school=school, campaign_id__in=campaign_ids)
        .order_by("campaign_id", "-rule_version")
    }
    claimed = {
        c.campaign_id: c for c in OfferClaim.objects.filter(
            school=school, campaign_id__in=campaign_ids)
        .filter(status__in=OfferClaim.OPEN_STATUSES)
    }
    redeemed = set(OfferRedemption.objects.filter(
        school=school, campaign_id__in=campaign_ids)
        .values_list("campaign_id", flat=True))

    out = []
    for campaign in campaigns:
        evaluation = evals.get(campaign.pk)
        if evaluation is None or evaluation.rule_version != campaign.rule_version:
            continue
        if evaluation.status != "eligible":
            continue
        # A hand-picked audience only includes the schools the Control Tower
        # selected, even if another school happens to pass the rules.
        if campaign.audience_mode == "selected" and not evaluation.selected:
            continue
        if campaign.pk in redeemed:
            continue
        existing = claimed.get(campaign.pk)
        if existing is not None:
            continue
        original, discount, final = campaign.price_quote(
            evaluation.plan_price or campaign.plan_price())
        plan = (campaign.plans.all().filter(
            name=evaluation.plan_name).first() or campaign.plans.first())
        out.append({
            "campaign": campaign,
            "evaluation": evaluation,
            "plan": plan,
            "plan_name": evaluation.plan_name,
            "original": original,
            "discount": discount,
            "final": final,
            "savings": discount,
            "days_left": ((campaign.ends_at - today).days
                          if campaign.ends_at else None),
        })
    out.sort(key=lambda row: (
        0 if row["days_left"] is not None else 1, row["days_left"] or 0))
    return out


def school_benefits(school):
    return list(
        OfferBenefit.objects.filter(school=school)
        .exclude(state="cancelled")
        .select_related("campaign", "plan", "claim")
        .order_by("-starts_on"))


def unlock_opportunities(school):
    """Campaigns the school is close to qualifying for, with honest evidence."""
    today = _today()
    campaigns = list(OfferCampaign.objects
                     .filter(status__in=("active", "scheduled"))
                     .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=today))
                     .prefetch_related("plans"))
    for campaign in campaigns:
        ensure_evaluations(campaign)
    out = []
    for campaign in campaigns:
        evaluation = _evaluation_for(school, campaign)
        if evaluation is None or evaluation.status == "eligible":
            continue
        if _has_redemption(school, campaign) or _open_claim(school, campaign):
            continue
        rules = []
        blocked = []
        unknown = []
        for row in evaluation.detail_rows():
            state = row.get("state")
            entry = {
                "condition": row.get("condition"),
                "operator": row.get("operator"),
                "value": row.get("value"),
                "actual": row.get("actual"),
                "state": state,
            }
            rules.append(entry)
            if state == "fail":
                blocked.append(entry)
            elif state == "unknown":
                unknown.append(entry)

        progress = None
        days = _numeric_actual(blocked[0]["actual"]) if blocked else None
        if days is not None and _numeric_target(blocked[0]["value"]) is not None:
            target = _numeric_target(blocked[0]["value"])
            if target:
                done = max(0, min(100, round((1 - (target - days) / target) * 100)))
                progress = {"current": days, "target": target, "percent": done}

        if blocked:
            status = "almost" if len(blocked) == 1 else "not_eligible"
        elif unknown:
            status = "verification"
        else:
            status = "not_eligible"

        original, discount, final = campaign.price_quote(
            evaluation.plan_price or campaign.plan_price())
        out.append({
            "campaign": campaign,
            "evaluation": evaluation,
            "status": status,
            "status_label": {
                "almost": "Almost eligible", "not_eligible": "Not eligible",
                "verification": "Awaiting verification",
                "in_progress": "In progress",
            }.get(status, status.title()),
            "rules": rules,
            "blocked": blocked,
            "unknown": unknown,
            "progress": progress,
            "discount": discount,
            "next_step": _next_step(blocked, unknown),
        })
    out.sort(key=lambda r: ({"almost": 0, "verification": 1}.get(r["status"], 2),
                            r["campaign"].name))
    return out


def _numeric_actual(text):
    try:
        digits = "".join(ch for ch in str(text).split(" ")[0] if ch.isdigit())
        return int(digits) if digits else None
    except Exception:
        return None


def _numeric_target(text):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def _next_step(blocked, unknown):
    if blocked:
        first = blocked[0]
        return (f"Satisfy: {first['condition']} {first['operator']} "
                f"{first['value']} (currently {first['actual']}).")
    if unknown:
        return (f"{unknown[0]['condition']} cannot be verified automatically "
                "yet — contact the Control Tower to confirm it manually.")
    return "Contact the Control Tower to confirm your eligibility."


def offer_wallet(school):
    benefits = school_benefits(school)
    claims = list(OfferClaim.objects.filter(school=school)
                  .select_related("campaign", "plan"))
    redemptions = list(OfferRedemption.objects.filter(school=school)
                       .select_related("campaign"))
    today = _today()
    wallet = {
        "available": len(claimable_offers(school)),
        "pending": sum(1 for c in claims if c.is_pending),
        "approved": sum(1 for c in claims if c.status == "approved"),
        "scheduled": sum(1 for b in benefits if b.state == "scheduled"),
        "active": sum(1 for b in benefits if b.is_current),
        "redeemed": len(redemptions),
        "expired": sum(1 for c in claims if c.status in ("expired", "cancelled")),
        "rejected": sum(1 for c in claims if c.status == "rejected"),
        "savings": sum((d.discount_amount for d in redemptions), Decimal("0")),
        "active_value": sum((b.discount_amount for b in benefits
                             if b.is_current), Decimal("0")),
        "scheduled_value": sum((b.discount_amount for b in benefits
                                if b.state == "scheduled"), Decimal("0")),
        "pending_value": sum((c.discount_amount for c in claims
                              if c.is_pending), Decimal("0")),
    }
    wallet["benefits"] = benefits
    wallet["claims"] = claims
    wallet["redemptions"] = redemptions
    return wallet


def subscription_overview(school):
    sub = (SchoolSubscription.objects.filter(school=school)
           .select_related("plan").first())
    plan = sub.plan if sub else None
    today = _today()
    active_benefit = (OfferBenefit.objects.filter(
        school=school, state="active")
        .filter(starts_on__lte=today)
        .filter(Q(ends_on__isnull=True) | Q(ends_on__gte=today))
        .select_related("campaign")
        .order_by("-starts_on").first())
    price = plan.price if plan else Decimal("0")
    discount = active_benefit.discount_amount if active_benefit else Decimal("0")
    status = "No subscription"
    if sub is not None:
        if not sub.is_active:
            status = "Suspended"
        elif sub.end_date and sub.end_date < today:
            status = "Expired"
        elif sub.plan_type == "trial":
            status = "Trial"
        elif sub.end_date and (sub.end_date - today).days <= 14:
            status = "Expiring soon"
        else:
            status = "Active"
    status_class = {"Active": "ok", "Trial": "warn", "Expiring soon": "warn",
                    "Expired": "bad", "Suspended": "bad"}.get(status, "neutral")
    return {
        "subscription": sub,
        "plan": plan,
        "plan_name": (plan.name if plan else
                      (sub.get_plan_type_display() if sub else "No plan")),
        "status": status,
        "status_class": status_class,
        "billing_cycle": (plan.get_billing_cycle_display() if plan else "—"),
        "start_date": sub.start_date if sub else None,
        "end_date": sub.end_date if sub else None,
        "days_left": sub.days_left() if sub else 0,
        "price": price,
        "discount": discount,
        "payable": max(price - discount, Decimal("0")),
        "active_benefit": active_benefit,
    }


def school_offer_context(school):
    """Everything the school Subscription & Offers Centre needs, in ~8 queries."""
    activate_due_benefits()
    return {
        "offer_overview": subscription_overview(school),
        "offer_available": claimable_offers(school),
        "offer_unlock": unlock_opportunities(school),
        "offer_wallet": offer_wallet(school),
        "offer_claim_methods": OfferClaim.ACTIVATION_CHOICES,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Claim submission (school side)
# ─────────────────────────────────────────────────────────────────────────────

def handle_school_claim_post(request):
    """Handle school-side claim actions. Returns a response or None."""
    action = request.POST.get("action", "")
    if not action.startswith("offer_claim"):
        return None
    school = getattr(request.user, "school", None)
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("dashboard")
    back = reverse("module_documentation:payment_settings") + "#claims"

    if action == "offer_claim_submit":
        campaign = OfferCampaign.objects.filter(
            pk=request.POST.get("campaign_id")).first()
        if campaign is None:
            messages.error(request, "That offer could not be found.")
            return redirect(back)
        method = request.POST.get("activation_method", "immediate")
        if method not in dict(OfferClaim.ACTIVATION_CHOICES):
            messages.error(request, "Choose a valid activation option.")
            return redirect(back)

        evaluation = _evaluation_for(school, campaign)
        if not campaign.is_live:
            messages.error(request, "This offer is not open for claims right now.")
            return redirect(back)
        if evaluation is None or evaluation.status != "eligible":
            messages.error(
                request,
                "Your school is not currently eligible for this offer. The "
                "Control Tower re-checks eligibility on every claim.")
            return redirect(back)
        if _has_redemption(school, campaign) or _open_claim(school, campaign):
            messages.error(request, "You already have a claim or redemption for this offer.")
            return redirect(back)

        requested = None
        if method == "scheduled":
            raw = (request.POST.get("requested_date") or "").strip()
            try:
                requested = timezone.datetime.strptime(raw, "%Y-%m-%d").date()
            except ValueError:
                messages.error(request, "Choose a valid activation date.")
                return redirect(back)
            today = _today()
            if requested < today:
                messages.error(request, "The activation date cannot be in the past.")
                return redirect(back)
            if campaign.starts_at and requested < campaign.starts_at:
                messages.error(request, "Choose a date inside the campaign window.")
                return redirect(back)
            if campaign.ends_at and requested > campaign.ends_at:
                messages.error(
                    request,
                    f"This offer cannot start after {campaign.ends_at:%d %b %Y}.")
                return redirect(back)
        elif method == "next_renewal":
            sub = SchoolSubscription.objects.filter(school=school).first()
            if sub is None or not sub.end_date:
                messages.error(
                    request, "There is no subscription period to renew yet.")
                return redirect(back)

        original, discount, final = campaign.price_quote(
            evaluation.plan_price or campaign.plan_price())
        plan = (campaign.plans.all().filter(name=evaluation.plan_name).first()
                or campaign.plans.first())
        try:
            claim = OfferClaim.objects.create(
                reference=_reference(),
                campaign=campaign, school=school, evaluation=evaluation,
                rule_version=campaign.rule_version, status="submitted",
                activation_method=method, requested_date=requested,
                plan=plan, plan_name=evaluation.plan_name,
                original_amount=original, discount_amount=discount,
                final_amount=final,
                school_note=(request.POST.get("note") or "").strip()[:2000],
                created_by=request.user,
            )
        except IntegrityError:
            messages.error(
                request,
                "You already have an open claim for this offer.")
            return redirect(back)
        _audit(request.user, f"Offer claim submitted: {claim.reference}", 
               f"campaign={campaign.code}; method={method}; "
               f"date={requested or '-'}", school=school,
               object_id=claim.pk)
        _notify_school(
            school,
            f"Your claim {claim.reference} for {campaign.name} has been "
            "submitted successfully and is awaiting Control Tower approval.",
            subject=f"Claim received — {campaign.name}")
        messages.success(
            request,
            f"Your offer claim has been submitted successfully and is awaiting "
            f"Control Tower approval. Reference: {claim.reference}")
        return redirect(back)

    if action == "offer_claim_withdraw":
        claim = OfferClaim.objects.filter(
            pk=request.POST.get("claim_id"), school=school).first()
        if claim is None:
            messages.error(request, "That claim could not be found.")
        elif not claim.can_withdraw:
            messages.error(request, "This claim can no longer be withdrawn.")
        else:
            claim.status = "withdrawn"
            claim.save(update_fields=["status", "updated_at"])
            _audit(request.user, f"Offer claim withdrawn: {claim.reference}",
                   school=school, object_id=claim.pk)
            messages.success(request, f"Claim {claim.reference} withdrawn.")
        return redirect(back)

    if action == "offer_claim_reply":
        claim = OfferClaim.objects.filter(
            pk=request.POST.get("claim_id"), school=school).first()
        note = (request.POST.get("note") or "").strip()
        if claim is None:
            messages.error(request, "That claim could not be found.")
        elif claim.status != "info_required":
            messages.error(request, "This claim is not waiting for information.")
        elif not note:
            messages.error(request, "Add the requested information first.")
        else:
            claim.school_note = (claim.school_note + "\n\n" + note).strip()[:4000]
            claim.status = "submitted"
            claim.save(update_fields=["school_note", "status", "updated_at"])
            _audit(request.user, f"Offer claim information supplied: {claim.reference}",
                   note[:200], school=school, object_id=claim.pk)
            messages.success(request, "Information sent to the Control Tower.")
        return redirect(back)

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Approval + activation (Control Tower)
# ─────────────────────────────────────────────────────────────────────────────

def _reserve_capacity(campaign):
    """Lock the campaign row and confirm a redemption slot is still free."""
    locked = OfferCampaign.objects.select_for_update().get(pk=campaign.pk)
    if not locked.max_redemptions:
        return locked
    used = OfferRedemption.objects.filter(campaign=locked).count()
    committed = OfferBenefit.objects.filter(
        campaign=locked, state__in=("scheduled", "active")).count()
    if max(used, committed) >= locked.max_redemptions:
        raise ValueError("This campaign has reached its redemption limit.")
    return locked


def _start_date_for(claim):
    today = _today()
    if claim.activation_method == "immediate":
        return today
    if claim.activation_method == "scheduled":
        return claim.requested_date or today
    sub = SchoolSubscription.objects.filter(school=claim.school).first()
    if sub and sub.end_date:
        return max(sub.end_date, today)
    return today


def _activate_benefit(benefit, actor=None):
    """Turn a scheduled benefit into an active one, exactly once."""
    with transaction.atomic():
        locked = OfferBenefit.objects.select_for_update().get(pk=benefit.pk)
        if locked.state == "active":
            return locked
        if locked.campaign.ends_at and locked.campaign.ends_at < _today():
            locked.state = "failed"
            locked.note = "Campaign expired before the activation date."
            locked.save(update_fields=["state", "note"])
            OfferClaim.objects.filter(pk=locked.claim_id).update(status="expired")
            _audit(actor, f"Offer activation failed: {locked.campaign.code}",
                   "campaign expired", school=locked.school,
                   model="OfferBenefit", object_id=locked.pk)
            return locked
        locked.state = "active"
        locked.activated_at = timezone.now()
        locked.save(update_fields=["state", "activated_at"])
        OfferRedemption.objects.get_or_create(
            campaign=locked.campaign, school=locked.school,
            defaults={
                "evaluation": locked.claim.evaluation,
                "plan": locked.plan,
                "original_amount": locked.original_amount,
                "discount_amount": locked.discount_amount,
                "final_amount": locked.promo_amount,
                "reference": f"{locked.campaign.code}-{locked.school_id}",
                "recorded_by": actor,
            })
        OfferClaim.objects.filter(pk=locked.claim_id).update(
            status="active", activated_at=timezone.now())
        _audit(actor, f"Offer benefit activated: {locked.campaign.name}",
               f"school={locked.school_id}; discount={locked.discount_amount}",
               school=locked.school, model="OfferBenefit", object_id=locked.pk)
        _notify_school(
            locked.school,
            f"Your offer {locked.campaign.name} is now active until "
            f"{locked.ends_on:%d %b %Y}." if locked.ends_on else
            f"Your offer {locked.campaign.name} is now active.",
            subject=f"Offer active — {locked.campaign.name}")
    return locked


def activate_due_benefits():
    """Activate every scheduled benefit whose start date has arrived."""
    today = _today()
    due = list(OfferBenefit.objects.filter(
        state="scheduled", starts_on__lte=today).select_related("campaign"))
    for benefit in due:
        try:
            _activate_benefit(benefit)
        except Exception:
            logger.exception("Scheduled offer activation failed for %s", benefit.pk)
            OfferBenefit.objects.filter(pk=benefit.pk).update(
                state="failed", note="Activation raised an error; see audit log.")
    OfferBenefit.objects.filter(state="active", ends_on__lt=today).update(
        state="completed")
    OfferClaim.objects.filter(status="scheduled", benefit__ends_on__lt=today).update(
        status="expired")
    return len(due)


def approve_claim(claim, user, note=""):
    with transaction.atomic():
        claim = OfferClaim.objects.select_for_update().select_related(
            "campaign", "school").get(pk=claim.pk)
        if claim.status not in ("submitted", "under_review", "info_required"):
            return False, "This claim has already been decided."
        if OfferBenefit.objects.filter(claim=claim).exists():
            return False, "A benefit already exists for this claim."
        evaluation = _evaluation_for(claim.school, claim.campaign)
        if evaluation is None or evaluation.status != "eligible":
            return False, ("Eligibility no longer passes for this school — "
                           "re-evaluate the campaign before approving.")
        try:
            campaign = _reserve_capacity(claim.campaign)
        except ValueError as exc:
            return False, str(exc)
        if claim.campaign.ends_at and claim.campaign.ends_at < _today():
            return False, "This campaign has expired."
        start = _start_date_for(claim)
        if campaign.ends_at and start > campaign.ends_at:
            return False, ("The requested activation date is after the campaign "
                           "expiry.")
        ends = campaign.ends_at
        benefit = OfferBenefit.objects.create(
            claim=claim, campaign=claim.campaign, school=claim.school,
            plan=claim.plan, state="scheduled", starts_on=start, ends_on=ends,
            original_amount=claim.original_amount,
            discount_amount=claim.discount_amount,
            promo_amount=claim.final_amount,
            note=f"Approved from claim {claim.reference}",
        )
        claim.status = "scheduled"
        claim.approved_start_date = start
        claim.control_note = (note or "").strip()[:2000]
        claim.decision_by = user
        claim.decided_at = timezone.now()
        claim.reservation_expires_at = ends
        claim.save(update_fields=[
            "status", "approved_start_date", "control_note", "decision_by",
            "decided_at", "reservation_expires_at", "updated_at"])
        _audit(user, f"Offer claim approved: {claim.reference}",
               f"start={start}; discount={claim.discount_amount}",
               school=claim.school, object_id=claim.pk)
    if start <= _today():
        _activate_benefit(benefit, actor=user)
        claim.refresh_from_db()
    else:
        _notify_school(
            claim.school,
            f"Your claim {claim.reference} was approved and is scheduled to "
            f"start on {start:%d %b %Y}.",
            subject=f"Claim approved — {claim.campaign.name}")
    return True, "Claim approved."


def reject_claim(claim, user, reason):
    claim.status = "rejected"
    claim.control_note = reason[:2000]
    claim.decision_by = user
    claim.decided_at = timezone.now()
    claim.save(update_fields=["status", "control_note", "decision_by",
                              "decided_at", "updated_at"])
    _audit(user, f"Offer claim rejected: {claim.reference}", reason,
           school=claim.school, object_id=claim.pk)
    _notify_school(
        claim.school,
        f"Your claim {claim.reference} for {claim.campaign.name} was not "
        f"approved. Reason: {reason}",
        subject=f"Claim update — {claim.campaign.name}")
    return True, "Claim rejected."


def request_information(claim, user, reason):
    claim.status = "info_required"
    claim.control_note = reason[:2000]
    claim.decision_by = user
    claim.info_requested_at = timezone.now()
    claim.save(update_fields=["status", "control_note", "decision_by",
                              "info_requested_at", "updated_at"])
    _audit(user, f"Offer claim information requested: {claim.reference}", reason,
           school=claim.school, object_id=claim.pk)
    _notify_school(
        claim.school,
        f"The Control Tower needs more information for claim "
        f"{claim.reference}: {reason}",
        subject=f"Action needed — {claim.campaign.name}")
    return True, "Information requested."


def handle_claim_decision(request):
    """Control Tower claim actions. Returns a response or None."""
    action = request.POST.get("action", "")
    if action not in ("offer_claim_approve", "offer_claim_reject",
                      "offer_claim_review", "offer_claim_info"):
        return None
    if not (request.user.is_superuser
            or getattr(request.user, "role", None) in ("ceo", "super_admin")):
        messages.error(request, "CEO access required.")
        return redirect("dashboard")
    claim = OfferClaim.objects.filter(
        pk=request.POST.get("claim_id")).select_related(
        "campaign", "school").first()
    if claim is None:
        messages.error(request, "That claim could not be found.")
        return redirect(reverse("settings") + "?tab=offers#approvals")
    reason = (request.POST.get("note") or "").strip()

    if action == "offer_claim_review":
        if claim.status not in ("submitted", "under_review"):
            messages.error(request, "This claim cannot be placed under review.")
        else:
            claim.status = "under_review"
            claim.control_note = reason or claim.control_note
            claim.save(update_fields=["status", "control_note", "updated_at"])
            _audit(request.user, f"Offer claim under review: {claim.reference}",
                   reason, school=claim.school, object_id=claim.pk)
            messages.success(request, f"Claim {claim.reference} is under review.")
    elif action == "offer_claim_approve":
        ok, msg = approve_claim(claim, request.user, reason)
        (messages.success if ok else messages.error)(request, msg)
    elif action == "offer_claim_reject":
        if not reason:
            messages.error(request, "A rejection reason is required.")
        else:
            ok, msg = reject_claim(claim, request.user, reason)
            (messages.success if ok else messages.error)(request, msg)
    elif action == "offer_claim_info":
        if not reason:
            messages.error(request, "Explain what information is required.")
        else:
            ok, msg = request_information(claim, request.user, reason)
            (messages.success if ok else messages.error)(request, msg)
    return redirect(reverse("settings") + "?tab=offers#approvals")


# ─────────────────────────────────────────────────────────────────────────────
# Control Tower claims workspace data + export
# ─────────────────────────────────────────────────────────────────────────────

def claims_context(request):
    activate_due_benefits()
    qs = (OfferClaim.objects.select_related(
        "campaign", "school", "plan", "decision_by")
        .order_by("-created_at"))
    status = request.GET.get("claim_status", "")
    campaign_id = request.GET.get("claim_campaign", "")
    q = (request.GET.get("claim_q") or "").strip()
    start = request.GET.get("claim_from", "")
    end = request.GET.get("claim_to", "")
    if status:
        qs = qs.filter(status=status)
    if campaign_id:
        qs = qs.filter(campaign_id=campaign_id)
    if q:
        qs = qs.filter(Q(reference__icontains=q) |
                       Q(school__name__icontains=q) |
                       Q(school__code__icontains=q) |
                       Q(campaign__name__icontains=q))
    if start:
        qs = qs.filter(created_at__date__gte=start)
    if end:
        qs = qs.filter(created_at__date__lte=end)

    counts = dict(qs.values_list("status").annotate(n=Count("id")))
    all_claims = OfferClaim.objects.all()
    approved = all_claims.filter(status__in=("approved", "scheduled", "active"))
    totals = {
        "total": all_claims.count(),
        "pending": all_claims.filter(
            status__in=("submitted", "under_review", "info_required")).count(),
        "review": all_claims.filter(status="under_review").count(),
        "approved": approved.count(),
        "rejected": all_claims.filter(status="rejected").count(),
        "scheduled": all_claims.filter(status="scheduled").count(),
        "active": all_claims.filter(status="active").count(),
        "expiring": OfferBenefit.objects.filter(
            state="scheduled",
            starts_on__lte=_today() + timedelta(days=7)).count(),
        "value": approved.aggregate(s=Sum("discount_amount"))["s"] or 0,
    }

    from django.core.paginator import Paginator
    page = Paginator(qs, 20).get_page(request.GET.get("claim_page"))

    selected = None
    if request.GET.get("claim"):
        selected = OfferClaim.objects.filter(
            pk=request.GET.get("claim")).select_related(
            "campaign", "school", "plan", "evaluation", "decision_by").first()
    return {
        "claim_rows": page,
        "claim_counts": counts,
        "claim_totals": totals,
        "claim_statuses": OfferClaim.STATUS_CHOICES,
        "claim_campaigns": OfferCampaign.objects.order_by("name"),
        "claim_selected": selected,
        "claim_benefits": OfferBenefit.objects.select_related(
            "school", "campaign").order_by("-starts_on")[:25],
    }


def export_claims(request):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Claims"
    ws.append(["Reference", "School", "Code", "Offer", "Product", "Plan",
               "Discount", "Activation", "Requested date", "Status",
               "Submitted", "Decision date", "Control note"])
    claims = OfferClaim.objects.select_related(
        "campaign", "school", "plan").order_by("-created_at")
    if request.GET.get("claim_status"):
        claims = claims.filter(status=request.GET["claim_status"])
    for c in claims:
        ws.append([
            c.reference, c.school.name, c.school.code or "",
            c.campaign.name, c.campaign.get_product_scope_display(),
            c.plan_name, float(c.discount_amount),
            c.get_activation_method_display(),
            c.requested_date.strftime("%Y-%m-%d") if c.requested_date else "",
            c.get_status_display(),
            c.created_at.strftime("%Y-%m-%d %H:%M"),
            c.decided_at.strftime("%Y-%m-%d %H:%M") if c.decided_at else "",
            c.control_note,
        ])
    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument."
                     "spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="offer-claims.xlsx"'
    wb.save(response)
    return response
