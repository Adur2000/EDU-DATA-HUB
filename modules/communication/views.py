"""
Module 5: Advanced Communication & Alerts System — Views
Function-based, school-scoped, gated with @login_required + @subscription_required.
AJAX polling used for real-time message refresh (no WebSocket dependency).
"""
import json
import logging
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.db.models import Count, Max, Q
from django.db.models.functions import Coalesce
from django.views.decorators.http import require_POST

# ``models`` alias used by _annotate_conversations (models.Count).
from django.db import models

from results.decorators import subscription_required
from results.models import School, User

from results.models import Notification as LegacyNotification

from .models import (
    Conversation, ConversationMember, Message, MessageAttachment,
    MessageReadStatus, AlertTrigger, AlertLog, Notification,
    NotificationPreference,
)

# WhatsApp intake views live in their own module; re-export so urls.py can
# reach them through the regular `views.` namespace.
from .whatsapp import admin_inbox, unread_count_for  # noqa: F401
from .whatsapp_views import (  # noqa: F401
    wa_send, wa_inbox, wa_tower_inbox, wa_tower_compose, wa_reply, wa_mark_read,
    wa_webhook, wa_webhook_verify, wa_customer_care_settings,
)


def get_school(request):
    """The requester's tenant school, or None for Control Tower.

    A school-linked account is always pinned to its own school; only an
    account without a school may read across tenants.
    """
    school = getattr(request.user, "school", None)
    if school is not None:
        return school
    return None


# ─── RECIPIENTS (school users + staff + Control Tower) ──────────────────────

_ROLE_LABELS = {
    "ceo": "CEO",
    "super_admin": "Super Admin",
    "admin": "School Admin",
    "teacher": "Teacher",
    "student": "Student",
    "parent": "Parent",
}


def _find_ceo():
    """The Control Tower account: the first superuser in the system."""
    return User.objects.filter(is_superuser=True).order_by("id").first()


def _display_name(u):
    return (u.get_full_name() or u.username) if u else "—"


def _is_tower(user):
    return user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin")


def _can_access_conversation(user, conv):
    """Strict participant guard for conversations and messages.

    Control Tower and school admins may inspect their school's conversations;
    parents, students and teaching/support staff must be an explicit member.
    Same-school membership alone is never enough for a portal user.
    """
    if _is_tower(user):
        return True
    # Never cross a school boundary, even with a stray membership row.
    if not conv.school_id or conv.school_id != user.school_id:
        return False
    if conv.members.filter(user=user).exists():
        return True
    from results.group_access import has_school_admin_rights

    if not has_school_admin_rights(user):
        return False
    return True


def _resolve_recipient_user(target, requester):
    """Turn a dropdown value ('ceo' | 'u:<pk>' | 's:<pk>' | bare pk) into a
    User. Staff members without a login account yet are provisioned one here
    (same helper the HR module uses) so every recipient is reachable."""
    from results.models import StaffRecord, resolve_staff_user
    if target == "ceo":
        return _find_ceo()
    if target.startswith("u:"):
        return User.objects.filter(pk=target[2:]).first()
    if target.startswith("s:"):
        staff = StaffRecord.objects.filter(pk=target[2:]).first()
        return resolve_staff_user(staff) if staff else None
    return User.objects.filter(pk=target).first()


def _recipients(user, school):
    """Deduplicated chat recipients for the Direct/Group pickers.

    - Control Tower (CEO) first, when the user is not the CEO.
    - School users (admins, teachers, students with accounts).
    - Staff members (teachers + manual staff). Staff who already have a
      login account are shown as users; the rest are listed as 's:<pk>' so
      an account is only provisioned when a chat actually starts.
    """
    from results.models import StaffRecord
    seen = set()
    out = []

    ceo = _find_ceo()
    if ceo is not None and ceo.pk != user.pk:
        out.append({
            "value": "ceo",
            "label": f"{ceo.get_full_name() or ceo.username} — Control Tower",
            "role": "CEO",
            "school": "",
            "group": "control",
        })
        seen.add(ceo.pk)

    if school:
        user_qs = (
            User.objects.filter(school=school).exclude(pk=user.pk)
            .select_related("school")
        )
    else:
        user_qs = User.objects.exclude(pk=user.pk).select_related("school")

    for u in user_qs.order_by("first_name", "username"):
        if u.pk in seen:
            continue
        seen.add(u.pk)
        role = _ROLE_LABELS.get(getattr(u, "role", "") or "",
                               (u.role or "User").title())
        out.append({
            "value": f"u:{u.pk}",
            "label": u.get_full_name() or u.username,
            "role": role,
            "school": u.school.name if getattr(u, "school_id", None) else "",
            "group": "users",
        })

    staff_qs = StaffRecord.objects.select_related(
        "teacher", "teacher__user").order_by("name")
    if school:
        staff_qs = staff_qs.filter(school=school)

    for rec in staff_qs:
        linked = None
        if rec.teacher_id and rec.teacher.user_id:
            linked = rec.teacher.user
        elif rec.email:
            linked = User.objects.filter(email__iexact=rec.email).first()
        if linked is not None:
            if linked.pk in seen:
                continue
            seen.add(linked.pk)
            out.append({
                "value": f"u:{linked.pk}",
                "label": rec.name,
                "role": rec.role,
                "school": rec.school.name if getattr(rec, "school_id", None) else "",
                "group": "users",
            })
        else:
            out.append({
                "value": f"s:{rec.pk}",
                "label": rec.name,
                "role": rec.role,
                "school": rec.school.name if getattr(rec, "school_id", None) else "",
                "group": "staff",
            })

    return out


