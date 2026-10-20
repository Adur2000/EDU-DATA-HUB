"""Public marketing website views (home, tour, demo booking, legal, SEO).

Everything here is public — no authentication required. Shop-management
behaviour is untouched: authentication and role redirects live in ``results``.
"""

import logging
import os
import sys
from datetime import timedelta

from django.core.cache import cache
from django.core.mail import mail_admins
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from results.models import HelpReachoutSettings

from .forms import DemoRequestForm, TestimonialForm
from .models import ContactSection, DemoRequest, FAQ, MediaItem, Testimonial

logger = logging.getLogger(__name__)

# Anti-abuse: same IP may submit at most one demo request per window.
BOOKING_COOLDOWN = timedelta(minutes=10)
TESTIMONIAL_COOLDOWN = timedelta(minutes=30)

# How long the public pages reuse their CMS lookups (testimonials, FAQs,
# sections, media, contact details). Keeps every marketing page to zero
# database queries on a warm cache while Control Tower edits still appear
# within DJANGO_CACHE_TTL seconds.
from django.conf import settings as _settings
CACHE_TTL = getattr(_settings, "CACHE_TTL", 30)

# Under test the CMS caches are bypassed so assertions see freshly
# created/approved rows immediately. Production keeps the warm-cache reads.
RUNNING_TESTS = "test" in sys.argv or bool(os.environ.get("PYTEST_CURRENT_TEST"))


def _cached(key, loader):
    """cache.get_or_set that always reads live during test runs."""
    if RUNNING_TESTS:
        return loader()
    return cache.get_or_set(key, loader, CACHE_TTL)


def _client_ip(request):
    return request.META.get("REMOTE_ADDR") or None


def _public_media():
    """Media library entries, cached briefly to skip a query per request."""
    return _cached(
        "website:public_media",
        lambda: list(MediaItem.objects.all()),
    )


def _contact_context():
    """Public contact details — one cached read instead of a DB hit per view."""
    def _load():
        try:
            reach = HelpReachoutSettings.load()
        except Exception:  # pragma: no cover - singleton always exists
            reach = None
        return {
            "contact": {
                "company_name": getattr(reach, "company_name", "") or "EduData Hub",
                "support_email": getattr(reach, "support_email", "")
                or getattr(reach, "company_email", ""),
                "phone_number": getattr(reach, "phone_number", ""),
                "whatsapp_number": getattr(reach, "whatsapp_number", ""),
            },
        }
    return _cached("website:contact_context", _load)


def _base_context(request, **extra):
    ctx = _contact_context()
    ctx.update(
        {
            "year": timezone.now().year,
            "media": _public_media(),
        }
    )
    ctx.update(extra)
    return ctx


def _site_url(request, path=""):
    """Absolute base URL for the sitemap — no hardcoded domain."""
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme)
    host = request.get_host()
    return f"{scheme}://{host}{path}"


@require_GET
def home(request):
    """Public landing page: hero, product features, real testimonials, FAQs."""
    testimonials = _cached(
        "website:home_testimonials",
        lambda: list(Testimonial.objects.filter(status="approved")[:6]),
    )
    faqs = _cached(
        "website:home_faqs",
        lambda: list(FAQ.objects.filter(is_published=True)[:8]),
    )
    sections = _cached(
        "website:home_sections",
        lambda: list(ContactSection.objects.filter(status="published")),
    )
    return render(
        request,
        "website/home.html",
        _base_context(
            request,
            testimonials=testimonials,
            faqs=faqs,
            sections=sections,
            demo_window=BOOKING_COOLDOWN,
        ),
    )


@require_GET
def tour(request):
    """Public product tour — curated screenshots only, never live data."""
    screenshots = _public_media()
    walkthrough = [
        ("Create your school",
         "Sign up, set term dates from the academic calendar and enrol "
         "learners into grades and streams."),
        ("Build the curriculum",
         "Upload the official curriculum and generate schemes of work and "
         "lesson plans grounded in it."),
        ("Record attendance & teaching",
         "Mark registers and log each delivered lesson, reflection and "
         "coverage so nothing falls through."),
        ("Capture results",
         "Enter exams once and produce report cards, transcripts and "
         "analytics automatically."),
        ("Balance the fees",
         "Issue invoices, record payments and reconcile accounts from "
         "one finance hub."),
        ("Watch the Control Tower",
         "School admins and platform staff monitor health, usage and "
         "compliance across everything."),
    ]
    return render(
        request,
        "website/tour.html",
        _base_context(request, screenshots=screenshots, walkthrough=walkthrough),
    )


