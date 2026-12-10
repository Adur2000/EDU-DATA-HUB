"""Documentation system views.

Control Tower side: Documentation Manager (CRUD, publish, archive, versions,
restore, analytics). School side: Help & Documentation (home, module lists,
article view with TOC + feedback + PDF, and the contextual slide-in panel).
Settings: Branding with live preview.

All queries are permission-gated; schools only ever see
``status="published" AND visible_to_schools=True`` articles.
"""
import io
import re
from io import BytesIO

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from results.desk_access import desk_required
from results.help_reachout import get_help_reachout
from results.models import AuditLog, School, User

from .models import (
    DocumentationArticle, DocumentationFeedback, DocumentationVersion,
    DocumentationView, SchoolBranding,
)
from .models import DocumentationArticle as _DA
MODULE_CHOICES = _DA.MODULE_CHOICES
from .renderer import extract_headings, render_markdown

PAGE_SIZE = 15


def _is_control(user):
    return user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")


# =========================================================
# CONTROL TOWER — DOCUMENTATION MANAGER
# =========================================================

def _manager_articles(request, status=None):
    articles = DocumentationArticle.objects.all().select_related("created_by")
    status_filter = status or request.GET.get("status")
    module_filter = request.GET.get("module")
    query = (request.GET.get("q") or "").strip()
    if status_filter in {"draft", "published", "archived"}:
        articles = articles.filter(status=status_filter)
    if module_filter:
        articles = articles.filter(module=module_filter)
    if query:
        articles = articles.filter(Q(title__icontains=query) | Q(content__icontains=query))
    return articles


def _manager_context(request, articles, template_name, extra=None):
    page = Paginator(articles.order_by("module", "order", "title"), PAGE_SIZE).get_page(
        request.GET.get("page")
    )
    params = request.GET.copy()
    params.pop("page", None)
    context = {
        "page_obj": page,
        "articles": page,
        "modules": MODULE_CHOICES,
        "status_counts": dict(
            DocumentationArticle.objects.values_list("status").annotate(total=Count("id"))
        ),
        "querystring": params.urlencode(),
        "module_labels": dict(MODULE_CHOICES),
    }
    if extra:
        context.update(extra)
    return render(request, template_name, context)


@login_required
def manager_home(request):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    return _manager_context(request, _manager_articles(request), "documentation/manager_home.html")


@login_required
def manager_drafts(request):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    return _manager_context(
        request, _manager_articles(request, "draft"), "documentation/manager_home.html",
        {"fixed_status": "draft"},
    )


@login_required
def manager_published(request):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    return _manager_context(
        request, _manager_articles(request, "published"), "documentation/manager_home.html",
        {"fixed_status": "published"},
    )


@login_required
def manager_archived(request):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    return _manager_context(
        request, _manager_articles(request, "archived"), "documentation/manager_home.html",
        {"fixed_status": "archived"},
    )


@login_required
def article_create(request):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        content = request.POST.get("content") or ""
        if not title:
            messages.error(request, "A title is required.")
            return redirect("module_documentation:article_create")
        slug = slugify(title)[:240] or "article"
        base, suffix = slug, 2
        while DocumentationArticle.objects.filter(slug=slug).exists():
            slug = f"{base}-{suffix}"
            suffix += 1
        article = DocumentationArticle.objects.create(
            title=title,
            slug=slug,
            module=request.POST.get("module") or "getting_started",
            content=content,
            status="published" if request.POST.get("publish") else "draft",
            # Publishing must actually expose the article to schools — the
            # visibility checkbox is disabled until the article is published,
            # so "Save & Publish" always implies visible_to_schools=True.
            visible_to_schools=(
                bool(request.POST.get("publish"))
                or bool(request.POST.get("visible_to_schools"))
            ),
            order=int(request.POST.get("order") or 0),
            created_by=request.user,
        )
        DocumentationVersion.objects.create(
            article=article, version_number=1, content_snapshot=content,
            title_snapshot=title, edited_by=request.user,
        )
        messages.success(request, f"“{article.title}” saved as {article.status}.")
        return redirect("module_documentation:article_edit", pk=article.pk)
    return render(request, "documentation/article_form.html", {
        "article": None, "modules": MODULE_CHOICES,
    })


