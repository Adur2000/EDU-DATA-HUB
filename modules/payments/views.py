"""HTTP views for the payments module.

Parents: payment status + STK initiation behind the school-level enable flag.
Accountants: real-time feed API (initial snapshot + event polling endpoint).
Super Admin: platform payment configuration pages (Control Tower).
Schools: per-school payment settings page (admin).
Daraja: callback endpoint (unauthenticated but validated + audited).
"""
import json
import logging

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from results.desk_access import desk_required
from results.models import AuditLog, School, TeacherPermission

from . import services
from .models import (
    PaymentEvent, PaymentTransaction, PlatformPaymentConfiguration,
    SchoolPaymentSettings,
)
from .providers import get_provider

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _is_control_tower(user):
    return user.is_superuser or user.role in ("ceo", "super_admin")


def _is_accountant(user):
    if _is_control_tower(user):
        return True
    if user.role == "admin":
        return True
    from results.group_access import is_group_head
    if is_group_head(user):
        return True
    perm = TeacherPermission.objects.filter(
        teacher__user=user, can_manage_accounting=True,
    ).first()
    if perm:
        return True
    from results.models import StaffPermission

    staff_perm = StaffPermission.objects.filter(
        staff__user=user, can_manage_accounting=True,
    ).first()
    return bool(staff_perm)


# ---------------------------------------------------------------------------
# Parent portal
# ---------------------------------------------------------------------------

def _pay_fees_audience(user):
    """The Pay Fees page belongs to parents and students; a store manager or
    chef who opens it is sent back to their own desk by the finance gate."""
    role = (getattr(user, "role", "") or "").strip().lower()
    return role in ("parent", "student")


@desk_required("finance", exempt=_pay_fees_audience)
def parent_payment_home(request):
    """Parent-facing payment page. Shows status; the Pay button surfaces a
    professional "coming soon" modal until payments are enabled."""
    student = services.resolve_parent_student(request.user)
    school_settings = (
        services.get_school_settings(student.school) if student else None
    )
    enabled = bool(school_settings and school_settings.payments_enabled
                   and school_settings.is_active)
    # Say exactly what is missing instead of a vague "coming soon": the school
    # can enable the switch but still have no PayBill/Till to collect into.
    blocked_reason = ""
    if student and not enabled:
        blocked_reason = (
            f"M-Pesa payments for {student.school.name} are being activated."
        )
    elif student and not school_settings.effective_short_code:
        blocked_reason = (
            f"{student.school.name} has not added its M-Pesa PayBill or Till "
            "number yet."
        )
    elif student:
        try:
            services.get_active_platform_config(school_settings.provider)
        except services.PaymentConfigurationError as exc:
            blocked_reason = str(exc)
    transactions = []
    if student:
        transactions = PaymentTransaction.objects.filter(student=student)[:10]

    # Real fee position for the KPI strip (same ledger the statement uses).
    fee_ctx = None
    is_portal = request.user.role == "parent" or request.user.role == "student"
    if student:
        from results.models import Fee, Invoice
        invoices = Invoice.objects.filter(student=student)
        billed = invoices.aggregate(t=Sum("grand_total"))["t"] or 0
        paid = invoices.aggregate(t=Sum("paid_amount"))["t"] or 0
        direct = (
            Fee.objects.filter(student=student, invoice_id__isnull=True)
            .aggregate(t=Sum("amount"))["t"] or 0
        )
        paid_total = paid + direct
        outstanding = max(int(round(billed - paid_total)), 0)
        fee_ctx = {
            "billed": billed,
            "paid": paid_total,
            "outstanding": outstanding,
            "in_credit": paid_total > billed,
            "percent": int(round(paid_total / billed * 100)) if billed else 0,
        }
    # Learners reach this page from their own statement, so send the
    # "View Fees Statement" button back to the page they came from.
    if request.user.role == "student":
        statement_url = reverse("student_fees")
    else:
        statement_url = reverse("parent_fee_statement")
        if student:
            statement_url += f"?child={student.student_id}"

    context = {
        "student": student,
        "school_settings": school_settings,
        "enabled": enabled,
        "blocked_reason": blocked_reason,
        "transactions": transactions,
        "fee_ctx": fee_ctx,
        "statement_url": statement_url,
        "is_portal": is_portal,
        "is_student": request.user.role == "student",
        "base_template": (
            "results/portal/portal_base.html"
            if is_portal else "base.html"
        ),
        "page_title": "Pay Fees",
        "page_subtitle": "Secure M-Pesa payments • Instant receipts",
    }
    if is_portal:
        # Full portal chrome (sidebar, home link) for portal users.
        from results.portal_views import _portal_ctx

        context.update(_portal_ctx(request.user, {}, request))
    return render(request, "payments/parent.html", context)


