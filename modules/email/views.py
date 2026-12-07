"""HTTP views for the email channel.

All endpoints are feature-flagged: when the email channel is off, the UI
hides email entirely and the endpoints respond with coming_soon/unavailable
without affecting chat or SMS.
"""
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from results.models import AuditLog, Fee, School, SchoolClass, StaffRecord, Student

from . import services
from .models import EmailLog, EmailSettings, SchoolEmailSettings

logger = logging.getLogger(__name__)


def _is_control_tower(user):
    return user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin")


def _is_school_admin(user):
    from results.group_access import has_school_admin_rights
    return has_school_admin_rights(user)


def _can_send(user):
    """School admins always; teachers explicitly granted Communication by
    the school admin's Staff Permissions card."""
    if _is_school_admin(user):
        return True
    if getattr(user, "role", "") == "teacher":
        try:
            from results.views import has_perm_flag
            return has_perm_flag(user, "can_access_communication")
        except Exception:
            return False
    return False


def _school_of(user):
    return getattr(user, "school", None)


@login_required
def compose(request):
    """Email compose screen with recipient filters + dedupe preview."""
    school = _school_of(request.user)
    if not school:
        messages.error(request, "No school context.")
        return redirect("dashboard")
    if not services.email_enabled_for(school):
        return render(request, "email/coming_soon.html", {"channel": "Email"}, status=200)

    classes = SchoolClass.objects.filter(school=school).order_by("name")
    students = Student.objects.filter(school=school).order_by("name")
    staff_roles = (
        StaffRecord.objects.filter(school=school)
        .values_list("role", flat=True).distinct()
    )
    logs = EmailLog.objects.filter(school=school)[:30]
    return render(request, "email/compose.html", {
        "classes": classes,
        "students": students,
        "staff_roles": staff_roles,
        "logs": logs,
        "configured": services.email_enabled_for(school),
    })


@login_required
@require_POST
def recipients_preview_view(request):
    """AJAX: deduplication preview counts."""
    school = _school_of(request.user)
    if not school:
        return JsonResponse({"ok": False}, status=403)
    preview = services.recipients_preview(
        school, request.POST.get("audience", ""), request.POST.get("audience_id", "") or None,
    )
    return JsonResponse({
        "ok": True,
        "students_count": preview["students_count"],
        "unique_emails": len(preview["recipients"]),
    })


@login_required
@require_POST
def send_bulk(request):
    """Queue a bulk email. Tenant-scoped, deduplicated, failure-safe."""
    school = _school_of(request.user)
    if not school or not _can_send(request.user):
        messages.error(request, "You do not have permission to send emails.")
        return redirect("dashboard")
    if not services.email_enabled_for(school):
        messages.warning(request, "Email channel is not enabled yet — coming soon.")
        return redirect("module_communication:dashboard")

    subject = request.POST.get("subject", "").strip()
    body = request.POST.get("body", "").strip()
    audience = request.POST.get("audience", "")
    audience_id = request.POST.get("audience_id", "") or None
    scheduled_raw = request.POST.get("scheduled_for", "").strip()
    scheduled_for = None
    if scheduled_raw:
        from django.utils.dateparse import parse_datetime
        scheduled_for = parse_datetime(scheduled_raw)

    if not subject or not body:
        messages.error(request, "Subject and message are required.")
        return redirect("module_email:compose")

    created = services.queue_bulk(
        school=school, sender=request.user, audience=audience,
        audience_id=audience_id, subject=subject, body=body,
        is_html=request.POST.get("is_html") == "on",
        scheduled_for=scheduled_for,
    )
    if scheduled_for:
        messages.success(request, f"Scheduled {len(created)} email(s) for later sending.")
    else:
        sent, failed = services.process_outbox(limit=20)
        messages.success(
            request,
            f"Queued {len(created)} email(s) — {sent} sent now, {failed} will retry.",
        )
    AuditLog.objects.create(
        user=request.user, school=school,
        action=f"Sent bulk email to audience '{audience}' ({len(created)} recipients)",
        action_type="email_send", model_name="EmailLog", object_id="bulk",
    )
    return redirect("module_email:compose")


