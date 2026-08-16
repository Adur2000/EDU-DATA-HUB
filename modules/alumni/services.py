"""Shared business logic for the alumni & fundraising module."""
import logging
import os

from django.core.mail import send_mail
from django.utils import timezone

from results.models import Notification

logger = logging.getLogger(__name__)


def notify(request_user, school, message):
    try:
        Notification.objects.create(
            actor=request_user if request_user and request_user.is_authenticated else None,
            school=school,
            message=message,
        )
    except Exception:
        pass


# =========================================================
# MENTOR MATCHING
# =========================================================
def match_mentors(mentee, program=None, career_interest=""):
    """Return a ranked list of eligible mentors for a student.

    Simple, deterministic scoring: alumni in the same career category score
    highest, then those with a LinkedIn profile, then alumni with the most
    mentoring capacity (fewest active matches). The school admin reviews and
    confirms the final match.
    """
    from .models import Alumni, MentorMenteeMatch, MentorshipProgram

    interest = (career_interest or "").strip().lower()
    program_career = program.career_category if program else ""
    qs = Alumni.objects.filter(
        school=mentee.school,
        verification_status__in=["student_id", "teacher", "admin"],
    )
    if program:
        qs = qs.filter(careers__industry=program_career)
    candidates = list(qs.distinct()[:60])

    def score(a):
        s = 0
        if interest and interest in (a.bio or "").lower():
            s += 3
        if a.careers.filter(industry=program_career).exists():
            s += 5
        if a.linkedin:
            s += 1
        active = MentorMenteeMatch.objects.filter(mentor=a, status="active").count()
        s -= active  # prefer mentors with spare capacity
        return s

    candidates.sort(key=score, reverse=True)
    return candidates[:10]


# =========================================================
# DONATIONS & PLEDGES
# =========================================================
def issue_receipt_number(donation):
    """Generate a stable, human-readable receipt number."""
    year = donation.date.year
    count = type(donation).objects.filter(receipt_number__startswith=f"ALM-{year}").count()
    return f"ALM-{year}-{count + 1:05d}"


def _send_thank_you(donation):
    """Email an automated thank-you (and attach receipt reference)."""
    recipient = (donation.alumni.email if donation.alumni else "") or donation.donor_email
    if not recipient:
        return
    school_name = donation.school.name or "Our School"
    try:
        send_mail(
            subject=f"Thank you for your gift — {school_name}",
            message=(
                f"Dear {donation.donor_name or (donation.alumni.name if donation.alumni else 'Friend')},\n\n"
                f"Thank you for your generous donation of KES {donation.amount} to "
                f"{donation.campaign.title if donation.campaign else school_name}.\n"
                f"Receipt number: {donation.receipt_number}\n\n"
                f"Your support makes a real difference to our students. Asante sana!\n"
                f"— {school_name} Alumni Office"
            ),
            from_email=None,  # uses DEFAULT_FROM_EMAIL
            recipient_list=[recipient],
            fail_silently=True,
        )
        donation.thank_you_sent = True
        donation.save(update_fields=["thank_you_sent"])
    except Exception as exc:  # pragma: no cover
        logger.warning("Thank-you email failed: %s", exc)


def record_donation(donation):
    """Finalize a donation: assign receipt, mark paid, recognize donor, thank."""
    if donation.status != "paid":
        return
    if not donation.receipt_number:
        donation.receipt_number = issue_receipt_number(donation)
        donation.save(update_fields=["receipt_number"])
    # Donor recognition tiers
    from .models import DonorRecognition
    total = (donation.alumni.donations_total if donation.alumni else donation.amount) or donation.amount
    level = "bronze"
    if total >= 500_000:
        level = "legacy"
    elif total >= 200_000:
        level = "platinum"
    elif total >= 100_000:
        level = "gold"
    elif total >= 25_000:
        level = "silver"
    donor_name = donation.donor_name or (donation.alumni.name if donation.alumni else "Anonymous")
    if donation.alumni or donation.donor_email:
        DonorRecognition.objects.update_or_create(
            school=donation.school, name=donor_name,
            defaults={"level": level, "total_donated": total, "recognition_year": donation.date.year},
        )
    _send_thank_you(donation)
    notify(None, donation.school,
           f"🎉 New donation of KES {donation.amount} to "
           f"{donation.campaign.title if donation.campaign else 'the general fund'}.")


