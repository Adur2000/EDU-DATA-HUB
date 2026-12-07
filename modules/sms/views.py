"""SMS views.

Control Tower: global Celcom Africa settings (Super Admin only).
School Admin: bulk SMS to parents (all/class/selected students) and staff.
Bursar/Finance: per-payment "Send SMS Receipt" button + automated hook.
"""
import logging

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from results.models import AuditLog, Fee, School, SchoolClass, StaffRecord, Student

from . import services
from .models import SmsLog, SmsSettings
from .providers import SmsProviderError

logger = logging.getLogger(__name__)


def _is_control_tower(user):
    return user.is_superuser or user.role in ("ceo", "super_admin")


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
    return user.school if user.school_id else None


# ---------------------------------------------------------------------------
# Control Tower settings
# ---------------------------------------------------------------------------

@staff_member_required
def sms_settings(request):
    if not _is_control_tower(request.user):
        messages.error(request, "Only Super Admins can manage SMS settings.")
        return redirect("dashboard")
    settings_row = SmsSettings.get_solo()
    if request.method == "POST":
        settings_row.is_active = request.POST.get("is_active") == "on"
        settings_row.payments_enabled = request.POST.get("payments_enabled") == "on"
        if request.POST.get("partner_id"):
            settings_row.set_partner_id(request.POST.get("partner_id"))
        if request.POST.get("api_key"):
            settings_row.set_api_key(request.POST.get("api_key"))
        if request.POST.get("shortcode"):
            settings_row.set_shortcode(request.POST.get("shortcode"))
        settings_row.updated_by = request.user
        settings_row.save()
        AuditLog.objects.create(
            user=request.user, school=None, action="Updated SMS settings",
            action_type="sms_config", model_name="SmsSettings",
            object_id=str(settings_row.pk),
        )
        messages.success(request, "SMS settings saved.")
        return redirect("module_sms:settings")
    def mask(v):
        return (v[:3] + "*" * max(4, len(v) - 3)) if v else ""
    return render(request, "sms/settings.html", {
        "settings": settings_row,
        "masked": {
            "partner_id": mask(settings_row.partner_id),
            "api_key": mask(settings_row.api_key),
            "shortcode": mask(settings_row.shortcode),
        },
    })


# ---------------------------------------------------------------------------
# School Admin: bulk SMS
# ---------------------------------------------------------------------------

@login_required
def compose(request):
    """Compose SMS: tabs for Parents (all/class/students) and Staff."""
    if not _can_send(request.user):
        messages.error(request, "You do not have permission to send SMS.")
        return redirect("dashboard")
    school = _school_of(request.user)
    if not school:
        messages.error(request, "No school context.")
        return redirect("dashboard")

    classes = SchoolClass.objects.filter(school=school).order_by("name")
    students = Student.objects.filter(school=school).order_by("name")
    staff_count = StaffRecord.objects.filter(school=school).exclude(phone="").count()
    logs = SmsLog.objects.filter(school=school)[:30]

    return render(request, "sms/compose.html", {
        "classes": classes,
        "students": students,
        "staff_count": staff_count,
        "logs": logs,
        "configured": services._settings_active() is not None,
    })


@login_required
@require_POST
def send_bulk(request):
    """Queue a bulk SMS. Recipients resolved + deduplicated server-side."""
    if not _can_send(request.user):
        return JsonResponse({"ok": False, "message": "Forbidden"}, status=403)
    school = _school_of(request.user)
    message = request.POST.get("message", "").strip()
    audience = request.POST.get("audience", "parents")
    if not message:
        return JsonResponse({"ok": False, "message": "Message is required."}, status=400)
    if not services._settings_active():
        return JsonResponse({
            "ok": False, "coming_soon": True,
            "message": "SMS sending is coming soon - the provider is not configured yet.",
        }, status=200)

    if audience == "staff":
        recipients = services.recipients_for_staff(school)
        source = "bulk_staff"
    else:
        student_ids = request.POST.getlist("student_ids")
        class_id = request.POST.get("class_id")
        students = Student.objects.filter(school=school)
        if student_ids:
            students = students.filter(id__in=student_ids)
        elif class_id:
            students = students.filter(student_class_id=class_id)
        recipients = services.recipients_for_students(students)
        source = "bulk_parents"

    count = services.enqueue_bulk(
        school=school, sender=request.user, recipients=recipients,
        message=message, source=source,
    )
    # Drain small batches immediately; large ones stay queued for the worker.
    if count:
        services.process_outbox(limit=50)
    return JsonResponse({
        "ok": True, "queued": count,
        "message": f"{count} SMS queued for sending.",
    })


