"""Report an issue from a school, and track every issue in Control Tower."""
from datetime import timedelta
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from results.decorators import control_tower_required

from .models import Issue, IssueEvent

#: Roles that may report for a school.
REPORT_ROLES = ("admin", "group_admin", "ceo", "super_admin")
#: First response target, in hours, by severity.
RESPONSE_HOURS = {"critical": 1, "high": 4, "medium": 24, "low": 48}


def school_admin_required(view):
    """Only a school admin (or the platform owner) may report for a school."""
    @wraps(view)
    @login_required
    def inner(request, *args, **kwargs):
        user = request.user
        allowed = (user.is_superuser
                   or (getattr(user, "school_id", None)
                       and getattr(user, "role", "") in REPORT_ROLES))
        if not allowed:
            messages.error(request, "Only a school admin can report an issue.")
            return redirect("dashboard")
        return view(request, *args, **kwargs)
    return inner


def _school(request):
    return getattr(request.user, "school", None)


def _device(request):
    agent = (request.META.get("HTTP_USER_AGENT") or "")[:200]
    return agent


def _plan_name(school):
    try:
        from results.models import SchoolSubscription
        sub = SchoolSubscription.objects.filter(school=school).first()
        plan = getattr(sub, "plan", None) if sub else None
        return getattr(plan, "name", "") or (sub.plan_name if sub else "") or ""
    except Exception:
        return ""


def _notify_reporter(issue, title, body):
    """Put a message in the reporter's notification feed."""
    try:
        from modules.communication.models import Notification
        Notification.objects.create(
            school=issue.school, user=issue.reporter, title=title[:255],
            body=body[:2000], notification_type="info",
            action_url=reverse("issues:my_issues"))
        return True
    except Exception:
        return False


# ── school side ──────────────────────────────────────────────────────────────
@school_admin_required
def report(request):
    school = _school(request)
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        trying = (request.POST.get("trying") or "").strip()
        happened = (request.POST.get("happened") or "").strip()
        expected = (request.POST.get("expected") or "").strip()
        severity = (request.POST.get("severity") or "medium").strip()
        if severity not in dict(Issue.SEVERITY):
            severity = "medium"
        if not title or not trying or not happened:
            messages.error(
                request, "Add a title, what you tried and what happened.")
        else:
            issue = Issue.objects.create(
                school=school, reporter=request.user, title=title[:200],
                trying=trying, happened=happened, expected=expected,
                severity=severity,
                page_url=(request.POST.get("page_url") or "")[:300],
                device=_device(request), plan=_plan_name(school)[:100],
                screenshot=request.FILES.get("screenshot") or "")
            IssueEvent.objects.create(
                issue=issue, author=request.user, kind="report",
                body=f"Reported from {issue.page_url or 'the dashboard'}.")
            messages.success(
                request,
                f"Thank you. Your report is {issue.reference}. "
                "Control Tower has it now.")
            return redirect("issues:my_issues")
    recent = Issue.objects.filter(school=school).order_by("-created_at")[:5]
    return render(request, "issues/report.html", {
        "recent": recent,
        "severities": Issue.SEVERITY,
        "page_url": request.GET.get("page") or request.META.get("HTTP_REFERER", ""),
        "plan": _plan_name(school),
        "device": _device(request),
    })


@school_admin_required
@require_GET
def my_issues(request):
    school = _school(request)
    issues = Issue.objects.filter(school=school).select_related("reporter")
    return render(request, "issues/my_issues.html", {
        "issues": issues,
        "open_count": issues.filter(status__in=Issue.OPEN_STATUSES).count(),
    })


# ── Control Tower ────────────────────────────────────────────────────────────
def _ct_issues(request):
    qs = Issue.objects.select_related("school", "reporter", "assigned_to")
    q = (request.GET.get("q") or "").strip()
    status = request.GET.get("status") or "open"
    severity = request.GET.get("severity") or ""
    school_id = request.GET.get("school") or ""
    if q:
        qs = qs.filter(Q(reference__icontains=q) | Q(title__icontains=q)
                       | Q(school__name__icontains=q))
    if status == "open":
        qs = qs.filter(status__in=Issue.OPEN_STATUSES)
    elif status in dict(Issue.STATUS):
        qs = qs.filter(status=status)
    if severity in dict(Issue.SEVERITY):
        qs = qs.filter(severity=severity)
    if school_id.isdigit():
        qs = qs.filter(school_id=int(school_id))
    return qs, {"q": q, "status": status, "severity": severity,
                "school": school_id}


