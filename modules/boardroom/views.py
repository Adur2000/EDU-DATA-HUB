import secrets
from datetime import datetime as _dt, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from results.models import School, StaffRecord, Teacher, User

from .models import BoardroomAttendee, BoardroomMeeting, MinutesItem


def _is_ceo(user):
    return user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin")


def _is_school_admin(user):
    """A campus admin — or a group head office running that campus's desk."""
    from results.group_access import has_school_admin_rights

    return has_school_admin_rights(user)


def _scope_qs(user, qs):
    """Scope a meeting queryset to what the user may see."""
    if _is_ceo(user):
        return qs
    if _is_school_admin(user) and user.school_id:
        return qs.filter(school_id=user.school_id)
    return qs.filter(host=user)


def _candidates(user, school=None):
    """People the user can invite: staff/teachers of a school (or everyone,
    for the CEO). Returns list of (id, label, is_user) tuples."""
    scope_school = school if school is not None else getattr(user, "school", None)
    people = []
    if scope_school is not None:
        users = User.objects.filter(school_id=scope_school.id).exclude(
            id=user.id).order_by("username")
        for u in users:
            label = (u.get_full_name() or u.username)
            if u.role and u.role != "student":
                label = f"{label} — {u.get_role_display()}" if hasattr(u, "get_role_display") else label
            people.append((f"u:{u.id}", label, True))
        # Staff records without a login account (invited by name)
        for staff in StaffRecord.objects.filter(school=scope_school).order_by("name")[:60]:
            linked = False
            if staff.teacher_id and staff.teacher and staff.teacher.user_id:
                linked = True
            if not linked and not User.objects.filter(email__iexact=staff.email or "").exists():
                people.append((f"s:{staff.id}", staff.name, False))
    else:
        # CEO: everyone with a school + control-tower staff
        for u in User.objects.filter(school__isnull=False).exclude(
                id=user.id).order_by("username")[:200]:
            label = (u.get_full_name() or u.username)
            if u.school_id:
                label = f"{label} — {u.school.name}"
            people.append((f"u:{u.id}", label, True))
    # de-dupe by label
    seen = set()
    out = []
    for pid, label, is_user in people:
        if label not in seen:
            seen.add(label)
            out.append((pid, label, is_user))
    return out


def _make_room_name(title):
    base = "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-")[:50]
    base = base or "meeting"
    return f"edudata-{base}-{secrets.token_hex(3)}"


def _ensure_attendee(meeting, user):
    att = BoardroomAttendee.objects.filter(meeting=meeting, user=user).first()
    if att is None:
        att = BoardroomAttendee.objects.create(
            meeting=meeting, user=user, role="member",
            status="attended", is_present=True, joined_at=timezone.now())
    else:
        att.status = "attended"
        att.is_present = True
        att.joined_at = att.joined_at or timezone.now()
        att.save()
    return att


# ─────────────────────────────────────────────────────────────
# Pages
# ─────────────────────────────────────────────────────────────

@login_required
def meetings(request):
    now = timezone.now()
    qs = _scope_qs(request.user, BoardroomMeeting.objects.select_related(
        "school", "host")).prefetch_related("attendees")

    school_id = request.GET.get("school") or None
    if _is_ceo(request.user) and school_id:
        if school_id == "ct":
            qs = qs.filter(school__isnull=True)
        else:
            qs = qs.filter(school_id=school_id)

    live = [m for m in qs if m.status == "live" or (
        m.status == "scheduled" and m.start <= now <= m.end)]
    upcoming = [m for m in qs if m.status == "scheduled" and m.start > now]
    past = [m for m in qs if m.status == "ended"]
    cancelled = [m for m in qs if m.status == "cancelled"]

    context = {
        "live": live, "upcoming": upcoming, "past": past, "cancelled": cancelled,
        "total_meetings": qs.count(),
        "live_count": len(live),
        "upcoming_count": len(upcoming),
        "past_count": len(past),
        "total_invited": sum(m.attendees.count() for m in qs),
        "is_ceo": _is_ceo(request.user),
        "schools_all": School.objects.all().order_by("name") if _is_ceo(request.user) else [],
        "school_filter": school_id,
        "now": now,
    }
    return render(request, "boardroom/meetings.html", context)


