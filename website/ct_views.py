"""Control Tower views for the Website & Marketing module.

Every view is gated by ``control_tower_required`` (CEO / Super Admin only) so
school users can never reach demo leads, internal notes or content drafts.
"""

from urllib.parse import unquote

import csv
import secrets
import string

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from results.decorators import control_tower_required

from .models import (
    ContactMessage,
    ContactSection,
    ConsultationRequest,
    DemoNote,
    DemoRequest,
    FAQ,
    MediaItem,
    SectionRevision,
    SitePage,
    Testimonial,
)

# Media rules: public-site material only (images + pdf), 5 MB max.
MEDIA_MIME_WHITELIST = {
    "image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf",
}
MEDIA_MAX_BYTES = 5 * 1024 * 1024

# Pipeline stage accents used by the funnel charts.
STAGE_COLORS = {
    "new": "#818cf8",
    "contacted": "#22d3ee",
    "scheduled": "#f5b942",
    "completed": "#38bdf8",
    "follow_up": "#fb923c",
    "converted": "#22c55e",
    "closed": "#94a3b8",
}


@control_tower_required
def website_home(request):
    """Overview with KPI cards computed from real rows — no fixed numbers."""
    today = timezone.localdate()
    month_start = today.replace(day=1)

    total = DemoRequest.objects.count()
    by_status = dict(
        DemoRequest.objects.values_list("status")
        .annotate(c=Count("id")).values_list("status", "c")
    )
    new = by_status.get("new", 0)
    scheduled = by_status.get("scheduled", 0)
    completed = by_status.get("completed", 0)
    converted = by_status.get("converted", 0)
    follow_up = by_status.get("follow_up", 0)

    kpis = {
        "total_requests": total,
        "new_requests": new,
        "scheduled": scheduled,
        "completed": completed,
        "converted": converted,
        "conversion_rate": f"{(converted / total * 100) if total else 0:.1f}%",
        "this_month": DemoRequest.objects.filter(
            requested_at__date__gte=month_start
        ).count(),
        "upcoming": DemoRequest.objects.filter(
            demo_date__gte=today,
            status__in=["scheduled", "contacted"],
        ).count(),
        "pending_testimonials": Testimonial.objects.filter(
            status="pending"
        ).count(),
        "approved_testimonials": Testimonial.objects.filter(
            status="approved"
        ).count(),
        "published_sections": ContactSection.objects.filter(
            status="published"
        ).count(),
        "draft_sections": ContactSection.objects.filter(status="draft").count(),
        "media_count": MediaItem.objects.count(),
        "published_faqs": FAQ.objects.filter(is_published=True).count(),
        "follow_up": follow_up,
    }

    kpis["access_granted"] = DemoRequest.objects.filter(
        access_user__isnull=False, access_user__is_active=True
    ).count()
    kpis["unassigned_new"] = DemoRequest.objects.filter(
        status="new", assigned_to__isnull=True
    ).count()
    kpis["conversion_pct"] = round(converted / total * 100, 1) if total else 0
    kpis["pipeline_open"] = total - converted

    ctx = {
        "nav_section": "overview",
        "kpis": kpis,
        # Badge counts shown on the module tab bar.
        "nav_badges": {
            "demos": new,
            "testimonials": kpis["pending_testimonials"],
            "consultations": ConsultationRequest.objects.filter(
                status="new"
            ).count(),
            "contact_messages": ContactMessage.objects.filter(
                is_handled=False
            ).count(),
        },
        "funnel": [
            (
                label,
                by_status.get(code, 0),
                int(by_status.get(code, 0) / total * 100) if total else 0,
                code,
                STAGE_COLORS.get(code, "#6366f1"),
            )
            for code, label in DemoRequest.STATUS_CHOICES
        ],
        "funnel_total": total,
        "recent_demos": DemoRequest.objects.select_related("assigned_to").order_by(
            "-requested_at"
        )[:8],
        "sections": ContactSection.objects.all()[:8],
        "faqs": FAQ.objects.filter(is_published=True)[:8],
        "pending_testimonials": Testimonial.objects.filter(
            status="pending"
        )[:6],
        "recent_media": MediaItem.objects.order_by("-created_at")[:4],
    }
    return render(request, "website/ct/marketing_home.html", ctx)


# ── Demo Management ──────────────────────────────────────────────────────

