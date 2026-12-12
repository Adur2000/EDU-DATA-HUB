"""Education News Centre — Control Tower publishing + reader experience.

Two halves, one set of records:

* **Publishing** (``news_*`` admin views) is reserved for Control Tower
  staff and users explicitly granted editorial access with
  ``NewsEditor``. Drafts, previews and schedules never reach readers.
* **Reading** (``news_home`` / ``news_detail`` / …) is available to school
  administrators and teachers and only ever sees live stories that target
  their role and their school.

Everything reuses the module's existing ``Notification`` table for in-app
alerts and the project's audit log for editorial history — no parallel
notification or permission system is introduced.
"""
from __future__ import annotations

import functools
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_POST

from results.models import School, User

from .models import (
    NewsArticle,
    NewsBookmark,
    NewsCategory,
    NewsEditor,
    NewsRead,
    Notification,
    NotificationPreference,
)
from .news_sanitizer import (
    plain_text,
    safe_source_url,
    sanitize_html,
    validate_attachment,
    validate_featured_image,
)

#: Roles that may read central education news (besides Control Tower staff).
# Non-teaching staff (accountants, bursars, librarians) are readers too: the
# school's News Centre is part of their portal, they just never publish.
READER_ROLES = ("admin", "teacher", "staff", "group_admin")

#: Per-page size for every reader-facing listing.
NEWS_PAGE_SIZE = 12


# ─────────────────────────────────────────────────────────────────────────────
# Authorization
# ─────────────────────────────────────────────────────────────────────────────

