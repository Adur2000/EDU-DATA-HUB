"""
WhatsApp intake views.

Public/portal surface
  * GET  /modules/communication/whatsapp/context/   -> widget config (JSON)
  * POST /modules/communication/whatsapp/send/      -> portal users send a message

Inboxes
  * GET  /modules/communication/whatsapp/inbox/     -> school-admin inbox
  * GET  /modules/communication/whatsapp/tower/     -> Control Tower inbox
  * POST /modules/communication/whatsapp/reply/<pk>/ -> reply (marks replied)
  * POST /modules/communication/whatsapp/read/       -> mark inbox read

Meta Cloud API webhook (public, CSRF-exempt, token-verified)
  * GET/POST /modules/communication/whatsapp/webhook/
"""
import hashlib
import hmac
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.db import models as db_models
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from results.group_access import has_school_admin_rights, is_group_head
from results.models import User

from .models import Conversation, ConversationMember, Message
from .models import Notification
from .whatsapp import (
    WhatsAppInboundMessage,
    admin_inbox,
    resolve_sender_phone,
    route_message,
    tower_inbox,
    unread_count_for,
    wa_credentials,
    wa_is_configured,
    wa_normalize_e164,
    wa_send_text,
)

logger = logging.getLogger(__name__)


# ── Widget context helpers ───────────────────────────────────────────────────


def wa_widget_context(user):
    """Context dict consumed by the floating WhatsApp widget partial."""
    token, _phone_id, _verify = wa_credentials()
    number = ""
    if user.is_authenticated and user.role in {"admin", "super_admin", "ceo"}:
        # Admins message the Control Tower support desk.
        from results.models import HelpReachoutSettings

        number = HelpReachoutSettings.load().whatsapp_number
    return {
        "wa_live": bool(token),
        "wa_support_number": number,
    }


def _store_in_conversation(msg):
    """Mirror the WhatsApp row into the module's normal Conversation stream so
    admins see WhatsApp messages beside regular in-app messages."""
    try:
        conv, _ = Conversation.objects.get_or_create(
            school=msg.school,
            title=f"WhatsApp — {msg.sender_name}",
            defaults={"created_by": msg.sender, "is_active": True},
        )
        conv_user = msg.sender
        if conv_user is None:
            conv_user = User.objects.filter(
                school=msg.school, role="admin", is_active=True
            ).first()
        if conv_user is not None:
            ConversationMember.objects.get_or_create(
                conversation=conv, user=conv_user
            )
        Message.objects.create(
            conversation=conv,
            sender=conv_user or User.objects.filter(is_superuser=True).first(),
            content=msg.body,
            message_type="text",
        )
    except Exception:  # pragma: no cover - mirroring must never break intake
        logger.exception("WhatsApp conversation mirror failed")


# ── Portal send ──────────────────────────────────────────────────────────────