def _create_notification(school, user, title, body, ntype="info", action_url=""):
    Notification.objects.create(
        school=school, user=user, title=title, body=body,
        notification_type=ntype, action_url=action_url,
    )


def _annotate_conversations(conversations):
    """Batch-prefetch last_message + member_count onto Conversation objects.

    The model properties issue one query per conversation (the template
    renders both for every row), which turned the dashboard into a
    2-queries-per-row N+1. This swaps that for exactly two queries total.
    """
    convs = [c for c in conversations if c is not None]
    if not convs:
        return
    ids = [c.pk for c in convs]

    # 1) member counts: one GROUP BY query
    counts = (
        ConversationMember.objects.filter(conversation_id__in=ids)
        .values("conversation_id")
        .annotate(n=models.Count("id"))
    )
    count_map = {row["conversation_id"]: row["n"] for row in counts}

    # 2) last non-deleted message per conversation, senders preloaded
    latest = {}
    for msg in (
        Message.objects.filter(conversation_id__in=ids, is_deleted=False)
        .order_by("conversation_id", "-created_at", "-pk")
        .select_related("sender")
    ):
        if msg.conversation_id not in latest:
            latest[msg.conversation_id] = msg

    for c in convs:
        c._prefetched_member_count = count_map.get(c.pk, 0)
        c._prefetched_last_message = latest.get(c.pk)


# ─── CONTROL TOWER (CEO) INBOX ───────────────────────────────────────────────