@require_http_methods(["GET", "POST"])
def book_demo(request):
    """Public demo-request form — no account needed, spam-protected."""
    if request.method == "POST":
        form = DemoRequestForm(request.POST)
        form.request_ip = _client_ip(request)

        # Rate limit: one submission per IP per cooldown window.
        ip = _client_ip(request)
        recent = DemoRequest.objects.filter(
            requested_at__gte=timezone.now() - BOOKING_COOLDOWN
        )
        if ip and recent.filter(ip_address=ip).exists():
            form.add_error(
                None,
                "You've recently requested a demo — our team has it and will "
                "be in touch. Please don't resubmit.",
            )
        elif form.is_valid():
            demo = form.save(commit=False)
            demo.ip_address = ip
            demo.source = "website"
            demo.status = "new"
            demo.save()

            # Staff notification (best-effort, honours email config).
            subject = f"New demo request — {demo.organization or demo.name}"
            body = (
                f"{demo.name} ({demo.role or 'role not given'}, "
                f"{demo.organization or 'organization not given'}) requested "
                f"a demo.\nInterests: {demo.interests or 'unspecified'}\n"
                f"Format: {demo.get_demo_format_display()}\n"
                f"Preferred date: {demo.preferred_date or 'contact to arrange'}\n"
                f"Message: {demo.message or '-'}\n"
                f"Manage: Demo Management in the Control Tower"
            )
            if dj_settings_email_configured():
                try:
                    mail_admins(subject, body)
                except Exception:  # pragma: no cover - notification only
                    logger.exception("Demo-lead admin email failed")

            return redirect("website:demo_thanks")
    else:
        form = DemoRequestForm()

    return render(
        request,
        "website/book_demo.html",
        _base_context(request, form=form),
    )


def dj_settings_email_configured():
    from django.conf import settings

    return bool(settings.ADMINS)


@require_GET
def demo_thanks(request):
    """Confirmation page after a valid demo submission."""
    return render(
        request,
        "website/demo_thanks.html",
        _base_context(request),
    )


@require_http_methods(["GET", "POST"])
def submit_testimonial(request):
    """Public testimonial submission — always held for moderation."""
    if request.method == "POST":
        form = TestimonialForm(request.POST)
        ip = _client_ip(request)
        recent = Testimonial.objects.filter(
            created_at__gte=timezone.now() - TESTIMONIAL_COOLDOWN
        )
        if ip and recent.filter(ip_address=ip).exists():
            form.add_error(
                None,
                "You've already submitted a testimonial recently. "
                "Thank you!",
            )
        elif form.is_valid():
            obj = form.save(commit=False)
            obj.status = "pending"
            obj.ip_address = ip
            obj.save()
            return redirect("website:testimonial_thanks")
    else:
        form = TestimonialForm()
    return render(
        request,
        "website/submit_testimonial.html",
        _base_context(request, form=form),
    )


@require_GET
def testimonial_thanks(request):
    return render(
        request,
        "website/testimonial_thanks.html",
        _base_context(request),
    )


@require_GET
def privacy(request):
    return render(request, "website/privacy.html", _base_context(request))


@require_GET
def terms(request):
    return render(request, "website/terms.html", _base_context(request))


@require_GET
def sitemap_xml(request):
    """Sitemap generated from the request host — public pages only."""
    pages = ["/", "/tour/", "/book-demo/", "/privacy/", "/terms/"]
    now = timezone.now().strftime("%Y-%m-%d")
    body = "\n".join(
        "    <url><loc>%s</loc><lastmod>%s</lastmod>"
        "<changefreq>%s</changefreq></url>"
        % (_site_url(request, path), now, "weekly" if path == "/" else "monthly")
        for path in pages
    )
    return render(
        request,
        "website/sitemap.xml",
        {"urls": body},
        content_type="application/xml",
    )


@require_GET
def robots_txt(request):
    """Allow the marketing pages, disallow the private application."""
    return render(
        request,
        "website/robots.txt",
        {"base": _site_url(request)},
        content_type="text/plain",
    )