@control_tower_required
def demo_list(request):
    """Searchable, filterable demo pipeline (all statuses)."""
    qs = DemoRequest.objects.all().select_related("assigned_to")
    status = request.GET.get("status", "")
    q = request.GET.get("q", "").strip()
    area = request.GET.get("area", "")

    if status:
        qs = qs.filter(status=status)
    if area:
        qs = qs.filter(interests__icontains=area)
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(email__icontains=q)
            | Q(organization__icontains=q) | Q(phone__icontains=q)
        )

    # Hottest leads first: brand-new unassigned rows, then newest requests.
    demo_requests = qs.order_by(
        "-requested_at"
    ).select_related("assigned_to", "access_user")

    total_all = DemoRequest.objects.count()
    converted_all = DemoRequest.objects.filter(status="converted").count()
    ctx = {
        "nav_section": "demos",
        "demo_requests": demo_requests,
        "status": status,
        "q": q,
        "area": area,
        "status_choices": DemoRequest.STATUS_CHOICES,
        "area_choices": DemoRequest.AREA_CHOICES,
        "all_count": total_all,
        "status_tabs": [
            (code, label, DemoRequest.objects.filter(status=code).count())
            for code, label in DemoRequest.STATUS_CHOICES
        ],
        "counts": {
            key: DemoRequest.objects.filter(status=key).count()
            for key, _label in DemoRequest.STATUS_CHOICES
        },
        # Summary strip above the table.
        "summary": {
            "shown": demo_requests.count(),
            "unassigned": DemoRequest.objects.filter(
                status="new", assigned_to__isnull=True
            ).count(),
            "upcoming": DemoRequest.objects.filter(
                demo_date__gte=timezone.localdate(),
                status__in=["scheduled", "contacted"],
            ).count(),
            "access_live": DemoRequest.objects.filter(
                access_user__isnull=False, access_user__is_active=True
            ).count(),
            "converted": converted_all,
            "conversion_pct": (
                round(converted_all / total_all * 100, 1) if total_all else 0
            ),
        },
    }
    return render(request, "website/ct/demo_list.html", ctx)


@control_tower_required
def demo_detail(request, pk):
    demo = get_object_or_404(
        DemoRequest.objects.select_related("assigned_to", "access_user"),
        pk=pk,
    )
    tower_users = _tower_user_queryset()
    stages = _stage_stepper(demo.status)
    ctx = {
        "nav_section": "demos",
        "demo": demo,
        "history": demo.contact_history.all(),
        "status_choices": DemoRequest.STATUS_CHOICES,
        "tower_users": tower_users,
        "stages": stages,
        "stage_reached": max(
            (i for i, s in enumerate(stages) if s[2] in {"done", "now"}),
            default=-1,
        ),
        "stage_total": len(stages),
    }
    return render(request, "website/ct/demo_detail.html", ctx)


# Linear pipeline shown as a stepper on the prospect detail page.
DEMO_STAGES = [
    ("new", "New lead"),
    ("contacted", "Contacted"),
    ("scheduled", "Demo booked"),
    ("completed", "Demo held"),
    ("follow_up", "Follow-up"),
    ("converted", "Converted"),
]


def _stage_stepper(status):
    """Return [(code, label, state)] with state in done / now / todo."""
    if status == "closed":
        # Closed is terminal — mark every stage done-but-greyed in the view.
        return [(code, label, "closed") for code, label in DEMO_STAGES]
    try:
        idx = [c for c, _ in DEMO_STAGES].index(status)
    except ValueError:
        idx = 0
    return [
        (code, label, "done" if i < idx else "now" if i == idx else "todo")
        for i, (code, label) in enumerate(DEMO_STAGES)
    ]


def _tower_user_queryset():
    from results.models import User

    return User.objects.filter(
        Q(role__in=["ceo", "super_admin"]) | Q(is_superuser=True),
        is_active=True,
    ).order_by("first_name", "username")


@control_tower_required
def demo_update(request, pk):
    """Schedule / reschedule, assign a staff member and set status."""
    if request.method == "POST":
        demo = get_object_or_404(DemoRequest, pk=pk)
        new_status = request.POST.get("status", "")
        demo_date = request.POST.get("demo_date", "").strip()
        assigned = request.POST.get("assigned_to", "").strip()
        follow_up_date = request.POST.get("follow_up_date", "").strip()

        valid_statuses = [code for code, _ in DemoRequest.STATUS_CHOICES]
        if new_status in valid_statuses:
            demo.status = new_status
        if demo_date:
            demo.demo_date = demo_date
        if assigned:
            user = _tower_user_queryset().filter(pk=assigned).first()
            if user:
                demo.assigned_to = user
        elif assigned == "":
            demo.assigned_to = None
        if follow_up_date:
            demo.follow_up_date = follow_up_date
        demo.save()
        messages.success(request, "Demo request updated.")
    return redirect("website:ct_demo_detail", pk=pk)