@login_required
def meeting_create(request):
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        agenda = (request.POST.get("agenda") or "").strip()
        start_date = request.POST.get("date") or ""
        start_time = request.POST.get("time") or "09:00"
        duration = int(request.POST.get("duration") or 60)
        video = request.POST.get("video") == "on"
        if not title or not start_date:
            messages.error(request, "Title and date are required.")
            return redirect("module_boardroom:meeting_create")

        if _is_ceo(request.user):
            scope = request.POST.get("scope") or "ct"
            school = None
            if scope != "ct":
                school = get_object_or_404(School, id=scope)
        else:
            school = request.user.school

        try:
            start = timezone.make_aware(
                _dt.strptime(f"{start_date} {start_time}", "%Y-%m-%d %H:%M"))
        except ValueError:
            messages.error(request, "Invalid meeting time.")
            return redirect("module_boardroom:meeting_create")

        meeting = BoardroomMeeting.objects.create(
            school=school, title=title, agenda=agenda,
            room_name=_make_room_name(title), host=request.user,
            start=start, duration_minutes=max(duration, 15),
            video_enabled=video)

        # Host always attends
        BoardroomAttendee.objects.create(
            meeting=meeting, user=request.user, role="chair",
            status="confirmed")
        # Invitees
        for pid in request.POST.getlist("attendees"):
            if pid.startswith("u:"):
                uid = pid.split(":", 1)[1]
                user = User.objects.filter(id=uid).first()
                # Tenant guard: same school as the meeting (or a tower user).
                if user and (
                    user.is_superuser or user.role in ("ceo", "super_admin")
                    or user.school_id == meeting.school_id
                    or (_is_ceo(request.user))
                ):
                    BoardroomAttendee.objects.get_or_create(
                        meeting=meeting, user=user,
                        defaults={"status": "invited"})
            elif pid.startswith("s:"):
                sid = pid.split(":", 1)[1]
                staff = StaffRecord.objects.filter(
                    id=sid, school=meeting.school
                ).first()
                if staff:
                    BoardroomAttendee.objects.create(
                        meeting=meeting, name=staff.name, status="invited")

        messages.success(request, f"Meeting “{title}” scheduled.")
        return redirect("module_boardroom:meeting_detail", pk=meeting.pk)

    scope_school = None
    if request.GET.get("school"):
        scope_school = School.objects.filter(id=request.GET.get("school")).first()
    candidates = _candidates(request.user, scope_school)
    context = {
        "candidates": candidates,
        "is_ceo": _is_ceo(request.user),
        "schools_all": School.objects.all().order_by("name") if _is_ceo(request.user) else [],
        "default_date": timezone.now().strftime("%Y-%m-%d"),
        "default_time": (timezone.now() + timedelta(hours=1)).strftime("%H:%M"),
        "scope_school": scope_school,
    }
    return render(request, "boardroom/meeting_form.html", context)


@login_required
def meeting_detail(request, pk):
    meeting = get_object_or_404(
        BoardroomMeeting.objects.select_related("school", "host"), pk=pk)
    if not _scope_qs(request.user, BoardroomMeeting.objects.filter(pk=pk)).exists():
        messages.error(request, "You don't have access to that meeting.")
        return redirect("module_boardroom:meetings")

    can_manage = meeting.can_manage(request.user)
    now = timezone.now()
    is_live = meeting.status == "live" or (
        meeting.status == "scheduled" and meeting.start <= now <= meeting.end)
    context = {
        "meeting": meeting,
        "attendees": meeting.attendees.all(),
        "minutes_items": meeting.minutes_items.all(),
        "can_manage": can_manage,
        "is_ceo": _is_ceo(request.user),
        "is_live": is_live,
        "secretary": meeting.attendees.filter(role="secretary").first(),
        "now": now,
    }
    return render(request, "boardroom/meeting_detail.html", context)


