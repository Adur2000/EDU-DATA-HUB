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
from django.db.models import Count, Q
from django.views.decorators.http import require_POST

from results.decorators import subscription_required
from results.models import School, User

from .models import (
    Conversation, ConversationMember, Message, MessageAttachment,
    MessageReadStatus, AlertTrigger, AlertLog, Notification,
    NotificationPreference,
)


def get_school(request):
    if request.user.role in ("super_admin", "ceo"):
        return None
    return getattr(request.user, "school", None)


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
        user_qs = User.objects.filter(school=school).exclude(pk=user.pk)
    else:
        user_qs = User.objects.exclude(pk=user.pk)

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


@require_perm("can_access_communication")
@login_required
@subscription_required
def dashboard(request):
    school = get_school(request)
    user = request.user

    if school:
        all_conversations = Conversation.objects.filter(school=school, is_active=True)
        triggers = AlertTrigger.objects.filter(school=school)
        alert_logs_qs = AlertLog.objects.filter(school=school)
        notifications = Notification.objects.filter(school=school, user=user).order_by("-created_at")[:30]
        school_users = User.objects.filter(school=school).exclude(pk=user.pk)
        recipients = _recipients(user, school)
    else:
        all_conversations = Conversation.objects.filter(is_active=True)
        triggers = AlertTrigger.objects.all()
        alert_logs_qs = AlertLog.objects.all()
        notifications = Notification.objects.filter(user=user).order_by("-created_at")[:30]
        school_users = User.objects.exclude(pk=user.pk)
        recipients = _recipients(user, None)

    # Slice alert_logs AFTER computing derived counts (sliced querysets can't be filtered)
    alert_logs = alert_logs_qs.order_by("-sent_at")[:50]

    # My conversations
    my_memberships = ConversationMember.objects.filter(
        user=user, conversation__in=all_conversations
    ).select_related("conversation")
    my_conversations = [m.conversation for m in my_memberships]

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

    context = {
        "school": school,
        "my_conversations": my_conversations,
        "all_conversations": all_conversations.order_by("-created_at")[:20],
        "triggers": triggers,
        "alert_logs": alert_logs,
        "notifications": notifications,
        "school_users": school_users,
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
    }
    return render(request, "communication/dashboard.html", context)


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
            if u is not None:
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
    return redirect("module_communication:conversation_detail", pk=pk)


@login_required
def messages_poll(request, pk):
    """AJAX endpoint — returns messages newer than ?since= timestamp."""
    conv = get_object_or_404(Conversation, pk=pk)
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
    msg = get_object_or_404(Message, pk=msg_pk, conversation_id=pk)
    msg.is_pinned = not msg.is_pinned
    msg.save(update_fields=["is_pinned"])
    return redirect("module_communication:conversation_detail", pk=pk)


@login_required
@subscription_required
@require_POST
def message_delete(request, pk, msg_pk):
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
    messages.success(request, "All notifications marked as read.")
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