@login_required
def recipients_preview(request):
    """Live recipient count for the compose screen (dedup applied)."""
    if not _can_send(request.user):
        return JsonResponse({"ok": False}, status=403)
    school = _school_of(request.user)
    audience = request.GET.get("audience", "parents")
    if audience == "staff":
        count = len(services.recipients_for_staff(school))
    else:
        student_ids = request.GET.getlist("student_ids")
        class_id = request.GET.get("class_id")
        students = Student.objects.filter(school=school)
        if student_ids:
            students = students.filter(id__in=student_ids)
        elif class_id:
            students = students.filter(student_class_id=class_id)
        count = len(services.recipients_for_students(students))
    return JsonResponse({"ok": True, "count": count})


# ---------------------------------------------------------------------------
# Finance: SMS receipt for a payment
# ---------------------------------------------------------------------------

@login_required
@require_POST
def send_payment_sms(request, fee_id):
    """Bursar clicks "Send SMS Receipt" on a payment row (or re-send)."""
    if not _can_send(request.user):
        return JsonResponse({"ok": False, "message": "Forbidden"}, status=403)
    fee = get_object_or_404(Fee, pk=fee_id)
    school = _school_of(request.user)
    if not _is_control_tower(request.user) and fee.school_id != (school.id if school else None):
        return JsonResponse({"ok": False, "message": "Forbidden"}, status=403)

    if not services._settings_active():
        return JsonResponse({
            "ok": False, "coming_soon": True,
            "message": "SMS is coming soon - the provider is not configured yet.",
        }, status=200)

    sms_log = services.queue_payment_confirmation(
        fee, sender=request.user, source="payment_confirmation",
    )
    if not sms_log:
        return JsonResponse({
            "ok": False,
            "message": "No valid parent phone found for this student.",
        }, status=400)
    sent, failed = services.process_outbox(limit=5)
    if sms_log.refresh_from_db() or True:
        sms_log.refresh_from_db()
    return JsonResponse({
        "ok": sms_log.status == "sent",
        "status": sms_log.status,
        "message": (
            f"SMS sent to {sms_log.phone}." if sms_log.status == "sent"
            else f"SMS failed: {sms_log.error_message or 'provider error'}"
        ),
    })


# ---------------------------------------------------------------------------
# Chat "Also send as SMS" hook (called from the communication module)
# ---------------------------------------------------------------------------

@login_required
@require_POST
def send_chat_sms(request, conversation_id):
    """Optional helper endpoint; the chat view also calls the service directly.
    Kept for decoupled/integration testing."""
    if not services._settings_active():
        return JsonResponse({"ok": False, "coming_soon": True}, status=200)
    content = request.POST.get("content", "").strip()
    school = _school_of(request.user)
    if not content or not school:
        return JsonResponse({"ok": False}, status=400)
    sms_log = services.enqueue_sms(
        school=school, sender=request.user, phone=request.POST.get("phone", ""),
        recipient_name=request.POST.get("name", ""), message=content,
        source="chat",
    )
    services.process_outbox(limit=5)
    return JsonResponse({"ok": True, "sms_id": sms_log.pk})


# ---------------------------------------------------------------------------
# Outbox drain (cron/worker entrypoint)
# ---------------------------------------------------------------------------

@staff_member_required
@require_POST
def process_outbox_view(request):
    sent, failed = services.process_outbox(limit=200)
    return JsonResponse({"ok": True, "sent": sent, "failed": failed})