@login_required
@require_POST
def initiate_payment(request):
    """Parent clicks Pay Fees -> STK push initiation (JSON API)."""
    try:
        student = services.resolve_parent_student(
            request.user, request.POST.get("student_id") or None,
        )
        tx, provider_data = services.initiate_payment(
            parent_user=request.user,
            student=student,
            amount=request.POST.get("amount"),
            phone=request.POST.get("phone"),
        )
        return JsonResponse({
            "ok": True,
            "transaction_id": tx.reference,
            "status": tx.status,
            "checkout_request_id": tx.checkout_request_id,
            "merchant_request_id": tx.merchant_request_id,
        })
    except services.PaymentConfigurationError as exc:
        return JsonResponse({"ok": False, "coming_soon": True, "message": str(exc)}, status=200)
    except ValueError as exc:
        return JsonResponse({"ok": False, "message": str(exc)}, status=400)
    except Exception:
        logger.exception("Payment initiation failed for user %s", request.user.pk)
        return JsonResponse(
            {"ok": False, "message": "Payment initiation failed. Please try again."},
            status=502,
        )


@login_required
def parent_payment_status(request, reference):
    """JSON status of one of the parent's own online payments. The Make
    Payment page polls this after an STK push; once the transaction turns
    successful it exposes receipt_url so the parent can download instantly."""
    tx = _parent_transaction_for(request, reference)
    if not tx:
        return JsonResponse({"ok": False, "detail": "Not found"}, status=404)
    payload = {
        "ok": True,
        "status": tx.status,
        "reference": tx.reference,
        "amount": str(tx.amount),
        "receipt_number": tx.mpesa_receipt_number or "",
    }
    if tx.status == "success":
        payload["receipt_url"] = reverse(
            "module_payments:parent_receipt_pdf", args=[tx.reference]
        )
    return JsonResponse(payload)


@login_required
def parent_receipt_pdf(request, reference):
    """Downloadable PDF receipt for one of the parent's own successful
    online payments. Reuses the existing receipt PDF engine, with a strict
    ownership check: a parent can only ever reach their own payments."""
    tx = _parent_transaction_for(request, reference)
    if not tx:
        return HttpResponse("Not found", status=404)
    if tx.status != "success":
        messages.warning(
            request,
            "A receipt becomes available once the payment succeeds.",
        )
        return redirect("module_payments:parent_payment_home")
    fee = services.find_fee_for_transaction(tx)
    if not fee:
        messages.warning(
            request,
            "Receipt not found for this payment — please contact the school office.",
        )
        return redirect("module_payments:parent_payment_home")
    from results.views import download_receipt_pdf  # lazy: avoids import cycle

    return download_receipt_pdf(request, fee.id)


def _parent_transaction_for(request, reference):
    """Resolve a PaymentTransaction the requesting parent owns (their own
    transaction, or one for a student linked to them). Returns None when the
    reference is unknown or does not belong to the requester."""
    tx = (
        PaymentTransaction.objects.filter(reference=reference)
        .select_related("student", "student__school")
        .first()
    )
    if not tx:
        return None
    user = request.user
    if tx.parent_id == user.id:
        return tx
    # Parents see their children's payments; a learner sees their own.
    # Staff were never routed through this helper.
    if user.role in ("parent", "student") and services.parent_owns_student(user, tx.student):
        return tx
    return None


# ---------------------------------------------------------------------------
# Accountant real-time feed (polling now; Channels can consume the same events)
# ---------------------------------------------------------------------------