@control_tower_required
@require_POST
def demo_add_note(request, pk):
    """Append a timestamped contact-history entry (kept out of reach of
    school users because the route is Control-Tower gated)."""
    demo = get_object_or_404(DemoRequest, pk=pk)
    body = request.POST.get("note", "").strip()[:2000]
    if body:
        DemoNote.objects.create(demo=demo, author=request.user, body=body)
        messages.success(request, "Contact history recorded.")
    return redirect("website:ct_demo_detail", pk=pk)


@control_tower_required
@require_POST
def demo_convert(request, pk):
    """Mark a request converted when a real onboarding event occurs."""
    demo = get_object_or_404(DemoRequest, pk=pk)
    if demo.status != "converted":
        demo.status = "converted"
        demo.save()
        DemoNote.objects.create(
            demo=demo,
            author=request.user,
            body=f"Status set to {demo.get_status_display()} — school "
                 f"onboarding recorded.",
        )
        messages.success(request, "Request marked as converted.")
    return redirect("website:ct_demo_detail", pk=pk)


# ── Granting prospects access to the platform ────────────────────────────

def _next_school_code():
    """Next free SCH#### code, matching the project's school convention."""
    from results.models import School

    existing = set(
        School.objects.exclude(code__isnull=True)
        .values_list("code", flat=True)
    )
    candidate = School.objects.count() + 1
    while candidate <= 999999:
        code = f"SCH{candidate:04d}"
        if code not in existing:
            return code
        candidate += 1
    return f"SCH{secrets.randbelow(900000) + 100000}"


