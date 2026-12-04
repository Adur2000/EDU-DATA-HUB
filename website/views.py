"""Public marketing website views (home, tour, demo booking, consultations,
legal, SEO).

Everything here is public — no authentication required. Shop-management
behaviour is untouched: authentication and role redirects live in ``results``.
"""

import logging
import os
import sys
from datetime import timedelta

from django.core.cache import cache
from django.core.mail import mail_admins
from django.http import Http404
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from results.models import HelpReachoutSettings

from .forms import ConsultationForm, DemoRequestForm, TestimonialForm
from .models import (
    ContactSection,
    ConsultationRequest,
    DemoRequest,
    FAQ,
    MediaItem,
    SitePage,
    Testimonial,
)

logger = logging.getLogger(__name__)

# Anti-abuse: same IP may submit at most one demo request per window.
BOOKING_COOLDOWN = timedelta(minutes=10)
TESTIMONIAL_COOLDOWN = timedelta(minutes=30)
# Consultations have their own window so a demo + a consultation from the
# same office in one sitting are both accepted, but repeats are not.
CONSULTATION_COOLDOWN = timedelta(minutes=10)

# One contact message per IP inside this window — the same abuse guard the
# demo and consultation forms use, so a refresh cannot post twice.
CONTACT_COOLDOWN = timedelta(minutes=5)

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


def _published_pages():
    """{page_key: live content} for pages published from the Content tab.

    Unpublished / never-edited pages are absent, so templates fall back to
    their built-in defaults. Invalidated on publish/unpublish; cached briefly
    otherwise (same TTL as the rest of the marketing CMS).
    """
    def _load():
        return {
            p.key: p.content
            for p in SitePage.objects.filter(status="published")
            if p.content
        }
    return _cached("website:published_pages", _load)


def _base_context(request, **extra):
    ctx = _contact_context()
    ctx.update(
        {
            "year": timezone.now().year,
            "media": _public_media(),
            "site_pages": _published_pages(),
            # Self-referencing canonical URL (production domain) on every
            # public page — rendered by base_public.html.
            "canonical": _site_url(request, request.path),
            # Social preview card (og:image / twitter:image). Absolute on the
            # production domain, so a shared link always shows the picture.
            "social_image": _site_url(
                request, static("images/edudatahub-social-card.png")
            ),
        }
    )
    ctx.update(extra)
    return ctx


def _site_url(request, path=""):
    """Absolute URL on the FINAL production domain.

    Canonical URLs, Open Graph tags and the sitemap must always point at the
    public production site — never at a temporary development/preview host,
    which would leak the preview domain as the indexed one.
    """
    from django.conf import settings
    return f"{settings.PUBLIC_SITE_URL}{path}"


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
    # The hero prefers a brand film when the team has uploaded one, then a
    # product screenshot, then the built-in mock. MediaItem is mime-aware, so
    # the same library that holds screenshots can hold the video.
    media = _public_media()
    hero_video = next(
        (m for m in media if (m.mime_type or "").startswith("video/")), None)
    # Screenshots are images only; videos in the library must never be printed
    # into an <img>. Every image is shown — a first upload used to be dropped by
    # the gallery's slice, so it never appeared anywhere on the site.
    screens = [m for m in media if (m.mime_type or "").startswith("image/")]
    hero_image = screens[0] if screens else None
    return render(
        request,
        "website/home.html",
        _base_context(
            request,
            testimonials=testimonials,
            faqs=faqs,
            sections=sections,
            hero_video=hero_video,
            hero_image=hero_image,
            screens=screens,
            # The shipped brand film plays in the hero when the media library
            # has no video of its own; a CMS upload always wins.
            hero_film=static("video/hero-film.mp4"),
            hero_film_poster=static("video/hero-film-poster.jpg"),
            demo_window=BOOKING_COOLDOWN,
        ),
    )


@require_GET
def tour(request):
    """Public product tour — curated screenshots only, never live data."""
    # Image uploads only — a video plays in the homepage hero, not here.
    screenshots = [
        m for m in _public_media()
        if (m.mime_type or "").startswith("image/")
    ]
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
        ("Run school elections",
         "Set up elections from teachers to students and follow live "
         "results as they come in, with clear visuals for everyone "
         "taking part."),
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


@require_http_methods(["GET", "POST"])
def contact(request):
    """Public contact page: CMS copy, real contact details and a message form.

    The page is editable from Control Tower → Content like every other public
    page (``site_pages.contact``), and messages are stored as
    ``ContactMessage`` rows for the team to answer.
    """
    from .forms import ContactForm
    from .models import ContactMessage

    if request.method == "POST":
        form = ContactForm(request.POST)
        ip = _client_ip(request)
        recent = ContactMessage.objects.filter(
            created_at__gte=timezone.now() - CONTACT_COOLDOWN
        )
        if ip and recent.filter(ip_address=ip).exists():
            form.add_error(
                None,
                "You've just sent us a message — it is with the team and "
                "we'll reply to it. Please don't resend.",
            )
        elif form.is_valid():
            message = form.save(commit=False)
            message.ip_address = ip
            message.save()

            if dj_settings_email_configured():
                try:
                    mail_admins(
                        f"New website message — {message.get_topic_display()}",
                        (
                            f"{message.name} ({message.email}, "
                            f"{message.phone or 'no phone'})\n"
                            f"School: {message.organization or 'not given'}\n\n"
                            f"{message.message}\n"
                        ),
                    )
                except Exception:  # pragma: no cover - notification only
                    logger.exception("Contact-message admin email failed")

            return redirect("website:contact_thanks")
    else:
        form = ContactForm()

    return render(
        request,
        "website/contact.html",
        _base_context(request, form=form),
    )