@login_required
@require_POST
def wa_customer_care_settings(request):
    """Control Tower: update the customer-care WhatsApp number behind the
    floating Customer Care widget (public website + system) on the Communication
    dashboard. Writes the same ``HelpReachoutSettings`` singleton every other
    surface reads, so the change is live everywhere at once."""
    user = request.user
    if not (user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin")):
        messages.warning(request, "Customer care settings are managed by the Control Tower.")
        return redirect("module_communication:ceo_dashboard")

    from results.help_reachout import clear_help_reachout_cache
    from results.models import HelpReachoutSettings

    raw = (request.POST.get("whatsapp_number") or "").strip()
    obj = HelpReachoutSettings.load()
    before = obj.whatsapp_number
    digits = wa_normalize_e164(raw) if raw else ""
    # Keep the "+" so the number renders the same everywhere it is shown.
    obj.whatsapp_number = f"+{digits}" if digits else ""
    obj.save(update_fields=["whatsapp_number"])
    clear_help_reachout_cache()

    try:
        from results.audit import log_event

        log_event(
            user,
            None,
            "Updated customer care WhatsApp number "
            f"({before or 'unset'} → {obj.whatsapp_number or 'cleared'})",
            module="communication",
            model_name="HelpReachoutSettings",
            object_id=str(obj.pk),
        )
    except Exception:  # pragma: no cover - audit must never block the save
        logger.exception("Customer care WhatsApp audit log failed")

    messages.success(
        request,
        "Customer care WhatsApp number saved — the website and system widget "
        "now open a chat with it."
        if obj.whatsapp_number
        else "Customer care WhatsApp number cleared — the widget falls back to "
        "the platform default.",
    )
    return redirect("module_communication:ceo_dashboard")


@login_required
@require_POST
def wa_send(request):
    user = request.user
    body = (request.POST.get("body") or "").strip()
    if not body:
        return JsonResponse({"ok": False, "error": "Message is empty."}, status=400)

    if user.role in {"admin", "super_admin", "ceo"}:
        school = None  # tower routing resolves display only
    else:
        # user.school (None = no attachment) — route_message escalates
        # school-less portal users to the Control Tower automatically.
        school = user.school

    msg = route_message(
        school=school,
        sender=user,
        sender_phone="",
        body=body,
    )
    _store_in_conversation(msg)
    return JsonResponse({
        "ok": True,
        "id": msg.pk,
        "routed_to": "Control Tower" if msg.escalated_to_tower else "School Admin",
    })


# ── Inboxes ──────────────────────────────────────────────────────────────────


def _grouped(rows):
    """Group consecutive rows per sender for chat-style display."""
    groups, order = {}, []
    for row in rows:
        key = (row.sender_name, row.sender_phone, row.school_id)
        if key not in groups:
            groups[key] = {"sender": row, "items": []}
            order.append(key)
        groups[key]["items"].append(row)
    return [groups[k] for k in order]


@login_required
def wa_inbox(request):
    user = request.user
    if not has_school_admin_rights(user):
        messages.warning(request, "WhatsApp inbox is for school admins.")
        return redirect("school_admin_dashboard")

    if user.school and user.role not in ("super_admin", "ceo") and not user.is_superuser:
        rows = admin_inbox(user.school)
        is_tower = False
    elif user.role in {"super_admin", "ceo"} or user.is_superuser:
        rows = tower_inbox()
        is_tower = True
    else:
        # School admin without a school attachment sees nothing.
        messages.warning(request, "Your account is not attached to a school.")
        return redirect("school_admin_dashboard")

    WhatsAppInboundMessage.objects.filter(
        pk__in=[r.pk for r in rows[:200]], is_read=False
    ).update(is_read=True, status="read")

    return render(
        request,
        "communication/whatsapp_inbox.html",
        {
            "groups": _grouped(rows[:200]),
            "is_tower": is_tower,
            "unread_total": unread_count_for(user),
            "wa_live": wa_is_configured(),
        },
    )


@login_required
def wa_tower_inbox(request):
    """Control Tower inbox (CEO / super admins only)."""
    if request.user.role not in {"ceo", "super_admin"} and not request.user.is_superuser:
        messages.warning(request, "Control Tower inbox is for the head office.")
        return redirect("school_admin_dashboard")
    return wa_inbox(request)


@login_required
@require_POST
def wa_reply(request, pk):
    user = request.user
    msg = get_object_or_404(WhatsAppInboundMessage, pk=pk)
    if (user.role == "admin" or is_group_head(user)) and msg.school_id != user.school_id:
        messages.error(request, "That message belongs to another school.")
        return redirect("module_communication:wa_inbox")
    if user.role in {"ceo", "super_admin"} and not user.is_superuser and not msg.escalated_to_tower:
        messages.error(request, "That message belongs to a school inbox.")
        return redirect("module_communication:wa_inbox")

    body = (request.POST.get("body") or "").strip()
    if body:
        sent_ok, sent_err = False, ""
        if wa_is_configured():
            try:
                phone = msg.sender_phone or getattr(msg.sender, "phone", "")
                if phone:
                    wa_send_text(phone, body)
                    sent_ok = True
            except Exception as exc:
                sent_err = str(exc)

        # Replies inside tower↔school-admin threads (rows whose sender_role is
        # 'tower') are stored as new thread rows so the other side sees them in
        # their WhatsApp inbox. Replies to portal/parent rows keep the original
        # in-app mirror behavior.
        from_tower = user.role in {"ceo", "super_admin"} or user.is_superuser
        if msg.sender_role == "tower":
            _wa_thread_append(request, school=msg.school, body=body, from_tower=from_tower)
            msg.mark_replied()
        else:
            _reply_in_conversation(msg, user, body)
            msg.mark_replied()

        if sent_ok:
            messages.success(request, "Reply delivered on WhatsApp.")
        elif wa_is_configured() and sent_err:
            messages.warning(request, f"Saved in-app, but WhatsApp send failed: {sent_err}")
        else:
            messages.info(request, "Reply saved in-app (WhatsApp Cloud API not connected).")
    return redirect("module_communication:wa_inbox")


def _reply_in_conversation(msg, admin_user, body):
    try:
        conv = Conversation.objects.filter(school=msg.school, title=f"WhatsApp — {msg.sender_name}").first()
        if conv:
            Message.objects.create(
                conversation=conv, sender=admin_user, content=body, message_type="text"
            )
    except Exception:  # pragma: no cover
        logger.exception("WhatsApp reply mirror failed")


# ── Tower ↔ school-admin threads (stored as WhatsApp rows) ─────────────────


@require_POST
def _wa_thread_append(request, *, school, body, from_tower):
    """Store one tower↔school-admin message as a WhatsAppInboundMessage row so
    it shows in the WhatsApp inbox threads with the usual timestamp and
    ✓ replied marker. Returns (row, mirrored_message)."""
    user = request.user
    if from_tower:
        sender_name = user.get_full_name() or user.username
        sender_role = "tower"
    else:
        sender_name = user.get_full_name() or user.username
        sender_role = "admin"

    msg = WhatsAppInboundMessage.objects.create(
        school=school,
        sender=user,
        sender_name=sender_name,
        sender_role=sender_role,
        sender_phone="",
        body=(body or "").strip()[:5000],
        # Tower-sent rows are readable by the school (not escalated);
        # admin-sent rows escalate to the Tower exactly like portal intake.
        delivered_to_role="admin" if from_tower else "tower",
        escalated_to_tower=not from_tower,
        is_read=False,
    )

    # Mirror into the regular conversation stream so both sides also see it in
    # the in-app chat (same as portal WhatsApp intake does).
    try:
        conv, _ = Conversation.objects.get_or_create(
            school=school,
            title=f"WhatsApp — {sender_name}",
            defaults={"created_by": user, "is_active": True},
        )
        ConversationMember.objects.get_or_create(conversation=conv, user=user)
        mirrored = Message.objects.create(
            conversation=conv,
            sender=user,
            content=(body or "").strip()[:5000],
            message_type="text",
        )
    except Exception:  # pragma: no cover
        logger.exception("WhatsApp thread mirror failed")
        mirrored = None

    if from_tower:
        # Ping the school's active admins.
        if school:
            from results.models import User as _U

            for admin in _U.objects.filter(school=school, role="admin", is_active=True):
                try:
                    Notification.objects.create(
                        school=school,
                        user=admin,
                        title="📲 WhatsApp message from Control Tower",
                        body=f"{sender_name}: {(body or '')[:120]}",
                        notification_type="info",
                        action_url="/modules/communication/whatsapp/inbox/",
                    )
                except Exception:  # pragma: no cover
                    pass
    else:
        # Notify every tower user.
        try:
            from results.models import User as _U

            tower_users = _U.objects.filter(
                db_models.Q(role__in=["ceo", "super_admin"]) | db_models.Q(is_superuser=True),
                is_active=True,
            )
            for tu in tower_users:
                try:
                    Notification.objects.create(
                        school=None,
                        user=tu,
                        title="📲 WhatsApp message from a school admin",
                        body=f"{getattr(school, 'name', 'A school')} — {sender_name}: {(body or '')[:120]}",
                        notification_type="info",
                        action_url="/modules/communication/whatsapp/inbox/",
                    )
                except Exception:  # pragma: no cover
                    pass
        except Exception:  # pragma: no cover
            pass
    return msg, mirrored


@login_required
@require_POST
def wa_mark_read(request):
    user = request.user
    if user.school and user.role not in ("super_admin", "ceo") and not user.is_superuser:
        admin_inbox(user.school).filter(is_read=False).update(is_read=True, status="read")
    elif user.role in {"super_admin", "ceo"} or user.is_superuser:
        tower_inbox().filter(is_read=False).update(is_read=True, status="read")
    return JsonResponse({"ok": True})


# ── Meta Cloud API webhook ───────────────────────────────────────────────────


@require_GET
def wa_webhook_verify(request):
    """Meta calls this once during webhook setup (hub.challenge handshake)."""
    _token, _phone_id, verify_token = wa_credentials()
    mode = request.GET.get("hub.mode", "")
    token = request.GET.get("hub.verify_token", "")
    challenge = request.GET.get("hub.challenge", "")
    if mode == "subscribe" and verify_token and token == verify_token:
        return HttpResponse(challenge or "ok", content_type="text/plain")
    return HttpResponse("forbidden", status=403)


_WEBHOOK_SIG_WARNED = False


def _webhook_signature_ok(request):
    """Verify Meta's X-Hub-Signature-256 (HMAC-SHA256 of the raw request
    body keyed with the Meta app secret).

    Enforcement activates once WHATSAPP_APP_SECRET is configured; without it
    the webhook keeps its legacy open behaviour (warning logged once) so the
    integration never breaks before the key is set.
    """
    secret = str(getattr(settings, "WHATSAPP_APP_SECRET", "") or "")
    if not secret:
        global _WEBHOOK_SIG_WARNED
        if not _WEBHOOK_SIG_WARNED:
            _WEBHOOK_SIG_WARNED = True
            logger.warning(
                "WHATSAPP_APP_SECRET is not set — the WhatsApp webhook "
                "accepts unsigned payloads. Set WHATSAPP_APP_SECRET to "
                "enforce Meta's X-Hub-Signature-256.")
        return True
    header = request.META.get("HTTP_X_HUB_SIGNATURE_256", "")
    if not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), request.body,
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(header[len("sha256="):], expected)