@login_required
def ceo_dashboard(request):
    """Executive communication center for the Control Tower.

    Shows every school's conversations (direct, group, broadcast) grouped
    by school, with unread counts, search + school filters, KPIs and an
    inline reply box. Read-only view of history — nothing is deleted; the
    CEO can also open the full chat (which is the same conversation the
    school admin sees) and reply there.
    """
    from django.db.models import Max, Q as _Q
    from results.models import School as _School

    user = request.user
    if not (user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")):
        return redirect("dashboard")

    school_id = request.GET.get("school_id", "")
    q = request.GET.get("q", "").strip()

    convos = Conversation.objects.filter(is_active=True).select_related("school")
    if school_id:
        convos = convos.filter(school_id=school_id)
    if q:
        convos = convos.filter(
            _Q(title__icontains=q) | _Q(messages__content__icontains=q)
        ).distinct()
    convos = convos.annotate(
        last_activity=Max("messages__created_at")
    ).order_by("-last_activity", "-id")[:200]

    # CEO memberships for unread counts
    memberships = {
        m.conversation_id: m
        for m in ConversationMember.objects.filter(user=user).select_related("conversation")
    }

    grouped = {}
    grouped_unread = {}
    for conv in convos:
        member = memberships.get(conv.pk)
        unread = member.unread_count() if member is not None else 0
        school_name = conv.school.name if conv.school else "Cross-School"
        grouped.setdefault(school_name, []).append({
            "conv": conv,
            "unread": unread,
            "members": ", ".join(
                _display_name(m.user)
                for m in conv.members.select_related("user")[:6]
            ),
            "last_message": conv.last_message,
        })
        grouped_unread[school_name] = grouped_unread.get(school_name, 0) + unread

    # KPIs
    total_conversations = Conversation.objects.filter(is_active=True).count()
    ceo_memberships = ConversationMember.objects.filter(user=user)
    unread_total = sum(m.unread_count() for m in ceo_memberships)
    messages_today = Message.objects.filter(
        is_deleted=False, created_at__date=timezone.now().date()
    ).count()
    active_schools = Conversation.objects.filter(
        is_active=True, messages__isnull=False
    ).values("school_id").distinct().count()

    schools = _School.objects.all().order_by("name")

    return render(request, "communication/ceo_dashboard.html", {
        "grouped": grouped,
        "grouped_unread": grouped_unread,
        "schools": schools,
        "school_id": school_id,
        "q": q,
        "total_conversations": total_conversations,
        "unread_total": unread_total,
        "messages_today": messages_today,
        "active_schools": active_schools,
        "email_enabled": _email_enabled_for(None),
    })


# ─── DASHBOARD ───────────────────────────────────────────────────────────────

def _email_enabled_for(school):
    """Email channel feature flag (global + per-school). Failure-safe."""
    try:
        from modules.email.services import email_enabled_for
        return email_enabled_for(school)
    except Exception:
        return False


def _can_send_channels(user):
    """May this user open the SMS/Email composers? School admins always;
    teachers explicitly granted Communication on the Staff Permissions card."""
    if user.is_superuser or getattr(user, "role", "") in ("ceo", "super_admin", "admin"):
        return True
    if getattr(user, "role", "") == "teacher":
        try:
            from results.views import has_perm_flag
            return has_perm_flag(user, "can_access_communication")
        except Exception:
            return False
    return False


@login_required
@subscription_required
def dashboard(request):
    # Privacy: teachers/staff never get the school-wide communication view.
    # Their merged private inbox lives at teacher_communication.
    role = getattr(request.user, "role", "") or ""
    if not request.user.is_superuser and role in ("teacher", "staff"):
        return redirect("teacher_communication")
    from results.group_access import is_group_head

    if not (request.user.is_superuser or role in ("admin", "ceo", "super_admin")
            or is_group_head(request.user)):
        messages.error(request, "You do not have access to this page.")
        return redirect("login")

    school = get_school(request)
    user = request.user

    if school:
        all_conversations = Conversation.objects.filter(school=school, is_active=True)
        triggers = AlertTrigger.objects.filter(school=school)
        alert_logs_qs = AlertLog.objects.filter(school=school)
        notifications = Notification.objects.filter(school=school, user=user).order_by("-created_at")[:30]
        school_users = (
            User.objects.filter(school=school).exclude(pk=user.pk)
            .select_related("school")
        )
        recipients = _recipients(user, school)
    else:
        all_conversations = Conversation.objects.filter(is_active=True)
        triggers = AlertTrigger.objects.all()
        alert_logs_qs = AlertLog.objects.all()
        notifications = Notification.objects.filter(user=user).order_by("-created_at")[:30]
        school_users = User.objects.exclude(pk=user.pk).select_related("school")
        recipients = _recipients(user, None)

    # Slice alert_logs AFTER computing derived counts (sliced querysets can't be filtered)
    alert_logs = alert_logs_qs.select_related("recipient", "trigger").order_by("-sent_at")[:50]

    # My conversations
    my_memberships = ConversationMember.objects.filter(
        user=user, conversation__in=all_conversations
    ).select_related("conversation")
    my_conversations = [m.conversation for m in my_memberships]

    # The two lists the template renders — materialize ONCE so the
    # batch annotation below lands on the very instances rendered.
    my_conversations = list(dict.fromkeys(my_conversations))
    recent_conversations = list(all_conversations.order_by("-created_at")[:20])
    _annotate_conversations(my_conversations + recent_conversations)

    unread_count = Notification.objects.filter(user=user, is_read=False).count()
    if school:
        unread_count = Notification.objects.filter(user=user, school=school, is_read=False).count()

    # KPIs — use the unsliced queryset for any further filtering
    total_messages = Message.objects.filter(
        conversation__in=all_conversations, is_deleted=False
    ).count()
    active_triggers = triggers.filter(is_active=True).count()
    alerts_sent_today = alert_logs_qs.filter(sent_at__date=timezone.now().date()).count()
    broadcasts = all_conversations.filter(conversation_type="broadcast").count()

    # Notification preferences
    try:
        pref = user.notification_preference
    except NotificationPreference.DoesNotExist:
        pref = None

    # Default trigger suggestions shown in quick-setup panel
    default_triggers = [
        ("Absent 3+ Consecutive Days", "attendance", "in_app",
         "Dear Parent, {student_name} has been absent for 3 or more consecutive days. Please contact the school."),
        ("Fee Arrears > 30 Days", "financial", "in_app",
         "Dear Parent, {student_name} has outstanding fees of more than 30 days. Please clear by {date}."),
        ("Clinic Visit", "health", "in_app",
         "{student_name} visited the school clinic today: {detail}. Please contact the school nurse for more information."),
        ("Low Exam Score Alert", "academic", "in_app",
         "Dear Parent, {student_name} scored below 40% in a recent assessment. A parent meeting may be scheduled."),
        ("3 Demerits – Parent Meeting", "behavior", "in_app",
         "Dear Parent, {student_name} has received 3 demerits this term. Please schedule a meeting with the class teacher."),
        ("Fee Payment Confirmation", "financial", "in_app",
         "Dear Parent, payment received for {student_name} on {date}. Amount: {detail}. Thank you."),
    ]

    # Notification preference field list for template
    pref_fields = [
        ("📱 SMS Notifications", "sms_enabled", pref.sms_enabled if pref else True),
        ("📧 Email Notifications", "email_enabled", pref.email_enabled if pref else True),
        ("🔔 In-App Notifications", "in_app_enabled", pref.in_app_enabled if pref else True),
        ("💰 Fee Reminders", "fee_reminders", pref.fee_reminders if pref else True),
        ("📋 Attendance Alerts", "attendance_alerts", pref.attendance_alerts if pref else True),
        ("📊 Academic Alerts", "academic_alerts", pref.academic_alerts if pref else True),
        ("🏥 Health Alerts", "health_alerts", pref.health_alerts if pref else True),
    ]

    # School-wide feed (results.Notification — what system signals create).
    # Surfaced here so ALL notifications live in Communication & Alerts
    # instead of the legacy standalone page.
    school_notif_qs = (
        LegacyNotification.objects.filter(school=school)
        if school else LegacyNotification.objects.all()
    ).select_related("actor")
    school_unread_count = school_notif_qs.filter(is_read=False).count()
    school_notifications = school_notif_qs[:40]

    context = {
        "school": school,
        "my_conversations": my_conversations,
        "all_conversations": recent_conversations,
        "triggers": triggers,
        "alert_logs": alert_logs,
        "notifications": notifications,
        "school_notifications": school_notifications,
        "school_unread_count": school_unread_count,
        "school_users": school_users.select_related("school"),
        "recipients": recipients,
        "unread_count": unread_count,
        "total_messages": total_messages,
        "active_triggers": active_triggers,
        "alerts_sent_today": alerts_sent_today,
        "broadcasts": broadcasts,
        "pref": pref,
        "default_triggers": default_triggers,
        "pref_fields": pref_fields,
        "email_enabled": _email_enabled_for(school),
        "can_send_channels": _can_send_channels(user),
        # WhatsApp (Option B) — school-admin inbox + receive number
        "wa_inbox_count": admin_inbox(school).count() if school else 0,
        "wa_inbox_unread": unread_count_for(user) if user.role == "admin" else 0,
        "school": school,
    }
    return render(request, "communication/dashboard.html", context)


# ─── WHATSAPP: school receive number (Cloud API token comes from Control Tower)


@login_required
def wa_school_settings(request):
    """School-admin form: the WhatsApp number messages can land on when not
    in-app. Credentials are platform-wide and set in the Control Tower."""
    user = request.user
    school = getattr(user, "school", None)
    if user.role != "admin" or not school:
        messages.warning(request, "Only school admins can manage the school WhatsApp number.")
        return redirect("module_communication:dashboard")

    if request.method == "POST":
        raw = (request.POST.get("whatsapp_receive_number") or "").strip()
        from .whatsapp import wa_normalize_e164

        school.whatsapp_receive_number = wa_normalize_e164(raw) if raw else ""
        school.save(update_fields=["whatsapp_receive_number"])
        messages.success(
            request,
            "WhatsApp receive number saved."
            if raw else "WhatsApp receive number cleared.",
        )
        return redirect("module_communication:wa_school_settings")

    from django.shortcuts import render
    from .whatsapp import wa_is_configured

    return render(
        request,
        "communication/wa_school_settings.html",
        {
            "school": school,
            "wa_number": school.whatsapp_receive_number,
            "wa_live": wa_is_configured(),
        },
    )


# ─── CONVERSATIONS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
def conversation_new_direct(request):
    school = get_school(request)
    if request.method == "POST":
        other_user = _resolve_recipient_user(
            request.POST.get("user_id", ""), request.user)
        if other_user is None or other_user.pk == request.user.pk:
            messages.error(request, "Please choose a valid recipient.")
            return redirect("module_communication:dashboard")
        # Tenant guard: school users may only chat within their school or with
        # the Control Tower; Control Tower may reach anyone.
        if not _is_tower(request.user):
            other_school = getattr(other_user, "school_id", None)
            if other_user.is_superuser or other_user.role in ("ceo", "super_admin"):
                pass  # Control Tower recipient is always allowed
            elif other_school != request.user.school_id:
                messages.error(request, "You can only message people in your own school.")
                return redirect("module_communication:dashboard")
        s = school or other_user.school
        if s is None and other_user.is_superuser and request.user.school:
            s = request.user.school

        # Check if direct conversation already exists
        existing = Conversation.objects.filter(
            school=s, conversation_type="direct",
            members__user=request.user
        ).filter(members__user=other_user).first()

        if existing:
            return redirect("module_communication:conversation_detail", pk=existing.pk)

        conv = Conversation.objects.create(
            school=s,
            title=f"{_display_name(request.user)} & {_display_name(other_user)}",
            conversation_type="direct",
            created_by=request.user,
        )
        ConversationMember.objects.create(conversation=conv, user=request.user, is_admin=True)
        ConversationMember.objects.create(conversation=conv, user=other_user)

        # System message
        Message.objects.create(
            conversation=conv,
            sender=request.user,
            content=f"Conversation started by {_display_name(request.user)}.",
            message_type="system",
        )
        return redirect("module_communication:conversation_detail", pk=conv.pk)
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
def conversation_new_group(request):
    school = get_school(request)
    if request.method == "POST":
        title = request.POST.get("title", "Group Chat")
        member_ids = request.POST.getlist("member_ids")
        s = school or request.user.school

        conv = Conversation.objects.create(
            school=s,
            title=title,
            conversation_type="group",
            created_by=request.user,
        )
        ConversationMember.objects.create(conversation=conv, user=request.user, is_admin=True)
        for uid in member_ids:
            u = _resolve_recipient_user(uid, request.user)
            # Tenant guard: only same-school users (or the Control Tower) may
            # be added to a school group/broadcast.
            if u is not None and (
                _is_tower(u)
                or u.school_id == conv.school_id
                or (_is_tower(request.user))
            ):
                ConversationMember.objects.get_or_create(conversation=conv, user=u)

        Message.objects.create(
            conversation=conv, sender=request.user,
            content=f"Group '{title}' created by {_display_name(request.user)}.",
            message_type="system",
        )
        messages.success(request, f"Group '{title}' created.")
        return redirect("module_communication:conversation_detail", pk=conv.pk)
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
def conversation_new_broadcast(request):
    school = get_school(request)
    if request.method == "POST":
        title = request.POST.get("title", "Broadcast")
        content = request.POST.get("content", "")
        audience = request.POST.get("audience", "all")  # all / staff / parents
        s = school or request.user.school

        conv = Conversation.objects.create(
            school=s,
            title=title,
            conversation_type="broadcast",
            created_by=request.user,
        )
        ConversationMember.objects.create(conversation=conv, user=request.user, is_admin=True)

        # Add audience members
        if s:
            qs = User.objects.filter(school=s)
        else:
            qs = User.objects.all()

        if audience == "staff":
            qs = qs.filter(role__in=["teacher", "admin", "school_admin"])
        elif audience == "parents":
            qs = qs.filter(role="parent")

        for u in qs.exclude(pk=request.user.pk):
            ConversationMember.objects.get_or_create(conversation=conv, user=u)
            # Notify each user
            _create_notification(
                s or u.school, u,
                f"📢 Broadcast: {title}",
                content[:200],
                ntype="info",
                action_url=f"/modules/communication/conversation/{conv.pk}/",
            )

        # Post the broadcast message
        if content:
            Message.objects.create(
                conversation=conv, sender=request.user, content=content, message_type="text"
            )

        messages.success(request, f"Broadcast '{title}' sent to {qs.count()} users.")
        return redirect("module_communication:dashboard")
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
def conversation_detail(request, pk):
    conv = get_object_or_404(Conversation, pk=pk)
    user = request.user
    if not _can_access_conversation(user, conv):
        messages.error(request, "You do not have access to that conversation.")
        role = getattr(user, "role", "")
        if role in ("teacher", "staff"):
            return redirect("teacher_communication")
        if role == "parent":
            return redirect("parent_communication")
        return redirect("module_communication:dashboard")

    # Ensure user is a member (auto-add for broadcasts)
    member, _ = ConversationMember.objects.get_or_create(conversation=conv, user=user)
    member.last_seen = timezone.now()
    member.save(update_fields=["last_seen"])

    msgs = conv.messages.filter(is_deleted=False).select_related("sender").prefetch_related("attachments")

    # Mark all as read
    for m in msgs:
        MessageReadStatus.objects.get_or_create(message=m, user=user)

    pinned = msgs.filter(is_pinned=True)
    school = get_school(request)
    school_users = User.objects.filter(school=conv.school).exclude(pk=user.pk) if conv.school else User.objects.exclude(pk=user.pk)

    context = {
        "conv": conv,
        "messages_qs": msgs.order_by("created_at"),
        "pinned": pinned,
        "member": member,
        "members": conv.members.select_related("user"),
        "school_users": school_users,
        "recipients": _recipients(user, get_school(request)),
    }
    context["email_enabled"] = _email_enabled_for(conv.school)
    return render(request, "communication/conversation.html", context)


@login_required
@subscription_required
@require_POST
def message_send(request, pk):
    conv = get_object_or_404(Conversation, pk=pk)
    if not _can_access_conversation(request.user, conv):
        messages.error(request, "You do not have access to that conversation.")
        return redirect("module_communication:dashboard")
    content = request.POST.get("content", "").strip()
    if not content:
        return redirect("module_communication:conversation_detail", pk=pk)

    msg = Message.objects.create(
        conversation=conv,
        sender=request.user,
        content=content,
        message_type="text",
    )

    # Handle file attachment
    if request.FILES.get("attachment"):
        f = request.FILES["attachment"]
        att = MessageAttachment.objects.create(
            message=msg,
            file=f,
            filename=f.name,
            file_size=f.size,
        )

    # Notify other members
    for member in conv.members.exclude(user=request.user):
        _create_notification(
            conv.school, member.user,
            f"💬 New message in {conv.title or 'chat'}",
            f"{request.user.get_full_name()}: {content[:100]}",
            ntype="info",
            action_url=f"/modules/communication/conversation/{conv.pk}/",
        )

    # Update sender last_seen
    ConversationMember.objects.filter(conversation=conv, user=request.user).update(
        last_seen=timezone.now()
    )

    # Optional SMS delivery (never breaks chat on SMS failure)
    if request.POST.get("send_sms"):
        try:
            from modules.sms import services as sms_services
            from modules.sms.models import SmsSettings
            if SmsSettings.get_solo().is_active:
                recipients = []
                for member in conv.members.exclude(user=request.user):
                    phone = sms_services.normalize_phone(
                        getattr(member.user, "phone", "") or ""
                    )
                    if phone:
                        recipients.append((phone, member.user))
                sms_services.enqueue_bulk(
                    school=conv.school, sender=request.user,
                    recipients=recipients, message=content, source="chat",
                )
        except Exception:
            logger = logging.getLogger(__name__)
            logger.exception("Chat SMS delivery failed (chat already saved)")

    # Optional Email delivery (never breaks chat on email failure).
    if request.POST.get("send_email"):
        try:
            from modules.email.services import (
                email_enabled_for, enqueue_email, process_outbox, _valid_email,
            )
            if email_enabled_for(conv.school):
                subject = f"New message — {conv.title or 'school chat'}"
                for member in conv.members.exclude(user=request.user):
                    email = _valid_email(getattr(member.user, "email", "") or "")
                    if email:
                        enqueue_email(
                            school=conv.school, sender=request.user, to_email=email,
                            to_name=member.user.get_full_name(), subject=subject,
                            body=content, source="chat",
                        )
                process_outbox(limit=10)
        except Exception:
            logging.getLogger(__name__).exception("Chat email delivery failed (chat already saved)")

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({
            "id": msg.pk,
            "content": msg.content,
            "sender": msg.sender.get_full_name(),
            "created_at": msg.created_at.strftime("%H:%M"),
        })

    # Portal threads post here too; send them back to the portal page they
    # came from (same host only) instead of the school-admin chat view.
    back = request.POST.get("next") or ""
    if back and url_has_allowed_host_and_scheme(
            back, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(back)
    return redirect("module_communication:conversation_detail", pk=pk)


@login_required
def messages_poll(request, pk):
    """AJAX endpoint — returns messages newer than ?since= timestamp."""
    conv = get_object_or_404(Conversation, pk=pk)
    if not _can_access_conversation(request.user, conv):
        return JsonResponse({"messages": [], "error": "forbidden"}, status=403)
    since_ts = request.GET.get("since", "")
    qs = conv.messages.filter(is_deleted=False).select_related("sender")
    if since_ts:
        try:
            from datetime import datetime
            since_dt = datetime.fromisoformat(since_ts)
            qs = qs.filter(created_at__gt=since_dt)
        except (ValueError, TypeError):
            pass
    data = [
        {
            "id": m.pk,
            "content": m.content,
            "sender": m.sender.get_full_name() or m.sender.username,
            "sender_id": m.sender.pk,
            "message_type": m.message_type,
            "is_pinned": m.is_pinned,
            "created_at": m.created_at.isoformat(),
            "created_at_display": m.created_at.strftime("%H:%M"),
        }
        for m in qs.order_by("created_at")
    ]
    return JsonResponse({"messages": data})


@login_required
@subscription_required
@require_POST
def message_pin(request, pk, msg_pk):
    conv = get_object_or_404(Conversation, pk=pk)
    if not _can_access_conversation(request.user, conv):
        messages.error(request, "You do not have access to that conversation.")
        return redirect("module_communication:dashboard")
    msg = get_object_or_404(Message, pk=msg_pk, conversation_id=pk)
    msg.is_pinned = not msg.is_pinned
    msg.save(update_fields=["is_pinned"])
    return redirect("module_communication:conversation_detail", pk=pk)


@login_required
@subscription_required
@require_POST
def message_delete(request, pk, msg_pk):
    conv = get_object_or_404(Conversation, pk=pk)
    if not _can_access_conversation(request.user, conv):
        messages.error(request, "You do not have access to that conversation.")
        return redirect("module_communication:dashboard")
    msg = get_object_or_404(Message, pk=msg_pk, conversation_id=pk)
    if msg.sender == request.user or request.user.role in ("super_admin", "admin", "school_admin"):
        msg.is_deleted = True
        msg.content = "[Message deleted]"
        msg.save(update_fields=["is_deleted", "content"])
    return redirect("module_communication:conversation_detail", pk=pk)


@login_required
@subscription_required
@require_POST
def conversation_archive(request, pk):
    conv = get_object_or_404(Conversation, pk=pk)
    if not (_is_tower(request.user) or _can_access_conversation(request.user, conv)):
        messages.error(request, "You do not have access to that conversation.")
        return redirect("module_communication:dashboard")
    conv.is_active = False
    conv.save(update_fields=["is_active"])
    messages.success(request, "Conversation archived.")
    return redirect("module_communication:dashboard")


# ─── ALERT TRIGGERS ───────────────────────────────────────────────────────────

@login_required
@subscription_required
def trigger_add(request):
    school = get_school(request)
    if request.method == "POST":
        AlertTrigger.objects.create(
            school=school or request.user.school,
            trigger_name=request.POST.get("trigger_name"),
            trigger_type=request.POST.get("trigger_type"),
            description=request.POST.get("description", ""),
            action_type=request.POST.get("action_type", "in_app"),
            message_template=request.POST.get("message_template", ""),
            is_active=True,
            created_by=request.user,
        )
        messages.success(request, "Alert trigger created.")
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
def trigger_edit(request, pk):
    trigger = get_object_or_404(AlertTrigger, pk=pk)
    if request.method == "POST":
        trigger.trigger_name = request.POST.get("trigger_name", trigger.trigger_name)
        trigger.trigger_type = request.POST.get("trigger_type", trigger.trigger_type)
        trigger.description = request.POST.get("description", "")
        trigger.action_type = request.POST.get("action_type", trigger.action_type)
        trigger.message_template = request.POST.get("message_template", trigger.message_template)
        trigger.save()
        messages.success(request, "Trigger updated.")
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
@require_POST
def trigger_toggle(request, pk):
    trigger = get_object_or_404(AlertTrigger, pk=pk)
    trigger.is_active = not trigger.is_active
    trigger.save(update_fields=["is_active"])
    status = "activated" if trigger.is_active else "deactivated"
    messages.success(request, f"Trigger '{trigger.trigger_name}' {status}.")
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
@require_POST
def trigger_delete(request, pk):
    trigger = get_object_or_404(AlertTrigger, pk=pk)
    trigger.delete()
    messages.success(request, "Trigger deleted.")
    return redirect("module_communication:dashboard")


@login_required
@subscription_required
def alert_send_manual(request):
    school = get_school(request)
    if request.method == "POST":
        title = request.POST.get("title", "")
        msg_body = request.POST.get("message", "")
        audience = request.POST.get("audience", "all")
        s = school or request.user.school

        if s:
            qs = User.objects.filter(school=s)
        else:
            qs = User.objects.all()

        if audience == "staff":
            qs = qs.filter(role__in=["teacher", "admin", "school_admin"])
        elif audience == "parents":
            qs = qs.filter(role="parent")

        count = 0
        for u in qs:
            _create_notification(s or u.school, u, title, msg_body, ntype="alert")
            AlertLog.objects.create(
                school=s or u.school, title=title, message=msg_body,
                recipient=u, channel="in_app", status="sent",
            )
            count += 1

        messages.success(request, f"Alert sent to {count} users.")
    return redirect("module_communication:dashboard")


# ─── NOTIFICATIONS ────────────────────────────────────────────────────────────

@login_required
@require_POST
def notifications_mark_read(request):
    notif_id = request.POST.get("notification_id")
    if notif_id:
        Notification.objects.filter(pk=notif_id, user=request.user).update(is_read=True)
    return redirect(request.META.get("HTTP_REFERER", "module_communication:dashboard"))


@login_required
@require_POST
def notifications_mark_all_read(request):
    school = get_school(request)
    qs = Notification.objects.filter(user=request.user, is_read=False)
    if school:
        qs = qs.filter(school=school)
    qs.update(is_read=True)
    # Only school administrators share the legacy school-wide feed. Portal
    # users must never be able to mark another person's feed as read.
    if school and (
        request.user.is_superuser
        or getattr(request.user, "role", "") in ("ceo", "super_admin", "admin", "school_admin")
    ):
        LegacyNotification.objects.filter(school=school, is_read=False).update(
            is_read=True)
    messages.success(request, "All notifications marked as read.")
    role = getattr(request.user, "role", "")
    if role in ("teacher", "staff"):
        return redirect("teacher_communication")
    if role == "parent":
        return redirect("parent_communication")
    return redirect("module_communication:dashboard")


@login_required
def notifications_count(request):
    school = get_school(request)
    qs = Notification.objects.filter(user=request.user, is_read=False)
    if school:
        qs = qs.filter(school=school)
    return JsonResponse({"count": qs.count()})


@login_required
def notification_preferences(request):
    user = request.user
    pref, _ = NotificationPreference.objects.get_or_create(user=user)
    if request.method == "POST":
        pref.sms_enabled = request.POST.get("sms_enabled") == "on"
        pref.email_enabled = request.POST.get("email_enabled") == "on"
        pref.in_app_enabled = request.POST.get("in_app_enabled") == "on"
        pref.digest_type = request.POST.get("digest_type", "instant")
        pref.fee_reminders = request.POST.get("fee_reminders") == "on"
        pref.attendance_alerts = request.POST.get("attendance_alerts") == "on"
        pref.academic_alerts = request.POST.get("academic_alerts") == "on"
        pref.health_alerts = request.POST.get("health_alerts") == "on"
        pref.save()
        messages.success(request, "Notification preferences saved.")
    return redirect("module_communication:dashboard")


# ═══════════════════════════════════════════════════════════════════════════
# COMMUNICATION REPORT (Control Tower)
# Per-school breakdown of SMS / Email / In-App messaging activity.
# ═══════════════════════════════════════════════════════════════════════════
def _report_filters(request):
    """Parse shared GET filters: date range, school, channel."""
    from results.models import School as _S
    start = request.GET.get("start_date", "").strip()
    end = request.GET.get("end_date", "").strip()
    school_id = request.GET.get("school", "").strip()
    channel = request.GET.get("channel", "").strip() or "all"
    today = timezone.now().date()
    default_start = today - timezone.timedelta(days=30)
    try:
        start_d = timezone.datetime.strptime(start, "%Y-%m-%d").date() if start else default_start
    except ValueError:
        start_d = default_start
    try:
        end_d = timezone.datetime.strptime(end, "%Y-%m-%d").date() if end else today
    except ValueError:
        end_d = today
    if end_d < start_d:
        start_d, end_d = end_d, start_d
    school_obj = None
    if school_id.isdigit():
        school_obj = _S.objects.filter(id=int(school_id)).first()
    return {
        "start": start_d, "end": end_d,
        "start_str": start_d.isoformat(), "end_str": end_d.isoformat(),
        "school_id": school_id, "school": school_obj,
        "channel": channel if channel in ("all", "sms", "email", "in_app") else "all",
    }


def _communication_report_rows(filters):
    """Per-school aggregated messaging counts for the given filters.

    Single annotate() query: SMS from SmsLog, Email from EmailLog
    (sent includes delivered; failed includes bounced/complained),
    in-app from chat Messages via conversation__school.
    `channel` trims which aggregates are computed; last_activity is the
    most recent created_at across the selected channels.
    """
    from modules.sms.models import SmsLog
    from modules.email.models import EmailLog
    from modules.communication.models import Message

    dt_start = timezone.make_aware(timezone.datetime(filters["start"].year, filters["start"].month, filters["start"].day, 0, 0, 0))
    dt_end = timezone.make_aware(timezone.datetime(filters["end"].year, filters["end"].month, filters["end"].day, 23, 59, 59))
    ch = filters["channel"]

    schools = School.objects.all().order_by("name")
    if filters["school"] is not None:
        schools = schools.filter(id=filters["school"].id)

    counts = {}
    if ch in ("all", "sms"):
        # SmsLog has queued_at (auto) + sent_at (provider ack); Coalesce
        # gives the effective activity time per row.
        sms_ts = Coalesce("sent_at", "queued_at")
        qs = (SmsLog.objects.filter(school__isnull=False)
              .annotate(ts=sms_ts)
              .filter(ts__range=(dt_start, dt_end))
              .values("school_id", "school__name")
              .annotate(sent=Count("id", filter=Q(status="sent")),
                        failed=Count("id", filter=Q(status="failed"))))
        for r in qs:
            counts.setdefault(r["school_id"], {"name": r["school__name"]}).update(
                sms_sent=r["sent"], sms_failed=r["failed"])
    if ch in ("all", "email"):
        qs = (EmailLog.objects.filter(created_at__range=(dt_start, dt_end), school__isnull=False)
              .values("school_id", "school__name")
              .annotate(sent=Count("id", filter=Q(status__in=["sent", "delivered"])),
                        failed=Count("id", filter=Q(status__in=["failed", "bounced", "complained"]))))
        for r in qs:
            counts.setdefault(r["school_id"], {"name": r["school__name"]}).update(
                emails_sent=r["sent"], emails_failed=r["failed"])
    if ch in ("all", "in_app"):
        qs = (Message.objects.filter(created_at__range=(dt_start, dt_end),
                                     is_deleted=False,
                                     conversation__school__isnull=False)
              .values("conversation__school_id", "conversation__school__name")
              .annotate(total=Count("id")))
        for r in qs:
            counts.setdefault(r["conversation__school_id"], {"name": r["conversation__school__name"]}).update(
                in_app=r["total"])

    # Last activity per school across the selected channels
    def _max(qs_model, f, val_name):
        from django.db.models import Max
        return qs_model.aggregate(m=Max(f))["m"]

    rows = []
    for school in schools:
        sid = school.id
        c = counts.get(sid, {})
        sms_sent = c.get("sms_sent", 0)
        sms_failed = c.get("sms_failed", 0)
        emails_sent = c.get("emails_sent", 0)
        emails_failed = c.get("emails_failed", 0)
        in_app = c.get("in_app", 0)

        lasts = []
        if ch in ("all", "sms"):
            lasts.append(
                SmsLog.objects.filter(school=school)
                .annotate(ts=Coalesce("sent_at", "queued_at"))
                .filter(ts__range=(dt_start, dt_end))
                .aggregate(m=Max("ts"))["m"]
            )
        if ch in ("all", "email"):
            lasts.append(EmailLog.objects.filter(school=school, created_at__range=(dt_start, dt_end))
                         .aggregate(m=Max("created_at"))["m"])
        if ch in ("all", "in_app"):
            lasts.append(Message.objects.filter(conversation__school=school,
                                                created_at__range=(dt_start, dt_end), is_deleted=False)
                         .aggregate(m=Max("created_at"))["m"])
        lasts = [x for x in lasts if x]
        last_activity = max(lasts) if lasts else None

        rows.append({
            "school_id": sid,
            "school_name": school.name,
            "sms_sent": sms_sent,
            "sms_failed": sms_failed,
            "emails_sent": emails_sent,
            "emails_failed": emails_failed,
            "in_app": in_app,
            "last_activity": last_activity,
        })

    rows.sort(key=lambda r: (-(r["sms_sent"] + r["emails_sent"] + r["in_app"]), r["school_name"]))
    return rows


@login_required
def communication_report(request):
    """Control Tower: per-school SMS / Email / In-App messaging report."""
    user = request.user
    if not (user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")):
        messages.error(request, "Control Tower access required.")
        return redirect("module_communication:dashboard")

    filters = _report_filters(request)
    rows = _communication_report_rows(filters)

    # Summary cards (all schools, respecting the date/channel filters)
    total_sms_sent = sum(r["sms_sent"] for r in rows)
    total_sms_failed = sum(r["sms_failed"] for r in rows)
    total_emails_sent = sum(r["emails_sent"] for r in rows)
    total_in_app = sum(r["in_app"] for r in rows)

    # Pagination: 25 per page, preserving filter params.
    from django.core.paginator import Paginator
    from urllib.parse import urlencode
    page_num = request.GET.get("page", "1")
    paginator = Paginator(rows, 20)
    page_obj = paginator.get_page(page_num)

    def _page_link(n):
        params = {
            "start_date": filters["start_str"],
            "end_date": filters["end_str"],
            "channel": filters["channel"],
        }
        if filters["school_id"]:
            params["school"] = filters["school_id"]
        params["page"] = n
        return "?" + urlencode(params)

    page_links = []
    start_n = max(1, page_obj.number - 2)
    end_n = min(paginator.num_pages, page_obj.number + 2)
    for n in range(start_n, end_n + 1):
        page_links.append({"n": n, "url": _page_link(n), "current": n == page_obj.number})

    context = {
        "filters": filters,
        "schools": School.objects.all().order_by("name"),
        "page_obj": page_obj,
        "rows": page_obj.object_list,
        "total_rows": paginator.count,
        "page_links": page_links,
        "first_idx": page_obj.start_index() if rows else 0,
        "last_idx": page_obj.end_index() if rows else 0,
        "page_link_first": _page_link(1),
        "page_link_last": _page_link(max(paginator.num_pages, 1)),
        "page_link_prev": _page_link(max(page_obj.number - 1, 1)) if page_obj.has_previous() else None,
        "page_link_next": _page_link(page_obj.number + 1) if page_obj.has_next() else None,
        "total_sms_sent": total_sms_sent,
        "total_sms_failed": total_sms_failed,
        "total_emails_sent": total_emails_sent,
        "total_in_app": total_in_app,
        "export_qs": (lambda n: (_page_link(n)).lstrip("?"))(page_obj.number),
    }
    return render(request, "communication/communication_report.html", context)


@login_required
def communication_report_export(request, fmt):
    """CSV / PDF export of the report, honouring the current filters."""
    import csv as _csv

    user = request.user
    if not (user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")):
        messages.error(request, "Control Tower access required.")
        return redirect("module_communication:dashboard")

    filters = _report_filters(request)
    rows = _communication_report_rows(filters)

    # School is the label column so the shared chart reads it as the x axis;
    # the row counter is dropped because it is page chrome, not report data.
    headers = ["School", "SMS Sent", "SMS Failed", "Emails Sent",
               "Emails Failed", "In-App Messages", "Last Activity"]
    data = []
    for r in rows:
        data.append([
            r["school_name"], r["sms_sent"], r["sms_failed"],
            r["emails_sent"], r["emails_failed"], r["in_app"],
            timezone.localtime(r["last_activity"]).strftime("%Y-%m-%d %H:%M") if r["last_activity"] else "—",
        ])

    channel_label = {
        "all": "All channels", "sms": "SMS", "email": "Email",
        "in_app": "In-App",
    }.get(filters["channel"], filters["channel"])
    scope = "%s to %s · %s · %s" % (
        filters["start"], filters["end"],
        filters["school"].name if filters["school"] else "All schools",
        channel_label,
    )

    stamp = timezone.now().strftime("%Y%m%d_%H%M")
    if fmt == "csv":
        from django.http import HttpResponse
        resp = HttpResponse(content_type="text/csv")
        resp["Content-Disposition"] = f'attachment; filename="communication_report_{stamp}.csv"'
        import csv as _csvmod
        writer = _csvmod.writer(resp)
        writer.writerow(headers)
        writer.writerows(data)
        return resp

    # PDF / Excel go through the shared client-branded export pipeline:
    # masthead, report title, scope, chart and table — no KPI cards.
    from results.report_exports import _excel_response, _pdf_response
    school = filters["school"]
    title = "Communication Report"
    if fmt == "xlsx":
        return _excel_response(
            title, headers, data, f"communication_report_{stamp}",
            school=school, subtitle=scope, org_name="EduData Hub",
        )
    return _pdf_response(
        request, title, headers, data, f"communication_report_{stamp}",
        school=school, subtitle=scope,
    )