@login_required
def article_edit(request, pk):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    article = get_object_or_404(DocumentationArticle, pk=pk)
    if request.method == "POST":
        title = (request.POST.get("title") or article.title).strip()
        content = request.POST.get("content") or article.content
        new_module = request.POST.get("module") or article.module
        order = int(request.POST.get("order") or article.order)
        status = request.POST.get("status") or article.status
        visible = bool(request.POST.get("visible_to_schools"))
        if status not in {"draft", "published", "archived"}:
            status = article.status

        # Editing a published (or previously published) article snapshots it.
        if article.status == "published" and (content != article.content or title != article.title):
            existing_max = (
                article.versions.order_by("-version_number").values_list(
                    "version_number", flat=True
                ).first() or 0
            )
            if existing_max >= article.version:
                # Current content already snapshotted; append a new snapshot.
                snapshot_number = existing_max + 1
            else:
                # Backfill the missing snapshot for the current content.
                snapshot_number = article.version
            DocumentationVersion.objects.create(
                article=article, version_number=snapshot_number,
                content_snapshot=article.content, title_snapshot=article.title,
                edited_by=request.user,
            )
            article.version = snapshot_number + 1

        was_published = article.status == "published"
        article.title, article.content = title, content
        article.module, article.order = new_module, order
        article.status = status
        # "Publish" always makes the article visible to schools; only an
        # explicit uncheck of the box hides a published article. (The checkbox
        # is disabled in the UI until the article is published.)
        if status == "published":
            article.visible_to_schools = (
                visible or not was_published or bool(request.POST.get("publish"))
            )
        else:
            article.visible_to_schools = False
        if status == "published" and not was_published:
            article.published_at = timezone.now()
            notify_school_admins(article, request.user, created=False)
        article.save()
        AuditLog.objects.create(
            user=request.user, action=f"Edited documentation article: {article.title}",
            action_type="documentation_edit", model_name="DocumentationArticle",
            object_id=str(article.pk),
        )
        messages.success(request, f"“{article.title}” saved (v{article.version}).")
        invalidate_doc_cache()
        return redirect("module_documentation:article_edit", pk=article.pk)
    versions = article.versions.select_related("edited_by")[:20]
    return render(request, "documentation/article_form.html", {
        "article": article, "modules": MODULE_CHOICES, "versions": versions,
        "rendered": render_markdown(article.content),
        "feedback_stats": {
            "helpful": article.feedback.filter(helpful=True).count(),
            "not_helpful": article.feedback.filter(helpful=False).count(),
        },
        "view_count": article.views.count(),
    })


@login_required
@require_POST
def manager_publish_all(request):
    """One click: publish every guide to every school."""
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    from .publishing import publish_everything

    published, notified = publish_everything(actor=request.user)
    invalidate_doc_cache()
    if published:
        messages.success(
            request,
            f"{published} guide{'s' if published != 1 else ''} published to "
            f"{notified} school{'s' if notified != 1 else ''}.",
        )
    else:
        messages.info(request, "Every guide is already published to all schools.")
    return redirect(request.POST.get("next") or "module_documentation:manager_home")