@login_required
@require_POST
def send_payment_receipt(request, fee_id):
    """Manual 'Send Email Receipt' from the finance dashboard. Idempotent."""
    fee = get_object_or_404(Fee, id=fee_id)
    school = _school_of(request.user)
    if not school or fee.school_id != school.pk:
        return JsonResponse({"ok": False, "error": "Not allowed"}, status=403)
    if not services.email_enabled_for(school):
        return JsonResponse({"ok": False, "coming_soon": True}, status=200)

    log = services.queue_payment_confirmation(fee)
    if not log:
        return JsonResponse({"ok": False, "error": "No parent email on file"}, status=200)
    if log.status == "queued":
        services.process_outbox(limit=5)
    log.refresh_from_db()
    return JsonResponse({"ok": True, "status": log.status, "to": log.to_email})


@login_required
@require_POST
def send_chat_email(request, conversation_id):
    """Optional helper endpoint mirroring the SMS chat hook."""
    from modules.communication.models import Conversation

    conv = get_object_or_404(Conversation, pk=conversation_id)
    # Tenant guard: only conversation members / same-school / Control Tower.
    u = request.user
    allowed = (
        u.is_superuser or getattr(u, "role", "") in ("ceo", "super_admin")
        or (conv.school_id and u.school_id == conv.school_id)
        or conv.members.filter(user=u).exists()
    )
    if not allowed:
        return JsonResponse({"ok": False, "error": "Not allowed"}, status=403)
    if not services.email_enabled_for(conv.school):
        return JsonResponse({"ok": False, "coming_soon": True}, status=200)
    subject = request.POST.get("subject", "").strip() or "New message from your school"
    created = []
    for member in conv.members.exclude(user=request.user):
        email = services._valid_email(getattr(member.user, "email", "") or "")
        if email:
            log, ok = services.enqueue_email(
                school=conv.school, sender=request.user, to_email=email,
                to_name=member.user.get_full_name(), subject=subject,
                body=request.POST.get("content", ""), source="chat",
            )
            if ok and log:
                created.append(log)
    services.process_outbox(limit=10)
    return JsonResponse({"ok": True, "sent": len(created)})


# ---------------------------------------------------------------------------
# Provider webhook (deliveries, bounces, complaints)
# ---------------------------------------------------------------------------

@csrf_exempt
@require_POST
def provider_webhook(request):
    """Receives provider events: delivered / bounced / complained.

    Hard bounces and complaints add the address to EmailSuppression. Token
    validated against EMAIL_WEBHOOK_TOKEN env if set.
    """
    token = request.GET.get("token", "") or request.headers.get("X-Webhook-Token", "")
    import os
    expected = os.environ.get("EMAIL_WEBHOOK_TOKEN", "")
    if expected and token != expected:
        return JsonResponse({"ok": False}, status=403)

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False}, status=400)

    event = (payload.get("event") or payload.get("type") or "").lower()
    email = (payload.get("email") or payload.get("recipient") or "").strip().lower()
    message_id = payload.get("message_id") or payload.get("MessageId") or ""
    if not email or not event:
        return JsonResponse({"ok": False}, status=400)

    log = EmailLog.objects.filter(provider_message_id=message_id).first() \
        or EmailLog.objects.filter(to_email=email).order_by("-created_at").first()

    if event in ("delivered", "accept"):
        if log:
            log.status = "delivered"
            log.save(update_fields=["status"])
    elif event in ("bounce", "permanent_failure"):
        hard = (payload.get("severity") or "permanent") == "permanent" or "hard" in event
        if log and hard:
            log.status = "bounced"
            log.save(update_fields=["status"])
            EmailSuppression.objects.get_or_create(
                email=email,
                defaults={"reason": "hard_bounce", "school": log.school if log else None},
            )
    elif event in ("complaint", "spam_complaint"):
        if log:
            log.status = "complained"
            log.save(update_fields=["status"])
            EmailSuppression.objects.get_or_create(
                email=email,
                defaults={"reason": "complaint", "school": log.school if log else None},
            )
    return JsonResponse({"ok": True})


# ---------------------------------------------------------------------------
# Preference centre (public, tokenised)
# ---------------------------------------------------------------------------

def unsubscribe(request, token):
    from .models import EmailUnsubscribe

    entry = EmailUnsubscribe.objects.filter(token=token).first()
    return render(request, "email/unsubscribe.html", {
        "entry": entry,
        "channels": EmailUnsubscribe._meta.get_field("channel").choices,
    }, status=200 if entry else 404)


@require_POST
def unsubscribe_update(request, token):
    from .models import EmailUnsubscribe

    entry = get_object_or_404(EmailUnsubscribe, token=token)
    entry.save()  # confirmed
    return render(request, "email/unsubscribe_done.html", {"entry": entry})