@login_required
def accountant_feed(request):
    """GET snapshot + events since cursor. Accountant/Control-Tower only."""
    if not _is_accountant(request.user):
        return JsonResponse({"detail": "Forbidden"}, status=403)
    school = request.user.school or (
        School.objects.first() if _is_control_tower(request.user) else None
    )
    if not school:
        return JsonResponse({"detail": "No school context"}, status=400)

    try:
        after_id = int(request.GET.get("after", 0))
    except (TypeError, ValueError):
        after_id = 0
    limit = min(200, max(1, _to_int(request.GET.get("limit"), 100)))

    if after_id == 0:
        snapshot = services.latest_snapshot(school, limit=limit)
        cursor = (PaymentEvent.objects.filter(school=school)
                  .order_by("-id").values_list("id", flat=True).first() or 0)
        return JsonResponse({
            "snapshot": [t.to_feed_payload() for t in snapshot],
            "events": [],
            "cursor": cursor,
        })

    events = services.feed_events(school, after_id=after_id, limit=limit)
    return JsonResponse({
        "snapshot": [],
        "events": [
            {"id": e.id, "type": e.event_type, "payload": e.payload,
             "created_at": e.created_at.isoformat()}
            for e in events
        ],
        "cursor": events[-1].id if events else after_id,
    })


def _to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Safaricom Daraja callback (unauthenticated; validated + audited)
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def daraja_callback(request):
    """Receives Daraja STK push result notifications (always ACK 200)."""
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        logger.warning("Daraja callback with invalid JSON")
        return _ack()

    callback = (body.get("Body") or {}).get("stkCallback") or {}
    if not callback:
        logger.warning("Daraja callback with unexpected payload: %s", body)
        return _ack()

    items = {}
    for item in callback.get("CallbackMetadata", {}).get("Item", []) or []:
        items[item.get("Name")] = item.get("Value")

    try:
        services.finalize_payment(
            checkout_request_id=str(callback.get("CheckoutRequestID") or ""),
            merchant_request_id=str(callback.get("MerchantRequestID") or ""),
            result_code=int(callback.get("ResultCode", 1)),
            result_description=str(callback.get("ResultDesc") or ""),
            receipt_number=str(items.get("MpesaReceiptNumber") or ""),
            callback_payload=body,
        )
    except (ValueError, TypeError):
        logger.exception("Invalid Daraja callback: %s", body)

    # Subscription renewals travel through the same Daraja endpoint. Forward
    # the payload to the billing orchestrator, which is idempotent — fee
    # payments never match a billing PaymentAttempt and vice versa.
    try:
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        PaymentOrchestrator.handle_callback("daraja", body)
    except Exception:
        logger.exception("Billing orchestrator callback failed: %s", body)
    return _ack()


# ---------------------------------------------------------------------------
# KCB Buni callback (unauthenticated; validated + audited)
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def kcb_callback(request):
    """Receives KCB Buni STK push result notifications (always ACK 200).

    Buni posts the outcome of an express-price (STK) push here. Settlement
    runs through the billing orchestrator, which matches the notification to
    a PaymentAttempt by provider reference and is idempotent under retries.
    """
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        logger.warning("KCB callback with invalid JSON")
        return _ack()

    try:
        from modules.billing.services.payment_orchestrator import PaymentOrchestrator

        PaymentOrchestrator.handle_callback("kcb_buni", body)
    except Exception:
        logger.exception("KCB callback settlement failed: %s", body)
    return _ack()


def _ack():
    return JsonResponse({"ResultCode": 0, "ResultDesc": "Accepted"})


# ---------------------------------------------------------------------------
# Control Tower: platform configuration (Super Admin only)
# ---------------------------------------------------------------------------

def _mask(value, keep=3):
    if not value:
        return ""
    return value[:keep] + "*" * max(4, len(value) - keep)


