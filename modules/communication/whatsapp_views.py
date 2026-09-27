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
import json
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from results.models import User

from .models import Conversation, ConversationMember, Message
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
    if user.role not in {"admin", "super_admin", "ceo"} and not user.is_superuser:
        messages.warning(request, "WhatsApp inbox is for school admins.")
        return redirect("school_admin_dashboard")

    if user.role == "admin" and user.school:
        rows = admin_inbox(user.school)
        is_tower = False
    else:
        rows = tower_inbox()
        is_tower = True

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
    if user.role == "admin" and msg.school_id != user.school_id:
        messages.error(request, "That message belongs to another school.")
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


@login_required
@require_POST
def wa_mark_read(request):
    user = request.user
    if user.role == "admin" and user.school:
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


@csrf_exempt
@require_POST
def wa_webhook(request):
    """Inbound message callback from Meta."""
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