@login_required
def meeting_room(request, pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    if not _scope_qs(request.user, BoardroomMeeting.objects.filter(pk=pk)).exists():
        messages.error(request, "You don't have access to that meeting.")
        return redirect("module_boardroom:meetings")

    if meeting.status == "scheduled":
        meeting.status = "live"
        meeting.save(update_fields=["status"])
    _ensure_attendee(meeting, request.user)

    display_name = (request.user.get_full_name() or request.user.username)
    from results.utils.meet import build_meet_url
    meet_url = build_meet_url(
        meeting.room_name, display_name,
        moderator=(request.user.pk == meeting.host_id),
    )
    context = {
        "meeting": meeting,
        "meet_url": meet_url,
        "display_name": display_name,
        "is_ceo": _is_ceo(request.user),
    }
    return render(request, "boardroom/meeting_room.html", context)


# ─────────────────────────────────────────────────────────────
# Actions
# ─────────────────────────────────────────────────────────────

@login_required
def meeting_set_secretary(request, pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    if not meeting.can_manage(request.user):
        messages.error(request, "Only the host or an admin can assign the secretary.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    attendee_id = request.POST.get("attendee_id")
    att = BoardroomAttendee.objects.filter(pk=attendee_id, meeting=meeting).first()
    if att is None:
        messages.error(request, "Attendee not found.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    BoardroomAttendee.objects.filter(meeting=meeting, role="secretary").update(role="member")
    att.role = "secretary"
    att.save(update_fields=["role"])
    messages.success(request, f"{att.display_name} is now the secretary (minutes taker).")
    return redirect("module_boardroom:meeting_detail", pk=pk)


@login_required
def meeting_minutes_add(request, pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    secretary = meeting.attendees.filter(role="secretary").first()
    allowed = meeting.can_manage(request.user) or (
        secretary is not None and secretary.user_id == request.user.id)
    if not allowed:
        messages.error(request, "Only the secretary or host can add minutes.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    topic = (request.POST.get("topic") or "").strip()
    if not topic:
        messages.error(request, "Minutes topic is required.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    MinutesItem.objects.create(
        meeting=meeting,
        topic=topic,
        discussion=(request.POST.get("discussion") or "").strip(),
        decision=(request.POST.get("decision") or "").strip(),
        action_owner=(request.POST.get("action_owner") or "").strip(),
        due_date=request.POST.get("due_date") or None,
        status=request.POST.get("status") or "open",
    )
    messages.success(request, "Minutes entry saved.")
    return redirect("module_boardroom:meeting_detail", pk=pk)


@login_required
def meeting_minutes_status(request, pk, item_pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    item = get_object_or_404(MinutesItem, pk=item_pk, meeting=meeting)
    if not meeting.can_manage(request.user):
        messages.error(request, "Only the host or an admin can update action status.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    new_status = request.POST.get("status")
    if new_status in dict(MinutesItem.STATUS_CHOICES):
        item.status = new_status
        item.save(update_fields=["status"])
        messages.success(request, "Action item updated.")
    return redirect("module_boardroom:meeting_detail", pk=pk)


@login_required
def meeting_end(request, pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    if not meeting.can_manage(request.user):
        messages.error(request, "Only the host or an admin can end the meeting.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    meeting.status = "ended"
    meeting.save(update_fields=["status"])
    BoardroomAttendee.objects.filter(meeting=meeting, is_present=True).update(
        status="attended")
    messages.success(request, "Meeting ended.")
    return redirect("module_boardroom:meeting_detail", pk=pk)


@login_required
def meeting_cancel(request, pk):
    meeting = get_object_or_404(BoardroomMeeting, pk=pk)
    if not meeting.can_manage(request.user):
        messages.error(request, "Only the host or an admin can cancel the meeting.")
        return redirect("module_boardroom:meeting_detail", pk=pk)
    meeting.status = "cancelled"
    meeting.save(update_fields=["status"])
    messages.success(request, "Meeting cancelled.")
    return redirect("module_boardroom:meetings")