@staff_member_required
def platform_config(request):
    if not _is_control_tower(request.user):
        messages.error(request, "Only Super Admins can manage payment configuration.")
        return redirect("dashboard")
    config = PlatformPaymentConfiguration.objects.filter(is_active=True).first()
    if request.method == "POST":
        provider = request.POST.get("provider", "mpesa_daraja")
        config = config or PlatformPaymentConfiguration(provider=provider)
        config.provider = provider
        config.environment = request.POST.get("environment", "sandbox")
        config.callback_url = request.POST.get("callback_url", "").strip()
        config.token_cache_seconds = max(60, _to_int(request.POST.get("token_cache_seconds"), 3500))
        config.is_active = True
        # Secrets are updated only when a new value is supplied; existing ones
        # are never echoed back into the form.
        if request.POST.get("consumer_key"):
            config.set_consumer_key(request.POST.get("consumer_key"))
        if request.POST.get("consumer_secret"):
            config.set_consumer_secret(request.POST.get("consumer_secret"))
        if request.POST.get("passkey"):
            config.set_passkey(request.POST.get("passkey"))
        config.updated_by = request.user
        config.save()
        AuditLog.objects.create(
            user=request.user, school=None,
            action="Updated platform payment configuration",
            action_type="payment_config",
            model_name="PlatformPaymentConfiguration",
            object_id=str(config.pk),
        )
        messages.success(request, "Payment configuration saved.")
        # The Finance hub tabbed page posts here with return_to set; keep the
        # user on that tab instead of the standalone page.
        if request.POST.get("return_to") == "finance_hub":
            return redirect("/finance/?tab=platform")
        return redirect("module_payments:platform_config")
    masked = {}
    if config:
        masked = {
            "consumer_key": _mask(config.consumer_key),
            "consumer_secret": _mask(config.consumer_secret),
            "passkey": _mask(config.passkey),
        }
    return render(request, "payments/platform_config.html", {
        "config": config, "masked": masked,
    })


@staff_member_required
@require_POST
def test_platform_connection(request):
    """Test Connection button: validates completeness and requests a Daraja
    OAuth token. Never exposes secrets in the response."""
    if not _is_control_tower(request.user):
        return JsonResponse({"ok": False, "message": "Forbidden"}, status=403)
    config = PlatformPaymentConfiguration.objects.filter(is_active=True).first()
    if not config or not config.is_complete:
        return JsonResponse({"ok": False, "message": "Configuration incomplete."})
    try:
        provider = get_provider(config.provider)
        token = provider._access_token(config)
        ok = bool(token)
        message = "Connection successful - Daraja token obtained." if ok else "No token returned."
    except Exception as exc:
        ok, message = False, str(exc)[:200]
    return JsonResponse({"ok": ok, "message": message})


# ---------------------------------------------------------------------------
# School payment settings (Control Tower for any school; admin for own school)
# ---------------------------------------------------------------------------

@staff_member_required
def school_payment_settings(request, school_id):
    if not _is_control_tower(request.user) and request.user.school_id != school_id:
        messages.error(request, "You can only manage your own school's settings.")
        return redirect("dashboard")
    school = get_object_or_404(School, pk=school_id)
    settings_row = services.get_school_settings(school)
    if request.method == "POST":
        settings_row.provider = request.POST.get("provider", settings_row.provider)
        settings_row.payments_enabled = request.POST.get("payments_enabled") == "on"
        settings_row.paybill_number = request.POST.get("paybill_number", "").strip()
        settings_row.till_number = request.POST.get("till_number", "").strip()
        settings_row.business_short_code = request.POST.get("business_short_code", "").strip()
        settings_row.account_reference_format = (
            request.POST.get("account_reference_format", "{student_id}").strip()
            or "{student_id}"
        )
        settings_row.default_payment_description = (
            request.POST.get("default_payment_description", "School fees payment").strip()
            or "School fees payment"
        )
        settings_row.receipt_prefix = request.POST.get("receipt_prefix", "").strip()
        settings_row.is_active = True
        settings_row.updated_by = request.user
        settings_row.save()
        AuditLog.objects.create(
            user=request.user, school=school,
            action=f"Updated payment settings for {school.name}",
            action_type="payment_config",
            model_name="SchoolPaymentSettings",
            object_id=str(settings_row.pk),
        )
        messages.success(request, "School payment settings saved.")
        return redirect("module_payments:school_payment_settings", school_id=school.pk)
    return render(request, "payments/school_settings.html", {
        "school": school, "settings": settings_row,
    })