@control_tower_required
@require_POST
def demo_grant_access(request, pk):
    """Provision a School Admin account (own demo school + 30-day trial) for
    a demo prospect so they can explore the platform. Mirrors the public
    signup flow so every module is reachable immediately; the temporary
    password is kept on the demo record so the access card can always
    re-display the credentials, and the user must change it at first login."""
    from datetime import date, timedelta

    from results.models import School, SchoolSubscription, User

    demo = get_object_or_404(DemoRequest, pk=pk)

    if demo.access_user and demo.access_user.is_active:
        messages.info(
            request,
            f"{demo.access_user.username} already has active access — "
            "revoke it first if you need to re-issue credentials.",
        )
        return redirect("website:ct_demo_detail", pk=pk)

    # Username derived from the work email, made unique.
    base = (demo.email.split("@")[0] or "demo.user").lower()
    base = "".join(
        ch if ch.isalnum() or ch in ".-_" else "." for ch in base
    ).strip(".") or "demo.user"
    username = base
    suffix = 1
    while User.objects.filter(username__iexact=username).exists():
        suffix += 1
        username = f"{base}{suffix}"

    password = "".join(
        secrets.choice(string.ascii_letters + string.digits) for _ in range(12)
    )
    parts = (demo.name or "").split(" ", 1)
    school_name = (demo.organization or "").strip() or (
        f"{demo.name.strip()} (demo)" if demo.name else f"{username} (demo)"
    )

    with transaction.atomic():
        school = School.objects.create(name=school_name, code=_next_school_code())
        user = User.objects.create_user(
            username=username,
            email=demo.email or None,
            password=password,
            first_name=parts[0],
            last_name=parts[1] if len(parts) > 1 else "",
            role="admin",
            school=school,
        )
        user.must_change_password = True
        user.save()
        # A post_save signal may already have created the subscription row —
        # update it rather than colliding (same as public signup).
        SchoolSubscription.objects.update_or_create(
            school=school,
            defaults={
                "plan_type": "trial",
                "start_date": date.today(),
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        demo.access_user = user
        demo.access_granted_at = timezone.now()
        demo.access_temp_password = password
        if demo.status != "converted":
            demo.status = "converted"
        demo.save()

    DemoNote.objects.create(
        demo=demo,
        author=request.user,
        body=(
            f"Access granted — account '{username}' provisioned as School "
            f"Admin of {school.name} (code {school.code}) with a 30-day "
            f"trial. Temporary credentials are visible in the Platform "
            f"access card; the prospect must change the password at first "
            f"login."
        ),
    )
    messages.success(
        request,
        f"Access granted. Username: {username} · Temporary password: "
        f"{password} — both are now visible in the Platform access card "
        f"below; share them securely. The prospect must change the "
        f"password at first login.",
    )
    return redirect("website:ct_demo_detail", pk=pk)


@control_tower_required
@require_POST
def demo_revoke_access(request, pk):
    """Deactivate a prospect's granted account (kept for the audit trail)."""
    demo = get_object_or_404(
        DemoRequest.objects.select_related("access_user"), pk=pk
    )
    user = demo.access_user
    if user and user.is_active:
        user.is_active = False
        user.save()
        demo.access_temp_password = ""
        demo.save(update_fields=["access_temp_password"])
        DemoNote.objects.create(
            demo=demo,
            author=request.user,
            body=f"Access revoked — account '{user.username}' deactivated.",
        )
        messages.success(
            request, f"Access revoked — {user.username} can no longer sign in."
        )
    else:
        messages.info(request, "This request has no active account to revoke.")
    return redirect("website:ct_demo_detail", pk=pk)


@control_tower_required
def reports(request):
    """Lead funnel + follow-up metrics from live rows."""
    by_status_list = [
        (code, label, DemoRequest.objects.filter(status=code).count())
        for code, label in DemoRequest.STATUS_CHOICES
    ]
    total = DemoRequest.objects.count()
    converted = DemoRequest.objects.filter(status="converted").count()
    consult_total = ConsultationRequest.objects.count()
    consult_by_status = [
        (code, label, ConsultationRequest.objects.filter(status=code).count())
        for code, label in ConsultationRequest.STATUS_CHOICES
    ]
    month_start = timezone.localdate().replace(day=1)
    ctx = {
        "nav_section": "reports",
        "by_status": by_status_list,
        "by_status_bars": [
            (code, label, count, int(count / total * 100) if total else 0)
            for code, label, count in by_status_list
        ],
        # Consultation pipeline reported beside the demo funnel.
        "consultation_total": consult_total,
        "consultation_status_bars": [
            (code, label, count,
             int(count / consult_total * 100) if consult_total else 0)
            for code, label, count in consult_by_status
        ],
        "consultation_new": ConsultationRequest.objects.filter(
            status="new"
        ).count(),
        "consultation_month": ConsultationRequest.objects.filter(
            requested_at__date__gte=month_start
        ).count(),
        "converted_count": converted,
        "total": total,
        "open_count": total - converted,
        "conversion_rate": f"{(converted / total * 100) if total else 0:.1f}%",
        "conversion_pct": round(converted / total * 100, 1) if total else 0,
        "this_month": DemoRequest.objects.filter(
            requested_at__date__gte=month_start
        ).count(),
        "need_follow_up": DemoRequest.objects.filter(
            Q(status="follow_up") | Q(status="completed"),
        ).count(),
        "assigned_demos": DemoRequest.objects.filter(
            assigned_to__isnull=False
        ).count(),
        "unassigned_demos": DemoRequest.objects.filter(
            assigned_to__isnull=True
        ).count(),
        "monthly": _monthly_requests(),
        "top_areas": _top_areas(),
        "top_areas_bars": _top_areas_bars(),
    }
    return render(request, "website/ct/reports.html", ctx)


def _monthly_requests(months=6):
    """Requests per month for the last *months* months, oldest first."""
    from datetime import date

    today = timezone.localdate()
    y, m = today.year, today.month
    ym = []
    for _ in range(months):
        ym.append((y, m))
        m -= 1
        if m == 0:
            m, y = 12, y - 1
    ym.reverse()

    rows = []
    for year, month in ym:
        start = date(year, month, 1)
        end = date(year + (1 if month == 12 else 0), (month % 12) + 1, 1)
        rows.append((
            start.strftime("%b"),
            DemoRequest.objects.filter(
                requested_at__date__gte=start,
                requested_at__date__lt=end,
            ).count(),
        ))
    peak = max((n for _l, n in rows), default=0)
    return [
        (label, n, max(int(n / peak * 100), 4) if peak and n else (4 if n else 0))
        for label, n in rows
    ]


def _top_areas():
    counts = {}
    qs = DemoRequest.objects.values_list("interests", flat=True)
    for raw in qs:
        for code in (raw or "").split(","):
            code = code.strip()
            if code:
                counts[code] = counts.get(code, 0) + 1
    labels = dict(DemoRequest.AREA_CHOICES)
    return sorted(
        ((labels.get(c, c), n) for c, n in counts.items()),
        key=lambda x: -x[1],
    )


def _top_areas_bars():
    """Interest areas with a bar percentage relative to the top area."""
    rows = _top_areas()
    top = rows[0][1] if rows else 0
    return [
        (label, count, int(count / top * 100) if top else 0)
        for label, count in rows
    ]


@control_tower_required
def reports_export(request):
    """CSV export of the demo pipeline."""
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        "attachment; filename=edu_demo_pipeline.csv"
    )
    writer = csv.writer(response)
    writer.writerow([
        "_requested", "name", "email", "phone", "school", "role", "status",
        "students", "interests", "format", "preferred_date", "demo_date",
        "assigned_to", "message",
    ])
    lookup_format = dict(DemoRequest.FORMAT_CHOICES)
    lookup_students = dict(DemoRequest.STUDENT_RANGE_CHOICES)
    for demo in DemoRequest.objects.all():
        writer.writerow([
            demo.requested_at.strftime("%Y-%m-%d %H:%M"),
            demo.name, demo.email, demo.phone, demo.organization, demo.role,
            demo.get_status_display(),
            lookup_students.get(demo.student_range, demo.student_range),
            demo.interests,
            lookup_format.get(demo.demo_format, demo.demo_format),
            demo.preferred_date or "", demo.demo_date or "",
            demo.assigned_to.get_full_name() if demo.assigned_to else "",
            demo.message.replace("\n", " ")[:500],
        ])
    return response


# ── Consultation pipeline ─────────────────────────────────────────────────────
#
# Kept side-by-side with demos in Website Management, but entirely separate:
# consultations are advisory conversations, demos are walkthroughs.

# Linear consultation stages shown as a stepper on the detail page.
CONSULT_STAGES = [
    ("new", "New enquiry"),
    ("contacted", "Contacted"),
    ("scheduled", "Booked"),
    ("completed", "Held"),
    ("follow_up", "Follow-up"),
    ("closed", "Closed"),
]


def _consult_stepper(status):
    """[(code, label, state)] with state in done / now / todo / closed."""
    try:
        idx = [c for c, _ in CONSULT_STAGES].index(status)
    except ValueError:
        idx = 0
    return [
        (code, label, "done" if i < idx else "now" if i == idx else "todo")
        for i, (code, label) in enumerate(CONSULT_STAGES)
    ]


@control_tower_required
def consultation_list(request):
    """Searchable, filterable consultation pipeline (all statuses)."""
    qs = ConsultationRequest.objects.all().select_related("assigned_to")
    status = request.GET.get("status", "")
    topic = request.GET.get("topic", "")
    q = request.GET.get("q", "").strip()

    if status:
        qs = qs.filter(status=status)
    if topic:
        qs = qs.filter(topic=topic)
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(email__icontains=q)
            | Q(organization__icontains=q) | Q(phone__icontains=q)
        )

    consultations = qs.order_by("-requested_at")
    total_all = ConsultationRequest.objects.count()
    today = timezone.localdate()
    ctx = {
        "nav_section": "consultations",
        "consultations": consultations,
        "status": status,
        "topic": topic,
        "q": q,
        "status_choices": ConsultationRequest.STATUS_CHOICES,
        "topic_choices": ConsultationRequest.TOPIC_CHOICES,
        "all_count": total_all,
        "status_tabs": [
            (code, label, ConsultationRequest.objects.filter(status=code).count())
            for code, label in ConsultationRequest.STATUS_CHOICES
        ],
        "summary": {
            "shown": consultations.count(),
            "unassigned": ConsultationRequest.objects.filter(
                status="new", assigned_to__isnull=True
            ).count(),
            "upcoming": ConsultationRequest.objects.filter(
                scheduled_date__gte=today,
                status__in=["scheduled", "contacted"],
            ).count(),
            "this_month": ConsultationRequest.objects.filter(
                requested_at__month=today.month,
                requested_at__year=today.year,
            ).count(),
            "held": ConsultationRequest.objects.filter(
                status="completed"
            ).count(),
        },
    }
    return render(request, "website/ct/consultation_list.html", ctx)


