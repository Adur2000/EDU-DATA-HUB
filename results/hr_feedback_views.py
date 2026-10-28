"""Central HR — Suggestions & Feedback inbox.

Every submission from the Teacher Portal and the Parent Portal lands here as
the *same* ``SuggestionFeedback`` row (no copies), and every action goes
through :mod:`results.hr_feedback` so the event history, the audit trail and
the notifications stay consistent.

Access rules enforced server-side:

* ``can_manage_hr`` (``require_perm``) — plain officers run the inbox.
* Confidential / sensitive submissions are additionally restricted to school
  admins, so an officer granted HR access for ordinary feedback cannot read a
  confidential workplace concern.
* Internal notes are only ever rendered for HR, never for a submitter.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import hr_feedback as fb
from .audit import EVENT_TYPE_UPDATE, log_event
from .models import (
    FeedbackSettings,
    StaffDepartment,
    SuggestionFeedback,
)
from .views import get_school, require_perm

#: Statuses the inbox offers in its filter (all model statuses are listed).
_ALL_STATUSES = SuggestionFeedback.STATUSES
_ALL_PRIORITIES = SuggestionFeedback.PRIORITIES
_PAGE_SIZE = 15

#: Submitting a confidential concern is an HR-only act: school admins only.
def _is_admin(user):
    return bool(
        user and user.is_authenticated
        and (user.is_superuser or getattr(user, "role", "") in
             ("admin", "ceo", "super_admin"))
    )


def _base_queryset(user, school):
    """School-scoped rows; confidential ones only for admins."""
    qs = SuggestionFeedback.objects.filter(school=school).select_related(
        "submitted_by", "assigned_to", "related_child",
        "related_department", "responded_by",
    )
    if not _is_admin(user):
        qs = qs.exclude(sensitivity__in=("confidential", "sensitive"))
    return qs


def _apply_filters(qs, params):
    """GET → queryset. Every filter is server-side and school-scoped."""
    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(reference__icontains=q)
            | Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(category__icontains=q)
        )
    for key, field in (
        ("source", "source_portal"),
        ("category", "category"),
        ("status", "status"),
        ("priority", "priority"),
        ("kind", "kind"),
    ):
        value = (params.get(key) or "").strip()
        if value:
            qs = qs.filter(**{field: value})
    officer = (params.get("officer") or "").strip()
    if officer == "none":
        qs = qs.filter(assigned_to__isnull=True)
    elif officer:
        qs = qs.filter(assigned_to_id=officer)
    date_from = (params.get("from") or "").strip()
    date_to = (params.get("to") or "").strip()
    try:
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)
    except (ValueError, TypeError):
        # A malformed date in the querystring must not 500 the inbox.
        pass
    return qs


def _keep_filters(params):
    copy = params.copy()
    copy.pop("page", None)
    return copy.urlencode()


# ───────────────────────────────────────────────────────────────────────────
# Inbox
# ───────────────────────────────────────────────────────────────────────────
@login_required
@require_perm("can_manage_hr")
def hr_feedback_inbox(request):
    school = get_school(request.user)
    qs = _base_queryset(request.user, school)
    qs = _apply_filters(qs, request.GET)
    if (request.GET.get("mine") or "") == "1" and request.user.pk:
        qs = qs.filter(assigned_to=request.user)

    stats = fb.hr_inbox_stats(school, qs)
    page = Paginator(qs.order_by("-created_at"), _PAGE_SIZE).get_page(
        request.GET.get("page")
    )

    categories = sorted(
        set(fb.settings_for(school).teacher_category_list
            + fb.settings_for(school).parent_category_list)
    ) if school else []
    categories = sorted(
        set(qs.values_list("category", flat=True).exclude(category=""))
        | set(categories)
    )

    return render(request, "results/hr_feedback.html", {
        "active": "feedback",
        "title": "💬 Suggestions & Feedback",
        "page": page,
        "stats": stats,
        "categories": categories,
        "sources": SuggestionFeedback.SOURCES,
        "statuses": _ALL_STATUSES,
        "priorities": _ALL_PRIORITIES,
        "kinds": SuggestionFeedback._meta.get_field("kind").choices,
        "officers": fb.eligible_officers(school),
        "filters": request.GET,
        "querystring": _keep_filters(request.GET),
        "is_admin": _is_admin(request.user),
    })


# ───────────────────────────────────────────────────────────────────────────
# Detail
# ───────────────────────────────────────────────────────────────────────────
@login_required
@require_perm("can_manage_hr")
def hr_feedback_detail(request, pk):
    school = get_school(request.user)
    # Confidential rows are invisible to non-admin officers: filtering the
    # queryset first means they get a 404, never a 403 that leaks existence.
    sub = get_object_or_404(_base_queryset(request.user, school), pk=pk)

    cfg = fb.settings_for(school)
    officers = fb.eligible_officers(school)
    can_see_internals = fb.can_see_full(request.user, sub)

    return render(request, "results/hr_feedback_detail.html", {
        "active": "feedback",
        "title": sub.reference,
        "sub": sub,
        "notes": sub.internal_notes.select_related("author")
        if can_see_internals else [],
        "events": sub.events.select_related("actor"),
        "officers": officers,
        "departments": StaffDepartment.objects.filter(
            school=school, is_active=True
        ).order_by("name"),
        "categories": sorted(
            set(cfg.teacher_category_list + cfg.parent_category_list)
        ) if cfg else [],
        "statuses": _ALL_STATUSES,
        "priorities": _ALL_PRIORITIES,
        "visibilities": SuggestionFeedback.VISIBILITIES,
        "can_see_internals": can_see_internals,
        "is_admin": _is_admin(request.user),
        "back_url": "/hr/feedback/",
    })


@login_required
@require_perm("can_manage_hr")
def hr_feedback_attachment(request, pk):
    """Authorised download of a submission's attachment.

    Files live under MEDIA_ROOT like the rest of the app, but this endpoint
    is the only link the inbox emits: it re-checks school, role and the
    confidential gate before streaming anything back."""
    import os

    from django.http import FileResponse, Http404

    school = get_school(request.user)
    sub = get_object_or_404(_base_queryset(request.user, school), pk=pk)
    if not sub.attachment:
        raise Http404("No attachment")
    path = sub.attachment.path
    if not os.path.exists(path):
        raise Http404("Attachment missing")
    return FileResponse(
        open(path, "rb"),
        as_attachment=True,
        filename=os.path.basename(path),
    )


# ───────────────────────────────────────────────────────────────────────────
# Actions (POST only)
# ───────────────────────────────────────────────────────────────────────────
@login_required
@require_perm("can_manage_hr")
def hr_feedback_update(request, pk):
    if request.method != "POST":
        return redirect("hr_feedback_inbox")
    school = get_school(request.user)
    sub = get_object_or_404(_base_queryset(request.user, school), pk=pk)
    action = (request.POST.get("action") or "").strip()
    back = request.POST.get("next") or f"/hr/feedback/{sub.pk}/"

    def _fail(exc):
        messages.error(request, str(exc))
        return redirect(back)

    try:
        if action == "assign":
            officer_id = request.POST.get("officer_id")
            officer = None
            if officer_id:
                officer = fb.User.objects.filter(pk=officer_id).first()
            if officer is None:
                return _fail("Choose an authorised HR officer.")
            fb.assign(
                sub, officer, request.user,
                reason=(request.POST.get("reason") or "").strip(),
                request=request,
            )
            messages.success(
                request, f"{sub.reference} assigned to "
                f"{officer.get_full_name() or officer.username}."
            )
        elif action == "status":
            fb.set_status(
                sub, request.POST.get("status"), request.user,
                reason=(request.POST.get("reason") or "").strip(),
                request=request,
            )
            messages.success(request, f"{sub.reference} updated.")
        elif action == "priority":
            fb.set_priority(
                sub, request.POST.get("priority"), request.user, request=request
            )
            messages.success(request, f"{sub.reference} priority updated.")
        elif action == "category":
            fb.set_category(
                sub, request.POST.get("category"), request.user, request=request
            )
            messages.success(request, f"{sub.reference} recategorised.")
        elif action == "clarify":
            fb.request_clarification(
                sub, request.user, request.POST.get("question"), request=request
            )
            messages.success(
                request, "Clarification requested — the submitter has been notified."
            )
        elif action == "note":
            if not fb.can_see_full(request.user, sub):
                return _fail("You are not authorised to add internal notes.")
            fb.add_internal_note(
                sub, request.user, request.POST.get("body"), request=request
            )
            messages.success(request, "Internal note added.")
        elif action == "respond":
            fb.respond(
                sub, request.user, request.POST.get("text"),
                visibility=request.POST.get("visibility") or "full",
                request=request,
            )
            messages.success(request, f"Response sent on {sub.reference}.")
        elif action == "resolve":
            fb.resolve(
                sub, request.user, request.POST.get("summary"), request=request
            )
            messages.success(request, f"{sub.reference} resolved.")
        elif action == "reopen":
            fb.reopen(
                sub, request.user, request.POST.get("reason"), request=request
            )
            messages.success(request, f"{sub.reference} reopened.")
        elif action == "escalate":
            sub.priority = "urgent" if sub.priority != "urgent" else sub.priority
            fb.set_priority(sub, "urgent", request.user, request=request)
            fb.set_status(sub, "escalated", request.user, request=request)
            messages.success(request, f"{sub.reference} escalated.")
        else:
            return _fail("Unknown action.")
    except ValueError as exc:
        return _fail(exc)

    return redirect(back)


# ───────────────────────────────────────────────────────────────────────────
# Workflow / HR settings (school admins only — separation of duties)
# ───────────────────────────────────────────────────────────────────────────
@login_required
@require_perm("can_manage_hr")
def hr_feedback_settings(request):
    school = get_school(request.user)
    if not _is_admin(request.user):
        messages.error(
            request,
            "Workflow configuration is restricted to school administrators.",
        )
        return redirect("hr_feedback_inbox")
    cfg = fb.settings_for(school)
    officers = list(fb.eligible_officers(school)) if school else []

    if request.method == "POST":
        cfg.teacher_categories = [
            line.strip() for line in
            (request.POST.get("teacher_categories") or "").splitlines()
            if line.strip()
        ]
        cfg.parent_categories = [
            line.strip() for line in
            (request.POST.get("parent_categories") or "").splitlines()
            if line.strip()
        ]
        try:
            cfg.response_days = max(int(request.POST.get("response_days") or 7), 1)
            cfg.escalation_days = max(
                int(request.POST.get("escalation_days") or 14), 1
            )
        except (TypeError, ValueError):
            return _settings_error(request, "Deadlines must be whole numbers.")
        cfg.parent_see_response = request.POST.get("parent_see_response") == "on"
        cfg.parent_see_progress = request.POST.get("parent_see_progress") == "on"

        rules = {}
        for category in cfg.teacher_category_list + cfg.parent_category_list:
            raw = request.POST.get(f"route_{category}") or ""
            if raw.isdigit():
                officer = fb.User.objects.filter(pk=int(raw)).first()
                if officer and fb._valid_assignee(school, officer):
                    rules[category] = int(raw)
        cfg.routing_rules = rules
        cfg.save()
        log_event(
            request.user, school,
            "Updated Suggestions & Feedback workflow settings",
            action_type=EVENT_TYPE_UPDATE, module="hr",
            model_name="FeedbackSettings", object_id=cfg.pk,
            details=f"{len(rules)} routing rule(s)",
            request=request,
        )
        messages.success(request, "Workflow settings saved.")
        return redirect("hr_feedback_settings")

    return render(request, "results/hr_feedback_settings.html", {
        "active": "settings",
        "title": "⚙️ HR Workflow Settings",
        "cfg": cfg,
        "officers": officers,
        "teacher_categories": "\n".join(cfg.teacher_category_list),
        "parent_categories": "\n".join(cfg.parent_category_list),
        "routing": cfg.routing_rules or {},
        "routing_rows": [
            {"category": cat,
             "selected": str((cfg.routing_rules or {}).get(cat) or "")}
            for cat in cfg.teacher_category_list
        ],
    })


def _settings_error(request, text):
    messages.error(request, text)
    return redirect("hr_feedback_settings")