@login_required
@require_POST
def article_status(request, pk):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    article = get_object_or_404(DocumentationArticle, pk=pk)
    action = request.POST.get("action")
    if action == "publish":
        article.status = "published"
        # Publishing from the list must expose the article to schools — this
        # was previously left False, so school admins never saw published docs.
        article.visible_to_schools = True
        article.published_at = timezone.now()
        notify_school_admins(article, request.user, created=True)
        messages.success(request, f"“{article.title}” published to schools.")
    elif action == "archive":
        article.status = "archived"
        article.visible_to_schools = False
        messages.success(request, f"“{article.title}” archived.")
    elif action == "unarchive":
        article.status = "draft"
        messages.success(request, f"“{article.title}” returned to draft.")
    elif action == "delete":
        title = article.title
        article.delete()
        messages.success(request, f"“{title}” deleted.")
        return redirect("module_documentation:manager_home")
    else:
        messages.error(request, "Unknown action.")
        return redirect("module_documentation:manager_home")
    article.save()
    invalidate_doc_cache()
    return redirect(request.POST.get("next") or "module_documentation:manager_home")


@login_required
@require_POST
def version_restore(request, pk, version_pk):
    if not _is_control(request.user):
        messages.error(request, "Control Tower access required.")
        return redirect("dashboard")
    article = get_object_or_404(DocumentationArticle, pk=pk)
    version = get_object_or_404(DocumentationVersion, pk=version_pk, article=article)
    if article.status == "published":
        snapshot_number = (
            article.versions.order_by("-version_number").values_list(
                "version_number", flat=True
            ).first() or 0
        ) + 1
        DocumentationVersion.objects.create(
            article=article, version_number=snapshot_number,
            content_snapshot=article.content, title_snapshot=article.title,
            edited_by=request.user,
        )
        article.version = snapshot_number
    article.content = version.content_snapshot
    article.save()
    messages.success(
        request, f"Restored content from v{version.version_number} (now v{article.version})."
    )
    return redirect("module_documentation:article_edit", pk=article.pk)


def notify_school_admins(article, actor, created=True):
    """Best-effort in-app notifications to school admins; never blocks publishing.

    ``results.Notification`` is school-scoped with a ``message`` only, one row
    per school. The old code wrote ``title``/``user`` fields the model does not
    have, so every notification silently disappeared.
    """
    try:
        from results.models import Notification

        verb = "published a new guide" if created else "updated a guide"
        school_ids = list(
            User.objects.filter(role="admin", is_active=True)
            .exclude(school=None)
            .values_list("school_id", flat=True)
            .distinct()
        )
        if not school_ids:
            return
        message = (
            f"Control Tower {verb}: “{article.title}” "
            f"({article.get_module_display()}). See Help & Documentation."
        )
        Notification.objects.bulk_create(
            [Notification(actor=actor, school_id=school_id, message=message)
             for school_id in school_ids],
            batch_size=200,
        )
    except Exception:
        pass


# =========================================================
# SCHOOL SIDE — HELP & DOCUMENTATION
# =========================================================

def _published_articles():
    return DocumentationArticle.objects.filter(status="published", visible_to_schools=True)


def _cache_key(module=None):
    return "docpub:" + (module or "all")


def published_by_module(module=None):
    """Published docs cached for 10 minutes; invalidated on publish/archive."""
    key = _cache_key(module)
    cached = cache.get(key)
    if cached is not None:
        return cached
    qs = _published_articles()
    if module:
        qs = qs.filter(module=module)
    value = list(qs.order_by("module", "order", "title"))
    cache.set(key, value, 600)
    return value


def invalidate_doc_cache():
    cache.delete(_cache_key())
    for key, _label in MODULE_CHOICES:
        cache.delete(_cache_key(key))


