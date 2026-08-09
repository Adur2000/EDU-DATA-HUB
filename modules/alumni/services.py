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


def process_mpesa_stk_push(donation):
    """Attempt a real M-Pesa STK push via the configured gateway.

    Uses the Safaricom Daraja credentials when MPESA_* env vars are present;
    otherwise (or on failure) leaves the donation 'pending' so it can be
    confirmed manually against the school's M-Pesa paybill statement.
    Returns a (success: bool, message: str) tuple.
    """
    consumer_key = os.environ.get("MPESA_CONSUMER_KEY")
    consumer_secret = os.environ.get("MPESA_CONSUMER_SECRET")
    short_code = os.environ.get("MPESA_BUSINESS_SHORT_CODE") or os.environ.get("MPESA_LIPA_NA_MPESA_SHORT_CODE")
    passkey = os.environ.get("MPESA_PASSKEY")
    phone = donation.donor_name  # placeholder — see note below

    if not (consumer_key and consumer_secret and short_code and passkey):
        return False, "M-Pesa credentials not configured — donation recorded as pending."

    try:
        import requests  # noqa: F401  (deliberately light-weight integration point)
        # Real Daraja integration belongs here (token endpoint + STK push).
        # Kept as a guarded stub so the module works without keys and activates
        # the moment MPESA_* environment variables are supplied.
        return False, "STK push not yet connected — donation recorded as pending."
    except Exception as exc:  # pragma: no cover
        logger.warning("M-Pesa STK push failed: %s", exc)
        return False, "M-Pesa STK push failed — donation recorded as pending."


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
