"""Public marketing website views.

Everything here is anonymous-friendly and read-only except the two
submission endpoints (demo booking + testimonial), which are hardened
(rate limiting, honeypot, server-side validation) and never grant access
to the application itself.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from results.models import HelpReachoutSettings

from .forms import DemoRequestForm, TestimonialForm
from .models import (
    DemoRequest,
    FAQ,
    MediaAsset,
    SiteSection,
    Testimonial,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Anti-abuse tuning (server-side; the client mirrors these only for UX)
# ---------------------------------------------------------------------------
DEMO_RATE_LIMIT = 5          # max demo requests per IP per window
DEMO_RATE_WINDOW = 3600      # seconds (1 hour)
TESTIMONIAL_RATE_LIMIT = 3
TESTIMONIAL_RATE_WINDOW = 3600
MIN_FORM_SECONDS = 3         # reject instant bot submissions
DUPLICATE_WINDOW_HOURS = 24  # suppress duplicate requests in this window


def _client_ip(request: HttpRequest) -> str:
    # REMOTE_ADDR is already proxy-rewritten by CloudflareRealIPMiddleware.
    return request.META.get("REMOTE_ADDR", "") or ""


def _rate_limited(request: HttpRequest, key: str, limit: int, window: int) -> bool:
    """Simple per-IP fixed-window limiter backed by the Django cache."""
    ip = _client_ip(request) or "unknown"
    cache_key = f"website-rl:{key}:{ip}"
    hits = cache.get(cache_key, 0)
    if hits >= limit:
        return True
    cache.set(cache_key, hits + 1, window)
    return False


def _contact_context() -> dict:
    return {"contact": HelpReachoutSettings.load()}


# ---------------------------------------------------------------------------
# Public pages
# ---------------------------------------------------------------------------

def home(request: HttpRequest):
    """Public homepage. No login required; content comes from the CMS
    (SiteSection/FAQ/Testimonial) with safe defaults so the page always
    renders, even before staff publish anything."""
    # Keyed with underscores so templates can use {{ sections.home_hero }}
    # (Django template dot-lookup cannot resolve hyphens).
    sections = {
        s.key.replace("-", "_"): s
        for s in SiteSection.objects.filter(status="published")
    }
    faqs = FAQ.objects.filter(is_published=True)
    testimonials = Testimonial.objects.filter(status="approved")[:6]
    screenshots = MediaAsset.objects.filter(
        is_public=True, kind__in=("screenshot", "banner"),
    )[:8]
    ctx = {
        "sections": sections,
        "faqs": faqs,
        "testimonials": testimonials,
        "screenshots": screenshots,
        "announcement": SiteSection.published_text("announcement", ""),
        "seo_title": SiteSection.published_title(
            "seo-home",
            "EduData Hub — School management, results & curriculum intelligence",
        ),
        "seo_description": SiteSection.published_text(
            "seo-home-desc",
            "EduData Hub brings academic results, curriculum intelligence, "
            "fees & accounting, attendance, staff and analytics together for "
            "schools. Book a demo.",
        ),
        **_contact_context(),
    }
    return render(request, "website/home.html", context=ctx)


def tour(request: HttpRequest):
    """Product tour page built from curated screenshots (no real student data)."""
    screenshots = MediaAsset.objects.filter(is_public=True, kind="screenshot")
    ctx = {
        "screenshots": screenshots,
        "seo_title": "Product tour — EduData Hub",
        "seo_description": "A guided look at results, curriculum intelligence, "
                           "fees, attendance and analytics in EduData Hub.",
        **_contact_context(),
    }
    return render(request, "website/tour.html", context=ctx)


def privacy(request: HttpRequest):
    return render(request, "website/privacy.html", {
        "seo_title": "Privacy Policy — EduData Hub",
        **_contact_context(),
    })


def terms(request: HttpRequest):
    return render(request, "website/terms.html", {
        "seo_title": "Terms of Service — EduData Hub",
        **_contact_context(),
    })


# ---------------------------------------------------------------------------
# Demo booking (public write path — hardened)
# ---------------------------------------------------------------------------

@require_http_methods(["GET", "POST"])
def book_demo(request: HttpRequest):
    """Public demo-request form.

    Protection layers:
    * CSRF (middleware)  · honeypot field  · min-elapsed-time check
    * per-IP rate limit  · duplicate suppression (email+school, 24h)
    * full server-side validation (the client checks are UX only)
    """
    if request.method == "POST":
        if _rate_limited(request, "demo", DEMO_RATE_LIMIT, DEMO_RATE_WINDOW):
            messages.warning(
                request,
                "Too many requests from your connection. Please try again later.",
            )
            return render(request, "website/book_demo.html", {
                "form": DemoRequestForm(), **_contact_context(),
            })

        form = DemoRequestForm(request.POST)
        if form.is_valid():
            # Honeypot already handled by the form; now the time-trap:
            started = request.session.get("demo_form_started")
            elapsed = (
                (timezone.now().timestamp() - started) if started else None
            )
            is_bot = form.cleaned_data.get("website_url") or (
                elapsed is not None and elapsed < MIN_FORM_SECONDS
            )

            email = form.cleaned_data["work_email"]
            school = form.cleaned_data["school_name"]
            cutoff = timezone.now() - timedelta(hours=DUPLICATE_WINDOW_HOURS)
            duplicate = DemoRequest.objects.filter(
                work_email__iexact=email,
                school_name__iexact=school,
                created_at__gte=cutoff,
            ).exists()

            if is_bot:
                # Pretend success so bots learn nothing; nothing is stored.
                logger.info("Demo request dropped (bot heuristics) ip=%s",
                            _client_ip(request))
            elif duplicate:
                messages.info(
                    request,
                    "Thanks! We already received a request for this school in "
                    "the last 24 hours — our team will be in touch shortly.",
                )
            else:
                with transaction.atomic():
                    obj = form.save()
                obj.submitted_ip = _client_ip(request) or None
                obj.user_agent = (request.META.get("HTTP_USER_AGENT", "") or "")[:300]
                # Lead source for reporting: UTM campaign tags (kept when the
                # form posts back to its own URL) + the referring page.
                def _tag(name: str, limit: int) -> str:
                    value = (request.GET.get(name)
                             or request.POST.get(name) or "").strip()
                    return value[:limit]
                obj.utm_source = _tag("utm_source", 80)
                obj.utm_medium = _tag("utm_medium", 80)
                obj.utm_campaign = _tag("utm_campaign", 120)
                obj.referrer = (request.META.get("HTTP_REFERER", "") or "")[:500]
                obj.save(update_fields=[
                    "submitted_ip", "user_agent", "utm_source", "utm_medium",
                    "utm_campaign", "referrer",
                ])

                _notify_staff(obj)
                request.session.pop("demo_form_started", None)
                messages.success(
                    request,
                    "✅ Request received! Our team will contact you to confirm "
                    "a demo time. Your appointment is not confirmed until we "
                    "speak with you.",
                )
                return redirect("website:demo_thanks")
        # fall through re-render with errors
    else:
        form = DemoRequestForm()
        request.session["demo_form_started"] = timezone.now().timestamp()

    return render(request, "website/book_demo.html", {
        "form": form, **_contact_context(),
    })


def demo_thanks(request: HttpRequest):
    """Confirmation page after a successful submission (no sensitive data)."""
    return render(request, "website/demo_thanks.html", _contact_context())


def _notify_staff(request_obj: DemoRequest) -> None:
    """Queue an internal notification for Control Tower staff.

    Uses Django's configured email backend only when it is properly set up
    (non-console); otherwise the notification is simply logged, never
    silently pretending an email was sent.
    """
    backend = getattr(settings, "EMAIL_BACKEND", "")
    if "console" in backend:
        logger.info("Demo request #%s received (email backend is console — "
                    "no message sent).", request_obj.pk)
        return
    try:
        from django.core.mail import send_mail
        contact = HelpReachoutSettings.load()
        recipients = [
            addr for addr in (contact.support_email, contact.company_email) if addr
        ]
        if not recipients:
            logger.info("Demo request #%s received (no support email configured).",
                        request_obj.pk)
            return
        send_mail(
            subject=f"New demo request — {request_obj.school_name}",
            message=(
                f"{request_obj.full_name} ({request_obj.professional_role}) "
                f"from {request_obj.school_name} requested a "
                f"{request_obj.get_demo_format_display()} demo.\n"
                f"Email: {request_obj.work_email}\nPhone: {request_obj.phone}\n"
                f"Interests: {', '.join(request_obj.interest_labels())}\n"
                f"Open in Control Tower: {request_obj.get_absolute_url()}"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=recipients,
            fail_silently=True,
        )
    except Exception:  # noqa: BLE001 — notification must never break the flow
        logger.exception("Failed to email demo request #%s", request_obj.pk)


# ---------------------------------------------------------------------------
# Testimonials (public submission → always pending review)
# ---------------------------------------------------------------------------

@require_http_methods(["GET", "POST"])
def submit_testimonial(request: HttpRequest):
    if request.method == "POST":
        if _rate_limited(request, "testi", TESTIMONIAL_RATE_LIMIT,
                         TESTIMONIAL_RATE_WINDOW):
            messages.warning(request, "Too many submissions. Try again later.")
            return redirect("website:home")
        form = TestimonialForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.status = "pending"          # never auto-published
            obj.submitted_ip = _client_ip(request) or None
            obj.save()
            messages.success(
                request,
                "Thank you! Your testimonial will appear once our team "
                "reviews and approves it.",
            )
            return redirect("website:home")
    else:
        form = TestimonialForm()
    return render(request, "website/testimonial_form.html", {
        "form": form, **_contact_context(),
    })


# ---------------------------------------------------------------------------
# SEO files
# ---------------------------------------------------------------------------

def robots_txt(request: HttpRequest):
    """Allow indexing of public marketing pages; block everything private."""
    base = request.build_absolute_uri("/")
    lines = [
        "User-agent: *",
        "Allow: /$",
        "Allow: /tour/",
        "Allow: /book-demo/",
        "Allow: /privacy/",
        "Allow: /terms/",
        "Disallow: /login/",
        "Disallow: /logout/",
        "Disallow: /dashboard/",
        "Disallow: /modules/",
        "Disallow: /admin/",
        "Disallow: /control-tower/",
        "Disallow: /ct/",
        "Disallow: /media/",
        "Disallow: /portal/",
        f"Sitemap: {base}sitemap.xml",
    ]
    return HttpResponse("\n".join(lines), content_type="text/plain")


def sitemap_xml(request: HttpRequest):
    """Lightweight sitemap for the static public pages."""
    now = timezone.now().strftime("%Y-%m-%d")
    urls = [
        ("", "1.0"), ("/tour/", "0.8"), ("/book-demo/", "0.9"),
        ("/privacy/", "0.3"), ("/terms/", "0.3"),
    ]
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, priority in urls:
        loc = request.build_absolute_uri(path)
        parts.append(
            f"  <url><loc>{loc}</loc><lastmod>{now}</lastmod>"
            f"<priority>{priority}</priority></url>"
        )
    parts.append("</urlset>")
    return HttpResponse("\n".join(parts), content_type="application/xml")