def _reachout_cards(contact):
    """Turn the Control Tower's contact directory into renderable cards.

    Only configured channels are returned, and each one carries the right
    destination (mailto:, tel:, wa.me, or an external link), so the template
    stays free of contact-link logic.
    """
    def digits(value):
        return "".join(ch for ch in (value or "") if ch.isdigit())

    cards = [
        ("Company Email", contact.company_email, "✉️",
         "mailto:" + contact.company_email if contact.company_email else ""),
        ("Support Email", contact.support_email, "🛟",
         "mailto:" + contact.support_email if contact.support_email else ""),
        ("Emergency Email", contact.emergency_email, "🚨",
         "mailto:" + contact.emergency_email if contact.emergency_email else ""),
        ("Phone Number", contact.phone_number, "📱",
         "tel:" + digits(contact.phone_number) if contact.phone_number else ""),
        ("WhatsApp", contact.whatsapp_number, "💬", contact.whatsapp_link),
        ("Website", contact.website_url, "🌐", contact.website_url),
        ("Facebook", contact.facebook_url, "📘", contact.facebook_url),
        ("Twitter / X", contact.twitter_url, "🐦", contact.twitter_url),
        ("Instagram", contact.instagram_url, "📸", contact.instagram_url),
        ("LinkedIn", contact.linkedin_url, "💼", contact.linkedin_url),
        ("YouTube", contact.youtube_url, "▶️", contact.youtube_url),
    ]
    out = [
        {"label": label, "value": value, "icon": icon, "href": href, "external": True}
        for label, value, icon, href in cards if value
    ]
    if contact.support_hours:
        out.append({"label": "Support Hours", "value": contact.support_hours,
                    "icon": "🕘", "href": "", "external": False})
    if contact.physical_address:
        out.append({"label": "Physical Address", "value": contact.physical_address,
                    "icon": "📍", "href": "", "external": False})
    return out


@login_required
def help_home(request):
    """Help & Documentation — two in-page tabs sharing one URL.

    Tab 1 (Help) renders the Control Tower's contact directory; tab 2
    (Documentation) renders the published article library exactly as before.
    Both live on this page so a school admin never has to hunt for a phone
    number in a different section.
    """
    if _is_control(request.user):
        messages.info(request, "You are viewing the school-side help centre.")
    module_cards = []
    published = published_by_module()
    for key, label in MODULE_CHOICES:
        count = len([a for a in published if a.module == key])
        if count:
            module_cards.append({"key": key, "label": label, "count": count})
    contact = get_help_reachout()
    return render(request, "documentation/help_home.html", {
        "module_cards": module_cards,
        "total": len(published),
        "contact": contact,
        "contact_cards": _reachout_cards(contact),
    })


@login_required
def help_module(request, module):
    if module not in dict(MODULE_CHOICES):
        raise Http404("Unknown module.")
    articles = published_by_module(module)
    return render(request, "documentation/help_module.html", {
        "module": module, "module_label": dict(MODULE_CHOICES)[module],
        "articles": articles,
    })


@login_required
def help_search(request):
    query = (request.GET.get("q") or "").strip()
    results = []
    if query:
        results = _published_articles().filter(
            Q(title__icontains=query) | Q(content__icontains=query)
        ).order_by("module", "order")[:30]

    # A snippet is prose from the rendered guide, not raw markdown: showing
    # "## Overview" and "**School Admin**" in a result card reads as a bug.
    def _snippet(article):
        from html import unescape

        from django.utils.html import strip_tags

        # Markdown renders to HTML, which escapes “&” — unescape it here so the
        # template's own escaping does not print "&amp;amp;" in the snippet.
        text = unescape(strip_tags(render_markdown(article.content or "")))
        text = " ".join(text.split())
        return text[:180] + ("…" if len(text) > 180 else "")

    return render(request, "documentation/help_search.html", {
        "query": query,
        "results": [{"article": a, "snippet": _snippet(a)} for a in results],
        "module_labels": dict(MODULE_CHOICES),
    })


@login_required
def help_article(request, slug):
    article = get_object_or_404(
        _published_articles().select_related("created_by"), slug=slug
    )
    DocumentationView.objects.create(
        article=article, school=getattr(request.user, "school", None),
        viewed_by=request.user,
    )
    related = _published_articles().filter(
        module=article.module
    ).exclude(pk=article.pk)[:5]
    headings = extract_headings(article.content)
    return render(request, "documentation/help_article.html", {
        "article": article,
        "rendered": render_markdown(article.content),
        "headings": headings,
        "related": related,
        "module_label": dict(MODULE_CHOICES)[article.module],
    })