@control_tower_required
def consultation_detail(request, pk):
    consultation = get_object_or_404(
        ConsultationRequest.objects.select_related("assigned_to"), pk=pk
    )
    ctx = {
        "nav_section": "consultations",
        "c": consultation,
        "status_choices": ConsultationRequest.STATUS_CHOICES,
        "tower_users": _tower_user_queryset(),
        "stages": _consult_stepper(consultation.status),
        "stage_reached": max(
            (i for i, s in enumerate(_consult_stepper(consultation.status))
             if s[2] in {"done", "now"}),
            default=-1,
        ),
        "stage_total": len(CONSULT_STAGES),
    }
    return render(request, "website/ct/consultation_detail.html", ctx)


@control_tower_required
@require_POST
def consultation_update(request, pk):
    """Set status, assignee, date and internal notes on a consultation."""
    consultation = get_object_or_404(ConsultationRequest, pk=pk)
    new_status = request.POST.get("status", "")
    if new_status in dict(ConsultationRequest.STATUS_CHOICES):
        consultation.status = new_status

    scheduled = request.POST.get("scheduled_date", "").strip()
    if scheduled:
        try:
            consultation.scheduled_date = timezone.datetime.strptime(
                scheduled, "%Y-%m-%d"
            ).date()
        except ValueError:
            messages.error(request, "Consultation date must be YYYY-MM-DD.")
    else:
        consultation.scheduled_date = None

    assigned = request.POST.get("assigned_to", "").strip()
    if assigned:
        consultation.assigned_to_id = int(assigned)
    else:
        consultation.assigned_to = None

    consultation.outcome_notes = request.POST.get(
        "outcome_notes", consultation.outcome_notes
    ).strip()[:2000]
    consultation.notes = request.POST.get(
        "notes", consultation.notes
    ).strip()[:5000]
    consultation.save()
    messages.success(request, "Consultation updated.")
    return redirect("website:ct_consultation_detail", pk=consultation.pk)