@control_tower_required
@require_GET
def ct_dashboard(request):
    issues, filters = _ct_issues(request)
    now = timezone.now()
    open_qs = Issue.objects.filter(status__in=Issue.OPEN_STATUSES)
    past_target = 0
    for issue in open_qs:
        limit = now - timedelta(hours=RESPONSE_HOURS.get(issue.severity, 24))
        if issue.first_response_at is None and issue.created_at < limit:
            past_target += 1
    # Average first response in hours, computed in Python for SQLite safety.
    gaps = [
        (i.first_response_at - i.created_at).total_seconds() / 3600
        for i in Issue.objects.filter(first_response_at__isnull=False)
    ]
    avg_hours = round(sum(gaps) / len(gaps), 1) if gaps else None
    from results.models import School
    return render(request, "issues/ct_dashboard.html", {
        "issues": issues[:200],
        "filters": filters,
        "stats": {
            "open": open_qs.count(),
            "critical": open_qs.filter(severity="critical").count(),
            "past_target": past_target,
            "avg_hours": avg_hours,
        },
        "schools": School.objects.order_by("name"),
        "statuses": Issue.STATUS,
        "severities": Issue.SEVERITY,
        "active": "issues",
    })


@control_tower_required
@require_GET
def ct_detail(request, pk):
    issue = get_object_or_404(
        Issue.objects.select_related("school", "reporter", "assigned_to"), pk=pk)
    from django.contrib.auth import get_user_model
    staff = get_user_model().objects.filter(
        Q(is_superuser=True) | Q(role__in=("ceo", "super_admin"))).order_by("username")
    return render(request, "issues/ct_detail.html", {
        "issue": issue,
        "events": issue.events.select_related("author"),
        "statuses": Issue.STATUS,
        "staff": staff,
        "active": "issues",
    })


@control_tower_required
@require_POST
def ct_action(request, pk, action):
    issue = get_object_or_404(Issue, pk=pk)
    body = (request.POST.get("body") or "").strip()
    now = timezone.now()

    if action == "reply":
        if not body:
            messages.error(request, "Write the reply first.")
            return redirect("issues:ct_detail", pk=issue.pk)
        IssueEvent.objects.create(issue=issue, author=request.user,
                                  kind="reply", body=body)
        if issue.first_response_at is None:
            issue.first_response_at = now
        issue.status = "waiting"
        issue.save(update_fields=["status", "first_response_at", "updated_at"])
        _notify_reporter(
            issue, f"Reply on {issue.reference}",
            f"{body}\n\n— EduData Hub support")
        messages.success(request, "Reply sent to the school.")

    elif action == "internal":
        if not body:
            messages.error(request, "Write the note first.")
            return redirect("issues:ct_detail", pk=issue.pk)
        IssueEvent.objects.create(issue=issue, author=request.user,
                                  kind="internal", body=body)
        messages.success(request, "Internal note saved. The school cannot see it.")

    elif action == "status":
        value = (request.POST.get("status") or "").strip()
        if value not in dict(Issue.STATUS):
            messages.error(request, "Choose a status.")
            return redirect("issues:ct_detail", pk=issue.pk)
        issue.status = value
        issue.resolved_at = now if value == "resolved" else None
        issue.save(update_fields=["status", "resolved_at", "updated_at"])
        IssueEvent.objects.create(
            issue=issue, author=request.user, kind="status",
            body=f"Status set to {issue.get_status_display()}.")
        messages.success(request, "Status updated.")

    elif action == "assign":
        from django.contrib.auth import get_user_model
        user_id = (request.POST.get("user") or "").strip()
        person = get_user_model().objects.filter(pk=user_id).first() if user_id.isdigit() else None
        issue.assigned_to = person
        issue.save(update_fields=["assigned_to", "updated_at"])
        IssueEvent.objects.create(
            issue=issue, author=request.user, kind="assign",
            body=f"Assigned to {issue.assigned_name or 'nobody'}.")
        messages.success(request, "Assignment saved.")

    elif action == "notify":
        text = body or "We are looking at your report and will update you soon."
        if _notify_reporter(issue, f"Update on {issue.reference}", text):
            IssueEvent.objects.create(
                issue=issue, author=request.user, kind="notify", body=text)
            messages.success(request, "The reporter was notified.")
        else:
            messages.error(request, "Could not send the notification.")

    else:
        messages.error(request, "Unknown action.")
    return redirect("issues:ct_detail", pk=issue.pk)


@control_tower_required
@require_GET
def ct_export(request):
    import csv
    from django.http import HttpResponse
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="issues.csv"'
    writer = csv.writer(response)
    writer.writerow(["Reference", "School", "Issue", "Severity", "Status",
                     "Reporter", "Created", "First response", "Resolved"])
    for issue in Issue.objects.select_related("school", "reporter"):
        writer.writerow([
            issue.reference, issue.school.name, issue.title,
            issue.get_severity_display(), issue.get_status_display(),
            issue.reporter_name, issue.created_at.isoformat(),
            issue.first_response_at.isoformat() if issue.first_response_at else "",
            issue.resolved_at.isoformat() if issue.resolved_at else "",
        ])
    return response