@login_required
def help_article_pdf(request, slug):
    article = get_object_or_404(_published_articles(), slug=slug)
    html = render_to_string("documentation/article_pdf.html", {
        "article": article,
        "rendered": render_markdown(article.content),
        "module_label": dict(MODULE_CHOICES)[article.module],
    })
    from xhtml2pdf import pisa

    output = BytesIO()
    result = pisa.CreatePDF(io.StringIO(html), dest=output)
    if result.err:
        raise Http404("PDF generation failed.")
    output.seek(0)
    response = FileResponse(output, as_attachment=True, filename=f"{article.slug}.pdf")
    return response


@login_required
@require_POST
def help_feedback(request, slug):
    article = get_object_or_404(_published_articles(), slug=slug)
    DocumentationFeedback.objects.create(
        article=article,
        helpful=request.POST.get("helpful") == "yes",
        comment=(request.POST.get("comment") or "").strip(),
        user=request.user,
        school=getattr(request.user, "school", None),
    )
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True})
    messages.success(request, "Thanks for your feedback!")
    return redirect("module_documentation:help_article", slug=slug)


@login_required
def contextual_help(request, module):
    """JSON for the slide-in '?' panel."""
    if module not in dict(MODULE_CHOICES):
        return JsonResponse({"articles": []})
    articles = published_by_module(module)
    return JsonResponse({
        "module_label": dict(MODULE_CHOICES)[module],
        "articles": [
            {"title": a.title, "url": a.get_absolute_url()
             if hasattr(a, "get_absolute_url") else f"/documentation/article/{a.slug}/"}
            for a in articles
        ],
    })


# =========================================================
# SETTINGS — BRANDING (live preview)
# =========================================================

_BRAND_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def _clean_colour(value):
    """A storable ``#rgb``/``#rrggbb`` hex, or ``None`` to keep the old one.

    Anything else (arbitrary text, ``javascript:``, a style declaration) is
    dropped rather than saved, so branding can never inject CSS or markup.
    """
    value = (value or "").strip()
    return value if _BRAND_COLOUR.match(value) else None


@desk_required("finance")
@login_required
def branding_settings(request):
    school = getattr(request.user, "school", None)
    if school is None:
        messages.error(request, "Your account is not linked to a school.")
        return redirect("dashboard")
    # New schools start on the official blue/green brand; rows already in the
    # database keep whatever the school last saved (no schema migration).
    branding, _ = SchoolBranding.objects.get_or_create(
        school=school,
        defaults={"primary_color": "#155EEF", "secondary_color": "#0CA678"},
    )
    if request.method == "POST":
        branding.school_name_display = (
            request.POST.get("school_name_display") or school.name
        ).strip()
        primary = _clean_colour(request.POST.get("primary_color"))
        secondary = _clean_colour(request.POST.get("secondary_color"))
        if primary:
            branding.primary_color = primary
        if secondary:
            branding.secondary_color = secondary
        if request.FILES.get("logo"):
            branding.logo = request.FILES["logo"]
        if request.FILES.get("favicon"):
            branding.favicon = request.FILES["favicon"]
        branding.updated_by = request.user
        branding.save()
        # The school-facing pages read this through a short-lived cache.
        cache.delete(f"school_brand_css:{school.pk}")
        AuditLog.objects.create(
            user=request.user, school=school,
            action=f"Updated branding for {school.name}",
            action_type="branding_update", model_name="SchoolBranding",
            object_id=str(branding.pk),
        )
        messages.success(request, "Branding saved — your school's preview is live.")
        return redirect("module_documentation:branding_settings")
    return render(request, "documentation/branding_settings.html", {"branding": branding})
