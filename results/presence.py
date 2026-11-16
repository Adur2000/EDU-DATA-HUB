"""Read-only presence snapshots for the Control Tower.

``ActiveUserMiddleware`` writes one ``ActiveSession`` heartbeat per signed-in
browser session. A person is "online" when that heartbeat is recent; an older
heartbeat is shown as offline with the time they were last active. This module
never invents a status: every row comes from a real session row plus the
unified audit trail for the module they last touched.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Count, Max, Q
from django.utils import timezone
from django.utils.timesince import timesince

from . import audit
from .models import ActiveSession, AuditLog

#: A heartbeat older than this means the browser is no longer actively used.
ONLINE_WINDOW = timedelta(minutes=5)
#: How far back the live board looks for recent sessions.
RECENT_WINDOW = timedelta(hours=24)


def _initials(user):
    name = user.get_full_name() or user.username or "?"
    parts = [part for part in name.split() if part]
    return "".join(part[0] for part in parts[:2]).upper() or "?"


def _role_label(user):
    try:
        return user.get_role_display()
    except Exception:
        return (getattr(user, "role", "") or "User").replace("_", " ").title()


def live_snapshot(*, school_id=None, role="", status="", query="", limit=300):
    """Return the live board rows and cumulative presence totals."""
    now = timezone.now()
    online_cutoff = now - ONLINE_WINDOW
    recent_cutoff = now - RECENT_WINDOW

    sessions = ActiveSession.objects.filter(last_activity__gte=recent_cutoff)
    if school_id:
        sessions = sessions.filter(user__school_id=school_id)
    if role:
        sessions = sessions.filter(user__role=role)
    if query:
        sessions = sessions.filter(
            Q(user__username__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__email__icontains=query)
        )

    summaries = list(
        sessions.values("user_id")
        .annotate(last_activity=Max("last_activity"), session_count=Count("id"))
        .order_by("-last_activity")
    )
    user_ids = [row["user_id"] for row in summaries]
    User = get_user_model()
    users = {user.pk: user for user in User.objects.filter(pk__in=user_ids).select_related("school")}

    # One latest session per person for their current page/module.
    latest = {}
    for session in sessions.filter(user_id__in=user_ids).order_by("user_id", "-last_activity", "-id"):
        latest.setdefault(session.user_id, session)

    modules = {}
    for user_id, module in (
        AuditLog.objects.filter(user_id__in=user_ids, timestamp__gte=recent_cutoff)
        .exclude(module="")
        .values_list("user_id", "module")
    ):
        modules.setdefault(user_id, set()).add(module)

    rows = []
    for summary in summaries:
        user = users.get(summary["user_id"])
        if user is None:
            continue
        last_activity = summary["last_activity"]
        session = latest.get(user.pk)
        is_online = last_activity >= online_cutoff
        touched = sorted(modules.get(user.pk, set()))
        last_module = (session.module if session and session.module else
                       (touched[-1] if touched else ""))
        rows.append({
            "user_id": user.pk,
            "name": user.get_full_name() or user.username,
            "username": user.username,
            "initials": _initials(user),
            "role": getattr(user, "role", "") or "",
            "role_label": _role_label(user),
            "school": user.school.name if user.school else "Control Tower",
            "school_id": user.school_id,
            "is_online": is_online,
            "status": "online" if is_online else "offline",
            "last_activity": last_activity,
            "last_active_iso": timezone.localtime(last_activity).isoformat(),
            "last_active_display": f"{timesince(last_activity, now)} ago",
            "last_active_clock": timezone.localtime(last_activity).strftime("%d %b · %H:%M"),
            "session_count": summary["session_count"],
            "module": last_module,
            "module_label": audit.module_label(last_module) if last_module else "—",
            "modules_touched": [audit.module_label(module) for module in touched],
            "modules_count": len(touched),
            "path": session.path if session else "",
            "ip_address": session.ip_address if session and session.ip_address else "",
        })

    all_rows = rows
    online_rows = [row for row in all_rows if row["is_online"]]
    if status == "online":
        rows = online_rows
    elif status == "offline":
        rows = [row for row in all_rows if not row["is_online"]]

    online_sessions = ActiveSession.objects.filter(
        last_activity__gte=online_cutoff, user_id__in=user_ids,
    )
    if school_id:
        online_sessions = online_sessions.filter(user__school_id=school_id)
    if role:
        online_sessions = online_sessions.filter(user__role=role)
    if query:
        online_sessions = online_sessions.filter(
            Q(user__username__icontains=query)
            | Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__email__icontains=query)
        )

    schools = {row["school_id"] for row in online_rows if row["school_id"]}
    roles = {}
    for row in rows:
        roles[row["role_label"]] = roles.get(row["role_label"], 0) + 1
    role_breakdown = [
        {"label": label, "count": count}
        for label, count in sorted(roles.items(), key=lambda item: (-item[1], item[0]))
    ]

    return {
        "rows": rows[:limit],
        "total_rows": len(rows),
        "online_users": len(online_rows),
        "offline_users": sum(1 for row in all_rows if not row["is_online"]),
        "active_today": len(all_rows),
        "active_schools": len(schools),
        "active_sessions": online_sessions.count(),
        "role_breakdown": role_breakdown,
        "generated_at": now,
        "generated_at_iso": timezone.localtime(now).isoformat(),
        "generated_at_clock": timezone.localtime(now).strftime("%H:%M:%S"),
    }