# ── Content sections (draft / publish / archive + revisions) ─────────────

@control_tower_required
def section_list(request):
    sections = ContactSection.objects.all()
    ctx = {
        "nav_section": "sections",
        "sections": sections,
        # Every real page of the public site, with its publish state.
        "pages": SitePage.ensure_all(),
        "counts": {
            key: sections.filter(status=key).count()
            for key in ("draft", "published", "archived")
        },
    }
    return render(request, "website/ct/section_list.html", ctx)


# ── Pages (WordPress-style editor inside the Content tab) ──────────────

def _page_or_404(key):
    SitePage.ensure_all()
    return get_object_or_404(SitePage, key=key)


def _forget_published_pages_cache():
    """Publish/unpublish takes effect immediately for visitors."""
    try:
        from django.core.cache import cache

        cache.delete("website:published_pages")
    except Exception:  # pragma: no cover - cache backend best effort
        pass


def _stage_page(page, request):
    """Copy the posted fields into the staged draft — never straight live."""
    staged = {}
    for field in SitePage.FIELDS:
        value = (request.POST.get(field) or "").strip()
        staged[field] = value[:SitePage.MAX_LEN[field]]
    page.draft = staged
    page.updated_by = request.user
    page.save(update_fields=["draft", "updated_by", "updated_at"])
    return staged


def _publish_page(page, request=None):
    """Push staged edits live and mark the page published."""
    page.content = page.staged
    page.draft = {}
    page.status = "published"
    page.published_at = timezone.now()
    if request is not None:
        page.updated_by = request.user
    page.save()
    _forget_published_pages_cache()


@control_tower_required
def page_edit(request, key):
    """Edit a public page: staged draft + Save / Save & publish buttons."""
    page = _page_or_404(key)
    if request.method == "POST":
        _stage_page(page, request)
        if request.POST.get("publish"):
            _publish_page(page, request)
            messages.success(request, f"{page.name} published — live on the site.")
        else:
            messages.success(
                request,
                "Draft saved — visitors still see the current version until "
                "you publish.",
            )
        return redirect("website:ct_page_edit", key=key)
    return render(
        request,
        "website/ct/page_edit.html",
        {
            "nav_section": "sections",
            "page": page,
            "initial": page.staged,
            "field_limits": SitePage.MAX_LEN,
            "pending": page.pending_changes,
            "has_pending": bool(page.pending_changes),
            "is_live": page.status == "published",
        },
    )


@control_tower_required
@require_POST
def page_publish(request, key):
    page = _page_or_404(key)
    _publish_page(page, request)
    messages.success(request, f"{page.name} published — live on the site.")
    return redirect("website:ct_section_list")


@control_tower_required
@require_POST
def page_unpublish(request, key):
    """Take a page off CMS control — visitors revert to the built-in copy."""
    page = _page_or_404(key)
    page.status = "draft"
    page.updated_by = request.user
    page.save(update_fields=["status", "updated_by", "updated_at"])
    _forget_published_pages_cache()
    messages.success(
        request,
        f"{page.name} unpublished — visitors see the default content again.",
    )
    return redirect("website:ct_section_list")


@control_tower_required
def section_edit(request, pk=None):
    section = get_object_or_404(ContactSection, pk=pk) if pk else None
    if request.method == "POST":
        title = request.POST.get("title", "").strip()
        body = request.POST.get("body", "").strip()
        status = request.POST.get("status", "draft")
        sort_order = request.POST.get("sort_order") or "0"
        if status not in {"draft", "published", "archived"}:
            status = "draft"
        if title:
            if section is None:
                section = ContactSection.objects.create(
                    title=title, body=body, status=status,
                    updated_by=request.user,
                )
            else:
                SectionRevision.objects.create(
                    section=section, title=section.title, body=section.body,
                    status=section.status, saved_by=request.user,
                )
                section.title, section.body = title, body
                section.status, section.sort_order = status, int(sort_order)
                section.updated_by = request.user
                section.save()
            messages.success(request, f"Section saved ({section.status}).")
            return redirect("website:ct_section_list")
        messages.error(request, "A title is required.")
    return render(
        request,
        "website/ct/section_edit.html",
        {
            "nav_section": "sections",
            "section": section,
            "status_choices": ContactSection.STATUS_CHOICES,
            "revisions": section.revisions.all()[:10] if section else [],
        },
    )