# =========================================================
# M-PESA — Safaricom Daraja (Lipa na M-Pesa Online / STK Push)
# =========================================================
import base64
import time

import requests

MPESA_BASES = {
    "sandbox": "https://sandbox.safaricom.co.ke",
    "production": "https://api.safaricom.co.ke",
}
_token_cache = {"token": None, "expires_at": 0}


def _mpesa_env():
    return os.environ.get("MPESA_ENV", "sandbox").lower()


def _mpesa_base():
    return MPESA_BASES.get(_mpesa_env(), MPESA_BASES["sandbox"])


def _mpesa_shortcode():
    return os.environ.get("MPESA_BUSINESS_SHORT_CODE") or os.environ.get("MPESA_LIPA_NA_MPESA_SHORT_CODE") or ""


def _normalize_phone(phone):
    phone = (phone or "").strip().replace(" ", "").replace("-", "")
    if phone.startswith("+"):
        phone = phone[1:]
    if phone.startswith("0"):
        phone = "254" + phone[1:]
    return phone


def _daraja_token():
    """OAuth client-credentials token, cached and refreshed ~5 min early."""
    now = time.time()
    if _token_cache["token"] and now < _token_cache["expires_at"]:
        return _token_cache["token"]
    consumer_key = os.environ.get("MPESA_CONSUMER_KEY")
    consumer_secret = os.environ.get("MPESA_CONSUMER_SECRET")
    if not (consumer_key and consumer_secret):
        return None
    creds = base64.b64encode(f"{consumer_key}:{consumer_secret}".encode()).decode()
    resp = requests.get(
        f"{_mpesa_base()}/oauth/v1/generate?grant_type=client_credentials",
        headers={"Authorization": f"Basic {creds}"},
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()
    _token_cache["token"] = data.get("access_token")
    _token_cache["expires_at"] = now + max(0, int(data.get("expires_in", 3600)) - 300)
    return _token_cache["token"]


def _stk_password(shortcode):
    ts = timezone.now().strftime("%Y%m%d%H%M%S")
    raw = f"{shortcode}{os.environ.get('MPESA_PASSKEY', '')}{ts}"
    return base64.b64encode(raw.encode()).decode(), ts


def process_mpesa_stk_push(donation, callback_url=""):
    """Initiate a real Lipa na M-Pesa STK push to the donor's phone.

    Requires MPESA_CONSUMER_KEY, MPESA_CONSUMER_SECRET, MPESA_BUSINESS_SHORT_CODE
    (or MPESA_LIPA_NA_MPESA_SHORT_CODE) and MPESA_PASSKEY; MPESA_ENV controls the
    endpoint (sandbox default, production for live money). Without keys the
    donation stays 'pending' for manual confirmation against the paybill.
    Returns a (success: bool, message: str) tuple.
    """
    shortcode = _mpesa_shortcode()
    if not (os.environ.get("MPESA_CONSUMER_KEY") and os.environ.get("MPESA_CONSUMER_SECRET")
            and shortcode and os.environ.get("MPESA_PASSKEY")):
        return False, "M-Pesa credentials not configured — donation recorded as pending."

    phone = _normalize_phone(donation.phone or (donation.alumni.phone if donation.alumni else ""))
    if len(phone) != 12 or not phone.startswith("254"):
        return False, "A valid M-Pesa phone number is required for the STK push — donation recorded as pending."
    if float(donation.amount) < 1:
        return False, "M-Pesa requires a minimum amount of KES 1 — donation recorded as pending."

    try:
        token = _daraja_token()
        if not token:
            return False, "Could not authenticate with Daraja — donation recorded as pending."
        password, timestamp = _stk_password(shortcode)
        amount = int(round(float(donation.amount)))
        payload = {
            "BusinessShortCode": shortcode,
            "Password": password,
            "Timestamp": timestamp,
            "TransactionType": "CustomerPayBillOnline",
            "Amount": str(amount),
            "PartyA": phone,
            "PartyB": shortcode,
            "PhoneNumber": phone,
            "CallBackURL": callback_url or f"{_mpesa_base()}/callback",
            "AccountReference": donation.receipt_number or f"DON-{donation.id}",
            "TransactionDesc": (donation.campaign.title if donation.campaign else "School donation")[:13],
        }
        resp = requests.post(
            f"{_mpesa_base()}/mpesa/stkpush/v1/processrequest",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        if data.get("ResponseCode") == "0":
            donation.checkout_request_id = data.get("CheckoutRequestID", "")
            donation.merchant_request_id = data.get("MerchantRequestID", "")
            donation.save(update_fields=["checkout_request_id", "merchant_request_id"])
            return True, "STK push sent — the donor must enter their M-Pesa PIN on their phone, then confirm the payment below."
        return False, f"M-Pesa rejected the request ({data.get('ResponseDescription', 'unknown error')}) — donation recorded as pending."
    except Exception as exc:  # pragma: no cover
        logger.warning("M-Pesa STK push failed: %s", exc)
        return False, "M-Pesa STK push failed — donation recorded as pending."


def query_stk_status(donation):
    """Poll Daraja for the STK push result and auto-confirm paid donations."""
    if not donation.checkout_request_id:
        return False, "This donation has no active STK push to check."
    try:
        token = _daraja_token()
        if not token:
            return False, "Could not authenticate with Daraja."
        password, timestamp = _stk_password(_mpesa_shortcode())
        resp = requests.post(
            f"{_mpesa_base()}/mpesa/stkpushquery/v1/query",
            json={
                "BusinessShortCode": _mpesa_shortcode(),
                "Password": password,
                "Timestamp": timestamp,
                "CheckoutRequestID": donation.checkout_request_id,
            },
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        code = str(data.get("ResultCode", ""))
        if code == "0":
            donation.transaction_code = f"STK-{donation.checkout_request_id[:14]}"
            donation.status = "paid"
            donation.save()
            record_donation(donation)
            return True, f"Payment confirmed! Receipt {donation.receipt_number} issued."
        if code in ("1032", "1037", "1031"):
            return False, f"M-Pesa: {data.get('ResultDesc', 'payment not completed')} — the donor can try again."
        return False, data.get("ResultDesc", f"M-Pesa returned code {code}.")
    except Exception as exc:  # pragma: no cover
        logger.warning("M-Pesa status query failed: %s", exc)
        return False, "Could not check the payment status with M-Pesa — try again shortly."


def handle_stk_callback(payload):
    """Process the Daraja STK callback and mark the donation paid on success.

    Returns (donation or None, mpesa_receipt_number).
    """
    try:
        from .models import Donation
        cb = (payload.get("Body") or {}).get("stkCallback") or {}
        checkout_id = cb.get("CheckoutRequestID", "")
        if not checkout_id:
            return None, ""
        donation = Donation.objects.filter(checkout_request_id=checkout_id).first()
        if not donation or donation.status == "paid":
            return donation, ""
        if cb.get("ResultCode") == 0:
            receipt = ""
            for item in (cb.get("CallbackMetadata") or {}).get("Item") or []:
                if item.get("Name") == "MpesaReceiptNumber":
                    receipt = item.get("Value", "")
            donation.transaction_code = receipt
            donation.status = "paid"
            donation.save()
            record_donation(donation)
            return donation, receipt
    except Exception as exc:  # pragma: no cover
        logger.warning("M-Pesa callback handling failed: %s", exc)
    return None, ""


# =========================================================
# NEWSLETTERS
# =========================================================
def send_newsletter(newsletter, request_user=None):
    """Email a newsletter to all opted-in alumni for the school."""
    from .models import Alumni, NewsletterRecipient

    recipients = Alumni.objects.filter(
        school=newsletter.school, newsletter_opt_in=True,
    ).exclude(email="")
    created = 0
    for alumni in recipients:
        NewsletterRecipient.objects.get_or_create(newsletter=newsletter, alumni=alumni)
        created += 1
    newsletter.sent_at = timezone.now()
    newsletter.save(update_fields=["sent_at"])

    # Send the emails (console backend in dev, real delivery via Resend in prod)
    for recipient in NewsletterRecipient.objects.filter(newsletter=newsletter, sent=False):
        email = recipient.alumni.email
        if not email:
            continue
        try:
            send_mail(
                subject=newsletter.subject,
                message=newsletter.body,
                from_email=None,
                recipient_list=[email],
                fail_silently=True,
            )
            recipient.sent = True
            recipient.save(update_fields=["sent"])
        except Exception as exc:  # pragma: no cover
            logger.warning("Newsletter email to %s failed: %s", email, exc)
    if request_user:
        notify(request_user, newsletter.school,
               f"📬 Newsletter '{newsletter.title}' sent to {created} alumni.")
    return created