def is_control_tower(user) -> bool:
    return bool(
        user and user.is_authenticated
        and (user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin"))
    )


def can_edit_news(user) -> bool:
    """Control Tower staff always; anyone else only with an explicit grant."""
    if is_control_tower(user):
        return True
    if not (user and user.is_authenticated):
        return False
    return NewsEditor.objects.filter(user=user).exists()


def _home_redirect(user):
    """Send non-readers back to the portal they came from."""
    try:
        from results.portal_views import _home_for_role
        return redirect(_home_for_role(user))
    except Exception:
        return redirect("dashboard")


def news_editor_required(view_func):
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not can_edit_news(request.user):
            messages.error(
                request,
                "News Centre publishing requires editorial access. "
                "Ask a Control Tower administrator to grant it.",
            )
            return _home_redirect(request.user)
        return view_func(request, *args, **kwargs)
    return wrapper


def news_reader_required(view_func):
    @functools.wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        user = request.user
        from results.group_access import is_group_head

        role = getattr(user, "role", "") or ""
        reader = role in READER_ROLES and (role != "group_admin"
                                           or is_group_head(user))
        if not (is_control_tower(user) or reader):
            messages.error(
                request,
                "The News Centre is available to school administrators, "
                "teachers and staff.",
            )
            return _home_redirect(user)
        return view_func(request, *args, **kwargs)
    return wrapper


# ─────────────────────────────────────────────────────────────────────────────
# Audience helpers
# ─────────────────────────────────────────────────────────────────────────────

def reader_articles(user):
    """Every story this reader is entitled to see (live + targeted)."""
    return NewsArticle.objects.for_reader(user)


def _audience_users(article):
    """Active school users this story targets, honouring in-app preferences."""
    roles = {
        "all": ["admin", "teacher", "staff"],
        "admins": ["admin"],
        "teachers": ["teacher"],
    }.get(article.audience_role, ["admin", "teacher", "staff"])

    schools = (
        article.schools.all()
        if article.audience_scope == "selected_schools"
        else School.objects.all()
    )
    users = User.objects.filter(
        school__in=schools, role__in=roles, is_active=True
    ).exclude(school=None)
    disabled = set(
        NotificationPreference.objects.filter(in_app_enabled=False)
        .values_list("user_id", flat=True)
    )
    return [u for u in users.iterator() if u.pk not in disabled]


def notify_audience(article) -> int:
    """One in-app notification per reader, exactly once per article.

    ``notified_at`` is the idempotency guard: re-publishing, re-running the
    scheduler or editing a live story never duplicates the alert.
    """
    if not article.notify_audience or article.notified_at:
        return 0
    users = _audience_users(article)
    if not users:
        article.notified_at = timezone.now()
        article.save(update_fields=["notified_at"])
        return 0

    url = reverse("module_communication:news_detail", kwargs={"slug": article.slug})
    title = article.headline[:250]
    body = (article.summary or plain_text(article.body)[:200])[:500]
    now = timezone.now()

    rows = [
        Notification(
            school=u.school,
            user=u,
            title=title,
            body=body,
            notification_type="info" if not article.is_important else "alert",
            action_url=url,
        )
        for u in users
    ]
    with transaction.atomic():
        Notification.objects.bulk_create(rows, batch_size=500)
        NewsArticle.objects.filter(pk=article.pk).update(notified_at=now)
    article.notified_at = now
    return len(rows)


def _log(request, article, action, action_type):
    try:
        from results.audit import log_event
        log_event(
            request.user, None, action, action_type=action_type,
            module="communication", model_name="NewsArticle",
            object_id=article.pk if article else "", request=request,
        )
    except Exception:
        pass  # auditing must never break a request


def finalize_due_stories(now=None):
    """Materialise scheduled stories whose time has passed.

    Readers already see them the moment ``scheduled_at`` arrives (see
    ``NewsArticleQuerySet.live``), so this only flips the stored status and
    fires the one-time audience notification. It is a compare-and-set:
    ``QuerySet.update()`` returns the number of rows changed, so a race
    between two requests (or the cron command) publishes and notifies once.
    """
    now = now or timezone.now()
    due = list(
        NewsArticle.objects.filter(
            status="scheduled", scheduled_at__isnull=False, scheduled_at__lte=now
        ).values_list("pk", "scheduled_at")
    )
    flipped = notified = 0
    for pk, sched_at in due:
        won = NewsArticle.objects.filter(
            pk=pk, status="scheduled", scheduled_at__lte=now
        ).update(status="published", published_at=sched_at)
        if not won:
            continue
        flipped += 1
        article = NewsArticle.objects.filter(pk=pk).first()
        if article is not None:
            notified += notify_audience(article)
    return {"published": flipped, "notified": notified}


# ─────────────────────────────────────────────────────────────────────────────
# Form handling (shared by create + edit)
# ─────────────────────────────────────────────────────────────────────────────

def _aware(value):
    """Turn a datetime-local string into an aware datetime (None if blank)."""
    if not value:
        return None
    dt = parse_datetime(value)
    if dt is None:
        return None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _int_list(values):
    out = []
    for v in values or []:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            continue
    return out


def _clean_payload(request):
    """Validate + sanitise the composer POST. Returns (data, errors)."""
    data, errors = {}, []

    data["headline"] = plain_text(request.POST.get("headline", ""), 300)
    if not data["headline"]:
        errors.append("A headline is required.")

    data["summary"] = plain_text(request.POST.get("summary", ""), 600)
    data["content_type"] = request.POST.get("content_type", "original")
    if data["content_type"] not in dict(NewsArticle.CONTENT_TYPES):
        data["content_type"] = "original"

    raw_body = request.POST.get("body", "")
    data["body"] = sanitize_html(raw_body)

    category_id = _int_list([request.POST.get("category_id")])
    category = NewsCategory.objects.filter(pk__in=category_id).first() if category_id else None
    data["category"] = category

    data["tags"] = plain_text(request.POST.get("tags", ""), 255)
    data["source_name"] = plain_text(request.POST.get("source_name", ""), 200)
    data["source_url"] = safe_source_url(request.POST.get("source_url", ""))
    if request.POST.get("source_url", "").strip() and not data["source_url"]:
        errors.append("The source URL must start with http:// or https://.")
    data["source_published_at"] = _aware(request.POST.get("source_published_at", ""))
    data["byline"] = plain_text(request.POST.get("byline", ""), 120)
    data["editor_note"] = plain_text(request.POST.get("editor_note", ""), 1000)
    data["image_caption"] = plain_text(request.POST.get("image_caption", ""), 255)
    data["image_attribution"] = plain_text(request.POST.get("image_attribution", ""), 200)

    # ── per-mode requirements ─────────────────────────────────────────
    if data["content_type"] in ("original", "pasted", "notice"):
        if not data["body"] and not request.FILES.get("attachment"):
            errors.append("The article body is required (or attach a document for a notice).")
    elif data["content_type"] == "external":
        if not data["source_url"]:
            errors.append("An external story needs the original article URL.")
        if not data["summary"]:
            errors.append("Add a short summary so readers know what the linked story covers.")
        if not data["source_name"]:
            errors.append("Name the publisher of the linked story.")

    # ── media ─────────────────────────────────────────────────────────
    image = request.FILES.get("featured_image")
    err = validate_featured_image(image)
    if err:
        errors.append(err)
    attachment = request.FILES.get("attachment")
    err = validate_attachment(attachment)
    if err:
        errors.append(err)

    # ── audience ──────────────────────────────────────────────────────
    role = request.POST.get("audience_role", "all")
    scope = request.POST.get("audience_scope", "all_schools")
    if role not in dict(NewsArticle.AUDIENCE_ROLES):
        role = "all"
    if scope not in dict(NewsArticle.AUDIENCE_SCOPES):
        scope = "all_schools"
    school_ids = _int_list(request.POST.getlist("schools"))
    schools = list(School.objects.filter(pk__in=school_ids))
    if scope == "selected_schools" and not schools:
        errors.append("Choose at least one school, or target all eligible schools.")
    data["audience_role"] = role
    data["audience_scope"] = scope
    data["schools"] = schools

    # ── workflow ──────────────────────────────────────────────────────
    status = request.POST.get("status", "draft")
    if status not in ("draft", "published", "scheduled"):
        status = "draft"
    scheduled_at = _aware(request.POST.get("scheduled_at", ""))
    published_at = _aware(request.POST.get("published_at", "")) or _aware(
        request.POST.get("source_published_at", "")
    )
    if status == "scheduled":
        if not scheduled_at:
            errors.append("Pick a date and time to schedule this story.")
        elif scheduled_at <= timezone.now():
            errors.append("The scheduled time must be in the future.")
    data["status"] = status
    data["scheduled_at"] = scheduled_at
    data["published_at"] = published_at

    data["is_featured"] = request.POST.get("is_featured") == "on"
    data["is_important"] = request.POST.get("is_important") == "on"
    data["notify_audience"] = request.POST.get("notify_audience") == "on"

    if image:
        data["featured_image"] = image
    if attachment:
        data["attachment"] = attachment

    return data, errors


def _apply(request, article, data):
    """Write the cleaned payload onto the article and persist it."""
    goes_live = False

    article.headline = data["headline"]
    article.summary = data["summary"]
    article.body = data["body"]
    article.content_type = data["content_type"]
    article.category = data["category"]
    article.tags = data["tags"]
    article.source_name = data["source_name"]
    article.source_url = data["source_url"]
    article.source_published_at = data["source_published_at"]
    article.byline = data["byline"]
    article.editor_note = data["editor_note"]
    article.image_caption = data["image_caption"]
    article.image_attribution = data["image_attribution"]
    article.audience_role = data["audience_role"]
    article.audience_scope = data["audience_scope"]
    article.is_featured = data["is_featured"]
    article.is_important = data["is_important"]
    article.notify_audience = data["notify_audience"]
    if "featured_image" in data:
        article.featured_image = data["featured_image"]
    if "attachment" in data:
        article.attachment = data["attachment"]

    was_published = article.status == "published" and bool(article.published_at)
    article.status = data["status"]
    if article.status == "scheduled":
        article.scheduled_at = data["scheduled_at"]
        article.published_at = None
    elif article.status == "published":
        # Preserve the original publication date on re-publish.
        article.published_at = (
            (was_published and article.published_at)
            or data["published_at"]
            or timezone.now()
        )
        goes_live = not was_published
    # drafts keep published_at as historical truth — status alone hides them

    with transaction.atomic():
        article.save()
        article.schools.set(data["schools"] if data["audience_scope"] == "selected_schools" else [])
        if goes_live:
            notify_audience(article)
    return goes_live


# ─────────────────────────────────────────────────────────────────────────────
# CONTROL TOWER — dashboard
# ─────────────────────────────────────────────────────────────────────────────

@news_editor_required
def news_admin(request):
    """Editorial overview: real counts + a filterable article table."""
    finalize_due_stories()  # keep "Scheduled" honest without a cron job
    q = (request.GET.get("q") or "").strip()
    status_f = (request.GET.get("status") or "").strip()
    category_f = (request.GET.get("category") or "").strip()
    type_f = (request.GET.get("type") or "").strip()

    all_articles = NewsArticle.objects.select_related(
        "category", "author", "created_by"
    ).prefetch_related("schools")

    counts = {
        "total": all_articles.count(),
        "published": all_articles.filter(status="published").count(),
        "draft": all_articles.filter(status="draft").count(),
        "scheduled": all_articles.filter(status="scheduled").count(),
        "archived": all_articles.filter(status="archived").count(),
    }
    recent = list(
        all_articles.order_by("-updated_at").exclude(status="archived")[:5]
    )

    articles = all_articles
    if q:
        articles = articles.filter(
            Q(headline__icontains=q)
            | Q(summary__icontains=q)
            | Q(body__icontains=q)
            | Q(tags__icontains=q)
            | Q(source_name__icontains=q)
            | Q(category__name__icontains=q)
        )
    if status_f in dict(NewsArticle.STATUS_CHOICES):
        articles = articles.filter(status=status_f)
    if type_f in dict(NewsArticle.CONTENT_TYPES):
        articles = articles.filter(content_type=type_f)
    if category_f:
        articles = articles.filter(category__slug=category_f)

    articles = articles.order_by("-updated_at")

    paginator = Paginator(articles, 20)
    page = paginator.get_page(request.GET.get("page"))

    qs = "&".join(
        f"{k}={v}" for k, v in {
            "q": q, "status": status_f, "category": category_f, "type": type_f,
        }.items() if v
    )

    return render(request, "communication/news_admin.html", {
        "active": "news",
        "counts": counts,
        "recent": recent,
        "page": page,
        "categories": NewsCategory.objects.filter(is_active=True),
        "filters": {"q": q, "status": status_f, "category": category_f, "type": type_f},
        "qs": qs,
        "status_choices": NewsArticle.STATUS_CHOICES,
        "type_choices": NewsArticle.CONTENT_TYPES,
        "editors": NewsEditor.objects.select_related("user").order_by("user__username"),
        "news_users": User.objects.filter(
            role__in=("admin", "teacher", "ceo", "super_admin"), is_active=True
        ).order_by("username")[:200],
    })


# ─────────────────────────────────────────────────────────────────────────────
# CONTROL TOWER — composer (create / edit / preview)
# ─────────────────────────────────────────────────────────────────────────────

def _compose_context(**overrides):
    ctx = {
        "active": "news",
        "categories": NewsCategory.objects.filter(is_active=True),
        "schools": School.objects.order_by("name"),
        "status_choices": NewsArticle.STATUS_CHOICES,
        "type_choices": NewsArticle.CONTENT_TYPES,
        "audience_roles": NewsArticle.AUDIENCE_ROLES,
        "audience_scopes": NewsArticle.AUDIENCE_SCOPES,
        "errors": [],
        "form": {},
        "preselected_schools": set(),
    }
    ctx.update(overrides)
    return ctx


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


@news_editor_required
def news_compose(request):
    if request.method == "POST":
        data, errors = _clean_payload(request)
        if errors:
            return render(request, "communication/news_compose.html", _compose_context(
                errors=errors, form=request.POST, article=None,
            ))
        article = NewsArticle(
            author=request.user, created_by=request.user,
        )
        _apply(request, article, data)
        _log(request, article, f"Created news article '{article.headline}'", "create")
        if article.status == "published":
            messages.success(request, "Story published to the News Centre.")
        elif article.status == "scheduled":
            messages.success(
                request,
                f"Scheduled for {article.scheduled_at:%d %b %Y, %H:%M}.",
            )
        else:
            messages.success(request, "Draft saved — readers cannot see it yet.")
        return redirect("module_communication:news_admin")

    return render(request, "communication/news_compose.html", _compose_context(article=None))


@news_editor_required
def news_edit(request, pk):
    article = get_object_or_404(NewsArticle, pk=pk)
    if request.method == "POST":
        data, errors = _clean_payload(request)
        if errors:
            return render(request, "communication/news_compose.html", _compose_context(
                errors=errors, form=request.POST, article=article,
                preselected_schools={str(pk) for pk in article.schools.values_list("pk", flat=True)},
            ))
        was_published = bool(article.published_at)
        _apply(request, article, data)
        _log(request, article, f"Updated news article '{article.headline}'", "update")
        if article.status == "published" and not was_published:
            messages.success(request, "Story updated and published.")
        else:
            messages.success(request, "Story updated.")
        return redirect("module_communication:news_admin")

    return render(request, "communication/news_compose.html", _compose_context(
        article=article,
        preselected_schools={str(pk) for pk in article.schools.values_list("pk", flat=True)},
        form={
            "headline": article.headline,
            "summary": article.summary,
            "body": article.body,
            "content_type": article.content_type,
            "category_id": article.category_id or "",
            "tags": article.tags,
            "source_name": article.source_name,
            "source_url": article.source_url,
            "source_published_at": _iso(article.source_published_at),
            "byline": article.byline,
            "editor_note": article.editor_note,
            "image_caption": article.image_caption,
            "image_attribution": article.image_attribution,
            "audience_role": article.audience_role,
            "audience_scope": article.audience_scope,
            "status": article.status,
            "scheduled_at": _iso(article.scheduled_at),
            "published_at": _iso(article.published_at),
            "is_featured": article.is_featured,
            "is_important": article.is_important,
            "notify_audience": article.notify_audience,
        },
    ))


@require_POST
@news_editor_required
def news_preview_body(request):
    """Sanitise a draft body and return it for the composer preview pane.

    The server does the cleaning, so the preview shows exactly what readers
    will get while never trusting client-side markup.
    """
    return JsonResponse({"html": sanitize_html(request.POST.get("body", ""))})


@news_editor_required
def news_preview(request, pk):
    """Editor-only preview — never reachable by ordinary readers."""
    article = get_object_or_404(
        NewsArticle.objects.select_related("category", "author"), pk=pk
    )
    related = NewsArticle.objects.live().filter(
        category=article.category
    ).exclude(pk=article.pk)[:3] if article.category_id else NewsArticle.objects.none()
    return render(request, "communication/news_detail.html", {
        "article": article,
        "related": related,
        "preview": True,
        "is_bookmarked": False,
        "is_read": False,
        "back_url": reverse("module_communication:news_admin"),
        "back_label": "← Back to News Centre",
    })


# ─────────────────────────────────────────────────────────────────────────────
# CONTROL TOWER — workflow actions
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
@news_editor_required
def news_action(request, pk, action):
    article = get_object_or_404(NewsArticle, pk=pk)

    if action == "publish":
        was = article.status
        article.status = "published"
        article.published_at = article.published_at or timezone.now()
        article.scheduled_at = None
        article.save()
        notified = notify_audience(article)
        _log(request, article, f"Published news article '{article.headline}'", "update")
        messages.success(
            request,
            "Story is live in the News Centre."
            + (f" {notified} reader{'s' if notified != 1 else ''} notified." if notified else ""),
        )

    elif action == "unpublish":
        article.status = "draft"
        article.save(update_fields=["status", "updated_at"])
        _log(request, article, f"Unpublished news article '{article.headline}'", "update")
        messages.warning(request, "Story moved back to draft — it is no longer visible to readers.")

    elif action == "archive":
        article.status = "archived"
        article.save(update_fields=["status", "updated_at"])
        _log(request, article, f"Archived news article '{article.headline}'", "update")
        messages.success(request, "Story archived. Nothing was deleted — restore it any time.")

    elif action == "restore":
        # Restoring never auto-republishes: an editor confirms by publishing.
        article.status = "draft"
        article.scheduled_at = None
        article.save(update_fields=["status", "scheduled_at", "updated_at"])
        _log(request, article, f"Restored news article '{article.headline}'", "update")
        messages.success(request, "Story restored as a draft. Publish it when you are ready.")

    elif action == "delete":
        if article.status != "draft":
            messages.error(
                request,
                "Only drafts can be deleted. Published stories are archived so the editorial history is kept.",
            )
            return redirect("module_communication:news_admin")
        _log(request, article, f"Deleted draft '{article.headline}'", "delete")
        article.delete()
        messages.success(request, "Draft deleted.")

    else:
        messages.error(request, "Unknown action.")

    return redirect(request.META.get("HTTP_REFERER") or "module_communication:news_admin")


# ─────────────────────────────────────────────────────────────────────────────
# CONTROL TOWER — categories & editorial access
# ─────────────────────────────────────────────────────────────────────────────

@require_POST
@news_editor_required
def news_category_manage(request):
    action = request.POST.get("action", "")
    if action == "add":
        name = plain_text(request.POST.get("name", ""), 120)
        description = plain_text(request.POST.get("description", ""), 255)
        if not name:
            messages.error(request, "Give the category a name.")
        elif NewsCategory.objects.filter(name__iexact=name).exists():
            messages.error(request, "That category already exists.")
        else:
            NewsCategory.objects.create(
                name=name, description=description,
                sort_order=NewsCategory.objects.count() + 1,
            )
            messages.success(request, f"Category '{name}' added.")
    elif action == "toggle":
        cat = get_object_or_404(NewsCategory, pk=request.POST.get("category_id"))
        cat.is_active = not cat.is_active
        cat.save(update_fields=["is_active"])
        messages.success(
            request,
            f"Category '{cat.name}' is now {'active' if cat.is_active else 'hidden'}.",
        )
    elif action == "delete":
        cat = get_object_or_404(NewsCategory, pk=request.POST.get("category_id"))
        if cat.articles.exists():
            messages.error(request, "That category still has stories — reassign them first.")
        else:
            cat.delete()
            messages.success(request, "Category removed.")
    return redirect("module_communication:news_categories")


@news_editor_required
def news_categories(request):
    cats = NewsCategory.objects.annotate(n=Count("articles")).order_by("sort_order", "name")
    return render(request, "communication/news_categories.html", {
        "active": "news",
        "categories": cats,
    })


@require_POST
@news_editor_required
def news_editor_grant(request):
    """Grant or revoke editorial access for a named user (CT only)."""
    if not is_control_tower(request.user):
        messages.error(request, "Only Control Tower staff can change editorial access.")
        return redirect("module_communication:news_admin")
    user = get_object_or_404(User, pk=request.POST.get("user_id"))
    if user.pk == request.user.pk:
        messages.error(request, "You already have editorial access.")
        return redirect("module_communication:news_admin")
    editor, created = NewsEditor.objects.get_or_create(
        user=user, defaults={"granted_by": request.user}
    )
    if not created and request.POST.get("action") == "revoke":
        editor.delete()
        messages.success(request, f"Editorial access revoked for {user.username}.")
    else:
        messages.success(
            request,
            f"Editorial access granted to {user.username}." if created
            else f"{user.username} already has editorial access.",
        )
    return redirect("module_communication:news_admin")


# ─────────────────────────────────────────────────────────────────────────────
# READER — landing page
# ─────────────────────────────────────────────────────────────────────────────

@news_reader_required
def news_home(request):
    finalize_due_stories()  # scheduled stories publish themselves on arrival
    user = request.user
    base = reader_articles(user)

    q = (request.GET.get("q") or "").strip()
    category_f = (request.GET.get("category") or "").strip()
    period_f = (request.GET.get("period") or "").strip()
    type_f = (request.GET.get("type") or "").strip()
    featured_f = request.GET.get("featured") == "1"
    searching = bool(q or category_f or period_f or type_f or featured_f)

    now = timezone.now()
    results = base
    if q:
        results = results.filter(
            Q(headline__icontains=q)
            | Q(summary__icontains=q)
            | Q(body__icontains=q)
            | Q(tags__icontains=q)
            | Q(source_name__icontains=q)
            | Q(category__name__icontains=q)
        )
    if category_f:
        results = results.filter(category__slug=category_f)
    if type_f in dict(NewsArticle.CONTENT_TYPES):
        results = results.filter(content_type=type_f)
    if featured_f:
        results = results.filter(is_featured=True)
    if period_f in ("7", "30", "365"):
        results = results.filter(
            published_at__gte=now - timezone.timedelta(days=int(period_f))
        )

    featured = list(base.filter(is_featured=True)[:3])
    featured_ids = [a.pk for a in featured]
    important = list(
        base.filter(is_important=True).exclude(pk__in=featured_ids)[:4]
    )
    important_ids = [a.pk for a in important]

    listing = results.exclude(pk__in=featured_ids + important_ids) if not searching else results
    paginator = Paginator(listing, NEWS_PAGE_SIZE)
    page = paginator.get_page(request.GET.get("page"))

    # Category rail with live counts (only stories the reader can see)
    categories = list(
        NewsCategory.objects.filter(is_active=True, articles__isnull=False)
        .annotate(live_n=Count("articles", filter=Q(articles__in=base)))
        .filter(live_n__gt=0)
        .order_by("sort_order", "name")
    )

    bookmarked = set()
    if user.is_authenticated:
        bookmarked = set(
            NewsBookmark.objects.filter(user=user).values_list("article_id", flat=True)
        )
    qs = "&".join(
        f"{k}={v}" for k, v in {
            "q": q, "category": category_f, "period": period_f, "type": type_f,
            "featured": "1" if featured_f else "",
        }.items() if v
    )
    for a in list(featured) + important + list(page):
        a.is_bookmarked = a.pk in bookmarked

    return render(request, "communication/news_home.html", {
        "featured": featured,
        "lead": featured[0] if featured else None,
        "featured_rest": featured[1:],
        "important": important,
        "page": page,
        "categories": categories,
        "searching": searching,
        "filters": {"q": q, "category": category_f, "period": period_f,
                    "type": type_f, "featured": featured_f},
        "type_choices": NewsArticle.CONTENT_TYPES,
        "qs": qs,
        "has_news": base.exists(),
        "bookmark_count": len(bookmarked),
        "is_editor": can_edit_news(user),
    })


@news_reader_required
def news_detail(request, slug):
    user = request.user
    article = get_object_or_404(
        NewsArticle.objects.select_related("category", "author"),
        slug=slug,
    )
    # Server-side gate: unpublished / archived / wrong audience → 404, so a
    # changed URL or guessed slug never leaks a draft.
    if not reader_articles(user).filter(pk=article.pk).exists():
        raise Http404("No news story matches the given URL.")

    NewsRead.objects.get_or_create(user=user, article=article)
    is_bookmarked = NewsBookmark.objects.filter(user=user, article=article).exists()

    related = []
    if article.category_id:
        related = list(
            reader_articles(user)
            .filter(category=article.category)
            .exclude(pk=article.pk)[:3]
        )

    return render(request, "communication/news_detail.html", {
        "article": article,
        "related": related,
        "preview": False,
        "is_bookmarked": is_bookmarked,
        "is_read": NewsRead.objects.filter(user=user, article=article).exists(),
        "back_url": reverse("module_communication:news_home"),
        "back_label": "← News Centre",
    })


@news_reader_required
def news_cover(request, pk):
    """Stream an article's picture to a reader.

    The card and article page used to link to ``/media/…`` directly. That
    path is served by a separate route, and a proxy or a cached 404 there
    leaves the picture blank while the record still holds it. Serving the
    bytes from the app keeps the picture with the story it belongs to.
    """
    article = get_object_or_404(NewsArticle, pk=pk)
    if not (reader_articles(request.user).filter(pk=article.pk).exists()
            or can_edit_news(request.user)):
        raise Http404("No news story matches the given URL.")
    field = article.featured_image
    try:
        with field.open("rb") as handle:
            payload = handle.read()
    except (ValueError, OSError):
        raise Http404("This story has no picture.")
    suffix = os.path.splitext(field.name)[1].lower()
    response = HttpResponse(payload, content_type={
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(suffix, "image/jpeg"))
    response["Cache-Control"] = "private, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@news_reader_required
def news_bookmarks(request):
    user = request.user
    rows = NewsBookmark.objects.filter(user=user).select_related(
        "article", "article__category"
    ).order_by("-created_at")
    live_ids = set(reader_articles(user).values_list("pk", flat=True))
    saved, expired = [], []
    for row in rows:
        row.article.is_bookmarked = True
        (saved if row.article.pk in live_ids else expired).append(row.article)
    return render(request, "communication/news_bookmarks.html", {
        "saved": saved,
        "expired": expired,
        "is_editor": can_edit_news(user),
    })


@require_POST
@news_reader_required
def news_toggle_bookmark(request, pk):
    user = request.user
    article = get_object_or_404(NewsArticle, pk=pk)
    if not reader_articles(user).filter(pk=article.pk).exists():
        raise Http404("No news story matches the given URL.")
    _b, created = NewsBookmark.objects.get_or_create(user=user, article=article)
    if not created:
        _b.delete()
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"saved": created})
    return redirect(request.META.get("HTTP_REFERER") or "module_communication:news_home")
