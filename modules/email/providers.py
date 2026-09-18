"""Email provider abstraction (Strategy pattern).

`send_email()` dispatches to the configured provider. SMTP works with any
relay (Mailgun, SES, SendGrid, Postmark, school's own server). Failures raise
EmailProviderError; callers (services layer) catch and log — never propagate
to chat/SMS/payment workflows.
"""
import logging
import smtplib
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate, make_msgid

import requests
from django.core.files.base import File

logger = logging.getLogger(__name__)


class EmailProviderError(Exception):
    """Provider-level failure (connection, auth, rejection)."""


def _attachments(multipart_msg, email_log):
    for att in email_log.attachments.all():
        try:
            with open(att.file.path, "rb") as fh:
                part = MIMEApplication(fh.read())
            part.add_header("Content-Disposition", "attachment", filename=att.filename)
            multipart_msg.attach(part)
        except Exception:
            logger.exception("Could not attach %s to email %s", att.filename, email_log.pk)


def send_via_smtp(settings_obj, email_log):
    """Send through SMTP. Works with any provider's relay."""
    msg = MIMEMultipart()
    msg["From"] = f"{settings_obj.default_from_name} <{settings_obj.default_from_email}>"
    msg["To"] = email_log.to_email
    msg["Subject"] = email_log.subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid()

    body_type = "html" if email_log.is_html else "plain"
    msg.attach(MIMEText(email_log.body, body_type, "utf-8"))
    _attachments(msg, email_log)

    try:
        with smtplib.SMTP(settings_obj.smtp_host, settings_obj.smtp_port, timeout=20) as server:
            if settings_obj.smtp_use_tls:
                server.starttls()
            server.login(settings_obj.smtp_username, settings_obj.smtp_password)
            server.sendmail(settings_obj.default_from_email, [email_log.to_email], msg.as_string())
    except Exception as exc:
        raise EmailProviderError(f"SMTP send failed: {exc}") from exc
    return "smtp"


def send_via_mailgun_api(settings_obj, email_log):
    """Send through the Mailgun messages API."""
    try:
        data = {
            "from": f"{settings_obj.default_from_name} <{settings_obj.default_from_email}>",
            "to": email_log.to_email,
            "subject": email_log.subject,
        }
        if email_log.is_html:
            data["html"] = email_log.body
            data["text"] = email_log.body
        else:
            data["text"] = email_log.body

        files = []
        for att in email_log.attachments.all():
            try:
                files.append(("attachment", (att.filename, open(att.file.path, "rb"))))
            except Exception:
                logger.exception("Could not attach %s to email %s", att.filename, email_log.pk)

        response = requests.post(
            f"https://api.mailgun.net/v3/{settings_obj.mailgun_domain}/messages",
            auth=("api", settings_obj.mailgun_api_key),
            data=data,
            files=files or None,
            timeout=20,
        )
        for _, fh in files:
            try:
                fh[1].close()
            except Exception:
                pass
        response.raise_for_status()
        message_id = response.json().get("id", "")
    except Exception as exc:
        raise EmailProviderError(f"Mailgun API send failed: {exc}") from exc
    return f"mailgun:{message_id}"


PROVIDERS = {
    "smtp": send_via_smtp,
    "mailgun_api": send_via_mailgun_api,
}


def send_email(provider_name, settings_obj, email_log):
    """Route to the configured provider. Raises EmailProviderError on failure."""
    handler = PROVIDERS.get(provider_name)
    if not handler:
        raise EmailProviderError(f"Unknown email provider: {provider_name}")
    return handler(settings_obj, email_log)
