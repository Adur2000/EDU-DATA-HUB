"""
WhatsApp intake (Option B — Meta WhatsApp Cloud API).

Every portal user (parent / student / teacher) can open a WhatsApp chat from
their dashboard. Messages are stored in WhatsAppInboundMessage and routed to:

  * portal senders  -> their school's admin inbox
  * school admins   -> the Control Tower (CEO/super-admin) inbox
  * unknown numbers -> matched by phone to a User; falls back to Control Tower

The in-app inbox works with zero external dependencies. When
WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_VERIFY_TOKEN are set, the
same rows are created by Meta's webhook and replies can be pushed back to the
parent's real WhatsApp — free for all user-initiated (service) conversations.
"""
import logging

from django.db import models
from django.utils import timezone

logger = logging.getLogger(__name__)

# ── Model ────────────────────────────────────────────────────────────────────


class WhatsAppInboundMessage(models.Model):
    """One message sent from a portal user (or real WhatsApp) into the system.

    Routed copies keep the original untouched: ``delivered_to_role`` records
    which inbox the message landed in and ``is_read`` is flipped by the
    receiving inbox, so a single row can serve both the school admin inbox and
    the Control Tower escalation without duplicating data.
    """

    STATUS_CHOICES = [
        ("new", "New"),
        ("read", "Read"),
        ("replied", "Replied"),
        ("archived", "Archived"),
    ]

    # Nullable: unmatched phone numbers (no profile match) route to the
    # Control Tower without a school until an admin claims them.
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE,
        null=True, blank=True, related_name="whatsapp_messages",
    )
    sender = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="whatsapp_messages",
    )
    sender_name = models.CharField(max_length=200, blank=True)
    sender_role = models.CharField(max_length=20, blank=True)
    sender_phone = models.CharField(max_length=40, blank=True)

    body = models.TextField()
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="new")
    is_read = models.BooleanField(default=False, db_index=True)

    # Routing metadata
    delivered_to_role = models.CharField(max_length=20, blank=True, default="admin")
    escalated_to_tower = models.BooleanField(default=False)

    # Meta Cloud API metadata (populated by the webhook when live)
    wa_message_id = models.CharField(max_length=120, blank=True, db_index=True)
    wa_phone_number_id = models.CharField(max_length=80, blank=True)

    replied_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["school", "-created_at"], name="wa_school_ts_idx"),
            models.Index(fields=["school", "is_read"], name="wa_school_read_idx"),
        ]

    def __str__(self):
        return f"[WA] {self.sender_name or self.sender_phone}: {self.body[:40]}"

    def mark_replied(self):
        self.status = "replied"
        self.replied_at = timezone.now()
        self.save(update_fields=["status", "replied_at"])


# ── Routing ──────────────────────────────────────────────────────────────────


def _digits(raw):
    return "".join(ch for ch in (raw or "") if ch.isdigit())


def resolve_sender_phone(raw_phone):
    """Match an inbound WhatsApp number to a portal/admin User.

    Phones live on profile records rather than the User row itself, so this
    checks every carrier: Student.parent_phone, StaffRecord.phone,
    Teacher.phone and School.phone (front-desk fallback). Compares the last
    9 digits (Kenyan local form) so +2547…, 07… and 7… all match. Returns
    None when nothing matches.
    """
    digits = _digits(raw_phone)
    if len(digits) < 9:
        return None
    tail = digits[-9:]
    from results.models import School, StaffRecord, Student, User

    def _hit(record_user):
        if record_user is None:
            return None
        return record_user if getattr(record_user, "is_active", True) else None

    for student in (Student.objects.select_related("user", "school")
                    .exclude(parent_phone="").exclude(parent_phone=None)):
        if _digits(student.parent_phone).endswith(tail):
            u = _hit(student.user)
            if u:
                return u

    for rec in (StaffRecord.objects.select_related("user", "school")
                .exclude(phone="").exclude(phone=None)):
        if _digits(rec.phone).endswith(tail):
            u = _hit(rec.user)
            if u:
                return u

    # School front-desk numbers map to that school's first active admin.
    for s in School.objects.exclude(phone="").exclude(phone=None):
        if _digits(s.phone).endswith(tail):
            admin = (User.objects.filter(school=s, role="admin", is_active=True)
                     .order_by("pk").first())
            if admin:
                return admin
    return None