@csrf_exempt
@require_POST
def wa_webhook(request):
    """Inbound message callback from Meta."""
    if not _webhook_signature_ok(request):
        return JsonResponse({"ok": False, "error": "invalid signature"},
                            status=403)
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False}, status=400)

    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                phone_number_id = value.get("metadata", {}).get("phone_number_id", "")
                for m in value.get("messages", []):
                    if m.get("type") != "text":
                        continue
                    from_phone = m.get("from", "")
                    sender = resolve_sender_phone(from_phone)
                    route_message(
                        school=getattr(sender, "school", None),
                        sender=sender,
                        sender_name=""
                        if sender is None
                        else (sender.get_full_name() or sender.username),
                        sender_role="" if sender is None else sender.role,
                        sender_phone=from_phone,
                        body=m.get("text", {}).get("body", ""),
                        wa_message_id=m.get("id", ""),
                        wa_phone_number_id=phone_number_id,
                    )
    except Exception:  # pragma: no cover - always ACK Meta
        logger.exception("WhatsApp webhook processing failed")
    # Always 200 so Meta does not disable the subscription.
    return JsonResponse({"ok": True})


# ── Control Tower: compose to schools (stored threads + optional Cloud API) ──


@login_required
def wa_tower_compose(request):
    """Control Tower messaging desk: pick schools → message their admins.

    Messages are stored as WhatsApp threads (visible in both inboxes with the
    usual timestamps and ✓ markers). When the Cloud API is configured, the
    text is ALSO pushed to each school's receive number — best-effort, never
    blocking the in-app delivery.
    """
    user = request.user
    if not (user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin")):
        messages.warning(request, "The Control Tower messaging desk is for head office.")
        return redirect("module_communication:wa_inbox")

    from results.models import School, User as _U

    schools = School.objects.all().order_by("name")

    if request.method == "POST":
        body = (request.POST.get("body") or "").strip()
        ids = [v for v in request.POST.getlist("school_ids") if str(v).isdigit()]
        if not body:
            messages.error(request, "Write a message first.")
            return redirect("module_communication:wa_tower_compose")
        if not ids:
            messages.error(request, "Select at least one school.")
            return redirect("module_communication:wa_tower_compose")

        selected = schools.filter(pk__in=ids)
        from .whatsapp import wa_send_text as _send

        delivered, stored = 0, 0
        for school in selected:
            row, _ = _wa_thread_append(
                request, school=school, body=body, from_tower=True
            )
            stored += 1
            school_phone = (school.whatsapp_receive_number or school.phone or "").strip()
            if school_phone and wa_is_configured():
                try:
                    _send(school_phone, body)
                    delivered += 1
                except Exception:
                    logger.exception(
                        "Tower WhatsApp push to school %s failed", school.pk
                    )
        msg_bits = [f"Stored in {stored} school inbox{'' if stored == 1 else 'es'}."]
        if delivered:
            msg_bits.append(f"Pushed via WhatsApp Cloud API to {delivered} number(s).")
        if wa_is_configured() and delivered < stored:
            msg_bits.append("Some schools have no receive number — in-app only.")
        messages.success(request, " ".join(msg_bits))
        return redirect("module_communication:wa_tower_compose")

    # Directory: every school with its active admins for the picker.
    directory = []
    for s in schools:
        admins = list(
            _U.objects.filter(school=s, role="admin", is_active=True).order_by(
                "first_name", "username"
            )
        )
        directory.append({
            "school": s,
            "admins": admins,
            "number": s.whatsapp_receive_number or s.phone or "",
        })

    return render(
        request,
        "communication/wa_tower_compose.html",
        {
            "directory": directory,
            "wa_live": wa_is_configured(),
        },
    )