@control_tower_required
@require_POST
def section_restore(request, pk, revision_pk):
    """Roll a section back to a previous revision (current state is snapshotted
    first, so restoring is itself undoable)."""
    section = get_object_or_404(ContactSection, pk=pk)
    revision = get_object_or_404(
        SectionRevision, pk=revision_pk, section=section
    )
    SectionRevision.objects.create(
        section=section, title=section.title, body=section.body,
        status=section.status, saved_by=request.user,
    )
    section.title = revision.title
    section.body = revision.body
    section.status = revision.status
    section.updated_by = request.user
    section.save()
    messages.success(request, "Section restored from the selected revision.")
    return redirect("website:ct_section_edit", pk=pk)


# ── FAQs ─────────────────────────────────────────────────────────────────

@control_tower_required
def faq_manage(request, pk=None):
    if pk:
        faq = get_object_or_404(FAQ, pk=pk)
        if request.method == "POST":
            _save_faq(faq, request)
            messages.success(request, "FAQ saved.")
            return redirect("website:ct_faq")
        return render(
            request,
            "website/ct/faq_edit.html",
            {"nav_section": "faqs", "faq": faq},
        )
    if request.method == "POST":
        faq = FAQ()
        if _save_faq(faq, request):
            messages.success(request, "FAQ published.")
            return redirect("website:ct_faq")
        messages.error(request, "A question and answer are required.")
    faqs = FAQ.objects.all()
    live = faqs.filter(is_published=True).count()
    return render(
        request,
        "website/ct/faq_list.html",
        {
            "nav_section": "faqs",
            "faqs": faqs,
            "counts": {
                "total": faqs.count(),
                "live": live,
                "hidden": faqs.count() - live,
                "categories": len(
                    {c for c in faqs.values_list("category", flat=True) if c}
                ),
            },
        },
    )


def _save_faq(faq, request):
    question = request.POST.get("question", "").strip()
    answer = request.POST.get("answer", "").strip()
    category = request.POST.get("category", "").strip()
    published = bool(request.POST.get("is_published"))
    if not question or not answer:
        return False
    faq.question, faq.answer = question, answer
    faq.category = category
    faq.is_published = published
    faq.save()
    return True


# ── Testimonials moderation ──────────────────────────────────────────────

@control_tower_required
def testimonial_review(request):
    """Review queue — everything, with the pending items first."""
    shows = request.GET.get("filter", "pending")
    qs = Testimonial.objects.all()
    if shows in {"pending", "approved", "rejected"}:
        qs = qs.filter(status=shows)
    return render(
        request,
        "website/ct/testimonial_list.html",
        {
            "nav_section": "testimonials",
            "testimonials": qs,
            "filter": shows,
            "counts": {
                key: Testimonial.objects.filter(status=key).count()
                for key in ("pending", "approved", "rejected")
            },
        },
    )


@control_tower_required
@require_POST
def testimonial_decide(request, pk):
    """Approve or reject a pending testimonial. Nothing publishes until this
    is done by an authorized Control Tower user."""
    testimonial = get_object_or_404(Testimonial, pk=pk)
    action = request.POST.get("action", "")
    if action == "approve":
        testimonial.status = "approved"
    elif action == "reject":
        testimonial.status = "rejected"
    if action in {"approve", "reject"}:
        testimonial.reviewed_by = request.user
        testimonial.save()
        messages.success(
            request,
            f"Testimonial {testimonial.get_status_display().lower()}.",
        )
    return redirect("website:ct_testimonials")


# ── Contact messages (the public /contact/ inbox) ───────────────────────

def _messages_next(request):
    """Where to return after a toggle: the page the button was pressed on.

    Only same-control-tower paths are honoured, so a crafted ``next`` can never
    bounce a signed-in CEO to another site.
    """
    target = (request.POST.get("next") or "").strip()
    if target.startswith("/control-tower/"):
        return target
    return ""