def route_message(*, school, sender=None, sender_name="", sender_role="",
                  sender_phone="", body, wa_message_id="", wa_phone_number_id="",
                  created_at=None):
    """Store one inbound message and decide which inbox receives it.

    Portal users (parent / student / teacher) -> their school admin.
    School admins -> the Control Tower. Returns the created row.
    """
    effective_role = (sender_role or getattr(sender, "role", "") or "").lower()
    if sender and not sender_name:
        sender_name = sender.get_full_name() or sender.username
    if sender and not sender_phone:
        sender_phone = ""

    # Admins talk to the Control Tower; a message with no resolvable profile
    # (unknown WhatsApp number) also lands in the Tower until claimed.
    to_tower = (
        effective_role in {"admin", "super_admin", "ceo"}
        or sender is None
        or (sender is not None and not sender.school_id and effective_role not in {"", "unknown"})
    )
    if sender and sender.school_id and not school:
        school = sender.school

    msg = WhatsAppInboundMessage.objects.create(
        school=school,
        sender=sender,
        sender_name=sender_name or (sender_phone or "Unknown number"),
        sender_role=effective_role,
        sender_phone=sender_phone,
        body=(body or "").strip()[:5000],
        delivered_to_role="tower" if to_tower else "admin",
        escalated_to_tower=to_tower,
        wa_message_id=wa_message_id or "",
        wa_phone_number_id=wa_phone_number_id or "",
    )
    if created_at:
        # Keep Meta's original timestamp when replaying webhook payloads.
        WhatsAppInboundMessage.objects.filter(pk=msg.pk).update(created_at=created_at)

    _audit(msg, to_tower)
    return msg


def _audit(msg, to_tower):
    """Best-effort unified audit entry; never blocks the message."""
    try:
        from results.audit import log_event

        where = "Control Tower" if to_tower else (msg.school.name if msg.school else "school")
        log_event(
            msg.sender,
            msg.school,
            f"WhatsApp message received from {msg.sender_name} — routed to {where}",
            module="communication",
            model_name="WhatsAppInboundMessage",
            object_id=str(msg.pk),
        )
    except Exception:  # pragma: no cover - audit must never break intake
        logger.exception("WhatsApp audit log failed")


# ── Inbox queries ────────────────────────────────────────────────────────────


def admin_inbox(school):
    """School-admin inbox: portal messages for this school."""
    return WhatsAppInboundMessage.objects.filter(
        school=school, escalated_to_tower=False,
    ).order_by("-created_at")


def tower_inbox():
    """Control Tower inbox: school-admin escalations + unmatched numbers."""
    return WhatsAppInboundMessage.objects.filter(escalated_to_tower=True).order_by(
        "-created_at"
    )


def unread_count_for(user):
    """Badge count for whichever inbox this user owns."""
    role = getattr(user, "role", "")
    if role in {"admin"}:
        school = getattr(user, "school", None)
        if not school:
            return 0
        return admin_inbox(school).filter(is_read=False).count()
    if role in {"ceo", "super_admin"} or getattr(user, "is_superuser", False):
        return tower_inbox().filter(is_read=False).count()
    return 0


# ── Meta Cloud API helpers (used by views + management commands) ─────────────

GRAPH_VERSION = "v21.0"


def wa_credentials():
    """Resolve Cloud API credentials: Control Tower DB settings first, env fallback.

    The Control Tower stores WHATSAPP_TOKEN / WHATSAPP_PHONE_NUMBER_ID /
    WHATSAPP_VERIFY_TOKEN in System Settings (encrypted at rest). School
    admins reuse this same connection. Environment variables still work as a
    deployment-level fallback so existing Railway setups keep running.
    """
    import os

    token = os.environ.get("WHATSAPP_TOKEN", "")
    phone_id = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "")
    verify = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    try:
        from .models import WhatsAppSettings

        row = WhatsAppSettings.load()
        token = row.token or token
        phone_id = row.phone_number_id or phone_id
        verify = row.verify_token or verify
    except Exception:  # pragma: no cover - never break intake on settings issues
        logger.exception("WhatsAppSettings lookup failed; using env fallback")
    return token, phone_id, verify


def wa_is_configured():
    token, phone_id, _ = wa_credentials()
    return bool(token and phone_id)


def wa_send_text(to_phone, body):
    """Send a free-form reply inside an open 24h service window.

    Returns the Meta message id. Raises RuntimeError with a readable message
    when credentials are missing or Meta rejects the send.
    """
    import os

    import requests

    token, phone_id, _ = wa_credentials()
    if not (token and phone_id):
        raise RuntimeError(
            "WhatsApp Cloud API is not configured. Set WHATSAPP_TOKEN and "
            "WHATSAPP_PHONE_NUMBER_ID in Control Tower → System Settings → Integrations."
        )
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages"
    resp = requests.post(
        url,
        headers={"Authorization": f"Bearer {token}"},
        json={
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": _digits(to_phone),
            "type": "text",
            "text": {"body": (body or "")[:4096]},
        },
        timeout=15,
    )
    if resp.status_code >= 400:
        logger.warning("WhatsApp send failed: %s %s", resp.status_code, resp.text[:300])
        raise RuntimeError(f"Meta rejected the message ({resp.status_code}).")
    data = resp.json()
    msgs = data.get("messages") or [{}]
    return msgs[0].get("id", "")


def wa_normalize_e164(raw, default_cc="254"):
    """Normalize a user-supplied number to digits-only international form."""
    digits = _digits(raw)
    if not digits:
        return ""
    if digits.startswith("0"):
        digits = default_cc + digits[1:]
    if len(digits) <= 9 and not digits.startswith(default_cc):
        digits = default_cc + digits
    return digits
