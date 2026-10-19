"""Control Tower views for the public marketing site (home, tour, demo booking)."""

from datetime import datetime

from django.http import HttpResponse
from django.shortcuts import render


def home(request):
    """Public landing page describing the Website & Marketing module."""
    return render(request, "website/ct/marketing_home.html", {"year": datetime.now().year})


def tour(request):
    """Guided walkthrough of the public website tools."""
    return render(request, "website/ct/tour.html", {"year": datetime.now().year})


def book_demo(request):
    """Booking form for a product walkthrough."""
    return render(request, "website/ct/book_demo.html", {"year": datetime.now().year})


def demo_thanks(request):
    """Thanks page shown after a successful demo booking."""
    return render(
        request,
        "website/ct/demo_thanks.html",
        {"year": datetime.now().year},
    )


def privacy(request):
    """Privacy policy page."""
    return render(request, "website/ct/privacy.html", {"year": datetime.now().year})


def terms(request):
    """Terms of service page."""
    return render(request, "website/ct/terms.html", {"year": datetime.now().year})


def submit_testimonial(request):
    """Accepts a user testimonial (POST)."""
    return render(request, "website/ct/testimonial.html", {"year": datetime.now().year})


def sitemap_xml(request):
    """Minimal sitemap so search engines can crawl the public site."""
    now = datetime.now().isoformat()[:19] + "Z"
    urls = "\n    ".join(
        [
            "<url><loc>https://example.test/</loc><lastmod>%s</lastmod><changefreq>weekly</changefreq></url>"
            % now,
            "<url><loc>https://example.test/tour/</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq></url>"
            % now,
            "<url><loc>https://example.test/book-demo/</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq></url>"
            % now,
            "<url><loc>https://example.test/privacy/</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq></url>"
            % now,
            "<url><loc>https://example.test/terms/</loc><lastmod>%s</lastmod><changefreq>monthly</changefreq></url>"
            % now,
        ]
    )
    return HttpResponse(
        "<?xml version='1.0' encoding='UTF-8'?>\n<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>\n    %s\n</urlset>" % urls,
        content_type="application/xml",
    )


def robots_txt(request):
    """Robot directives for the public site."""
    return HttpResponse(
        "User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap.xml",
        content_type="text/plain",
    )