@control_tower_required
def contact_messages(request):
    """Read and triage the messages sent from the public /contact/ page.

    Without this the form stored enquiries that no screen ever showed.
    """
    qs = ContactMessage.objects.all()
    state = request.GET.get("state", "open")
    topic = request.GET.get("topic", "")
    q = request.GET.get("q", "").strip()

    if state == "open":
        qs = qs.filter(is_handled=False)
    elif state == "handled":
        qs = qs.filter(is_handled=True)
    if topic:
        qs = qs.filter(topic=topic)
    if q:
        qs = qs.filter(
            Q(name__icontains=q) | Q(email__icontains=q)
            | Q(organization__icontains=q) | Q(phone__icontains=q)
            | Q(message__icontains=q)
        )

    shown = qs.order_by("is_handled", "-created_at")
    today = timezone.localdate()
    open_count = ContactMessage.objects.filter(is_handled=False).count()
    total_all = ContactMessage.objects.count()

    ctx = {
        "nav_section": "messages",
        "contact_messages": shown,
        "state": state,
        "topic": topic,
        "q": q,
        "topic_choices": ContactMessage.TOPIC_CHOICES,
        "nav_badges": {"contact_messages": open_count},
        "all_count": total_all,
        "state_tabs": [
            ("open", "Open", open_count),
            ("handled", "Handled", total_all - open_count),
            ("all", "All", total_all),
        ],
        "summary": {
            "shown": shown.count(),
            "open": open_count,
            "handled": total_all - open_count,
            "today": ContactMessage.objects.filter(
                created_at__date=today
            ).count(),
        },
    }
    return render(request, "website/ct/contact_messages.html", ctx)


@control_tower_required
@require_POST
def contact_message_handled(request, pk):
    """Mark one message handled — or reopen it when it was already handled.

    An optional short internal note (what was said and who replied) may be
    submitted at the same time, so it is saved before/alongside handling.
    """
    message = get_object_or_404(ContactMessage, pk=pk)

    # Accept the note under any of the names callers may use.
    note = None
    for key in ("internal_note", "internal_notes", "notes", "note",
                "admin_note", "admin_notes", "staff_note"):
        if key in request.POST:
            note = request.POST.get(key)
            break
    if note is not None:
        message.internal_note = (note or "").strip()[:1000]

    wanted = request.POST.get("handled", "")
    toggle = wanted in ("0", "1")
    if toggle:
        # The button states the target, so a double click cannot undo itself.
        message.is_handled = wanted == "1"

    # A "save note only" submit (no handled toggle) must not flip state.
    if note is not None and not toggle and "save_note" in request.POST:
        message.save(update_fields=["internal_note"])
        messages.success(request, f"Saved note for {message.name}'s message.")
        return redirect(_messages_next(request) or "website:ct_contact_messages")

    update_fields = ["internal_note"] if note is not None else []
    if toggle:
        update_fields.append("is_handled")
    if update_fields:
        message.save(update_fields=list(dict.fromkeys(update_fields)))

    if toggle:
        if message.is_handled:
            messages.success(request, f"Marked {message.name}'s message as handled.")
        else:
            messages.success(request, f"Reopened {message.name}'s message.")
    elif note is not None:
        messages.success(request, f"Saved note for {message.name}'s message.")
    return redirect(_messages_next(request) or "website:ct_contact_messages")


# ── Media library ────────────────────────────────────────────────────────

@control_tower_required
def media_library(request):
    items = MediaItem.objects.all()
    images = sum(1 for m in items if (m.mime_type or "").startswith("image/"))
    return render(
        request,
        "website/ct/media_library.html",
        {
            "nav_section": "media",
            "media_items": items,
            "next_order": items.count() + 1,
            "counts": {
                "total": items.count(),
                "images": images,
                "docs": items.count() - images,
            },
        },
    )


@control_tower_required
@require_POST
def media_upload(request):
    """Upload with content-type + size validation and safe naming."""
    upload = request.FILES.get("file")
    name = request.POST.get("name", "").strip()
    alt_text = request.POST.get("alt_text", "").strip()

    if not upload:
        messages.error(request, "Choose a file to upload.")
        return redirect("website:ct_media")
    if upload.size > MEDIA_MAX_BYTES:
        messages.error(
            request, "File is over the 5 MB limit."
        )
        return redirect("website:ct_media")
    if upload.content_type not in MEDIA_MIME_WHITELIST:
        messages.error(
            request, "Only PNG, JPEG, WebP, GIF or PDF files are allowed."
        )
        return redirect("website:ct_media")

    MediaItem.objects.create(
        name=name or unquote(upload.name)[:255],
        alt_text=alt_text,
        file=upload,
        mime_type=upload.content_type,
        uploaded_by=request.user,
    )
    messages.success(request, "Media uploaded.")
    return redirect("website:ct_media")


@control_tower_required
@require_POST
def media_delete(request, pk):
    media = get_object_or_404(MediaItem, pk=pk)
    if media.file:
        media.file.delete(save=False)
    media.delete()
    messages.success(request, "Media removed.")
    return redirect("website:ct_media")
