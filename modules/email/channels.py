"""Unified communication channel router.

`CommunicationChannel` interface with send/preview/log. Implementations wrap
the existing chat internals, SMS services, and the new email services —
none of them are modified by this module. The router picks channels based on
the user action (tab, checkbox, event).
"""
import logging

logger = logging.getLogger(__name__)


class CommunicationChannel:
    """Interface: send(), preview(), log()."""

    name = "base"

    def send(self, **kwargs):
        raise NotImplementedError

    def preview(self, **kwargs):
        raise NotImplementedError

    def log(self, **kwargs):
        raise NotImplementedError


class ChatChannel(CommunicationChannel):
    """Wraps the EXISTING in-app chat. Internals untouched — this only
    forwards calls to the existing Message model workflow."""

    name = "chat"

    def send(self, conversation, sender, content, attachment=None):
        from modules.communication.models import Message

        msg = Message.objects.create(
            conversation=conversation, sender=sender, content=content,
            message_type="text",
        )
        if attachment:
            from modules.communication.models import MessageAttachment
            MessageAttachment.objects.create(
                message=msg, file=attachment, filename=attachment.name,
                file_size=attachment.size,
            )
        return msg

    def preview(self, content, **kwargs):
        return {"channel": self.name, "content": content}

    def log(self, message):
        return {"id": message.pk, "channel": self.name, "status": "saved"}


class SmsChannel(CommunicationChannel):
    """Wraps the EXISTING SMS services (no changes to that module)."""

    name = "sms"

    def send(self, *, school, sender, recipients, message, source="channel_router"):
        from modules.sms import services as sms_services

        return sms_services.enqueue_bulk(
            school=school, sender=sender, recipients=recipients,
            message=message, source=source,
        )

    def preview(self, message, **kwargs):
        return {"channel": self.name, "message": message}

    def log(self, sms_log):
        return {"id": sms_log.pk, "channel": self.name, "status": sms_log.status}


class EmailChannel(CommunicationChannel):
    """New email channel — delegates to email services (queue + outbox)."""

    name = "email"

    def send(self, *, school, sender, to_email, to_name="", subject, body,
             is_html=False, source="compose", idempotency_key=None,
             related_object_id="", attachments=None, scheduled_for=None):
        from . import services

        return services.enqueue_email(
            school=school, sender=sender, to_email=to_email, to_name=to_name,
            subject=subject, body=body, is_html=is_html, source=source,
            idempotency_key=idempotency_key,
            related_object_id=related_object_id,
            attachments=attachments, scheduled_for=scheduled_for,
        )

    def preview(self, subject, body, **kwargs):
        return {"channel": self.name, "subject": subject, "body": body}

    def log(self, email_log):
        return {"id": email_log.pk, "channel": self.name, "status": email_log.status}


# Registry — the router picks channels by name
CHANNELS = {
    ChatChannel.name: ChatChannel(),
    SmsChannel.name: SmsChannel(),
    EmailChannel.name: EmailChannel(),
}


def get_channel(name):
    return CHANNELS.get(name)


def email_available_for(school=None):
    """Feature-flag check: global flag AND (no school OR school enabled)."""
    from .models import EmailSettings

    settings_row = EmailSettings.get_solo()
    if not settings_row.is_active:
        return False
    if school is not None:
        from .models import SchoolEmailSettings
        return SchoolEmailSettings.for_school(school).email_enabled
    return True