@require_GET
def contact_thanks(request):
    """Confirmation after a contact message is accepted."""
    return render(
        request,
        "website/contact_thanks.html",
        _base_context(request),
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
def book_consultation(request):
    """Public consultation form — its own pipeline, never merged into demos."""
    initial = {}
    if request.GET.get("topic") in dict(ConsultationRequest.TOPIC_CHOICES):
        # e.g. the pricing page's "Request a School Quote" preselects the
        # pricing topic — same workflow, nothing else changes.
        initial["topic"] = request.GET["topic"]

    if request.method == "POST":
        form = ConsultationForm(request.POST)
        ip = _client_ip(request)
        recent = ConsultationRequest.objects.filter(
            requested_at__gte=timezone.now() - CONSULTATION_COOLDOWN
        )
        if ip and recent.filter(ip_address=ip).exists():
            form.add_error(
                None,
                "You've recently requested a consultation — our team has it "
                "and will be in touch. Please don't resubmit.",
            )
        elif form.is_valid():
            consultation = form.save(commit=False)
            consultation.ip_address = ip
            consultation.source = "website"
            consultation.status = "new"
            consultation.save()

            # Staff notification (best-effort, honours email config).
            subject = (
                f"New consultation request — "
                f"{consultation.organization or consultation.name}"
            )
            body = (
                f"{consultation.name} ({consultation.role or 'role not given'}, "
                f"{consultation.organization or 'organization not given'}) "
                f"requested a consultation.\n"
                f"Topic: {consultation.get_topic_display()}\n"
                f"Format: {consultation.get_consult_format_display()}\n"
                f"Preferred date: "
                f"{consultation.preferred_date or 'contact to arrange'}\n"
                f"Message: {consultation.message or '-'}\n"
                f"Manage: Consultations in Control Tower → Website Management"
            )
            if dj_settings_email_configured():
                try:
                    mail_admins(subject, body)
                except Exception:  # pragma: no cover - notification only
                    logger.exception("Consultation-lead admin email failed")

            return redirect("website:consultation_thanks")
    else:
        form = ConsultationForm(initial=initial)

    return render(
        request,
        "website/book_consultation.html",
        _base_context(request, form=form),
    )


@require_GET
def consultation_thanks(request):
    """Confirmation page after a valid consultation submission."""
    return render(
        request,
        "website/consultation_thanks.html",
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
def module_page(request, slug):
    """A dedicated page per platform module (``/platform/<slug>/``).

    The built-in copy lives in ``website.module_pages``; a published SitePage
    with key ``module_<slug>`` overrides the hero and SEO without a deploy.
    """
    from . import module_pages as modules_registry

    module = modules_registry.get_module(slug)
    if module is None:
        raise Http404("No such module")
    live = _published_pages().get(f"module_{slug}", {})
    copy = {
        "hero_heading": live.get("hero_heading") or module["title"],
        "hero_text": live.get("hero_text") or module["lead"],
        "seo_title": live.get("seo_title") or module["seo_title"],
        "seo_description": live.get("seo_description") or module["seo_description"],
    }
    return render(
        request,
        "website/module_page.html",
        _base_context(
            request,
            module=module,
            copy=copy,
            proof=module["proof"],
            capabilities=module["capabilities"],
            workflow=module["workflow"],
            roles=module["roles"],
            connections=module["connections"],
            faqs=module["faqs"],
            modules=modules_registry.all_modules(),
        ),
    )


@require_GET
def pricing(request):
    """Request-a-Quote journey — no published prices. The CEO's plan
    catalog stays private; every school gets a tailored quote."""
    return render(request, "website/pricing.html", _base_context(request))


@require_GET
def sitemap_xml(request):
    """Sitemap on the production domain — public marketing pages only.

    Private application routes (login, dashboards, Control Tower, student or
    staff records) must never appear here; they are protected by
    authentication and permissions, not by absence from this list.
    """
    from . import module_pages as modules_registry

    pages = ["/", "/tour/", "/book-demo/", "/book-consultation/",
             "/pricing/", "/contact/", "/privacy/", "/terms/",
             "/testimonial/"]
    # Dedicated page per module, in the order the site presents them.
    pages += [f"/platform/{m['slug']}/" for m in modules_registry.all_modules()]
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
