"""
Role portal views: Teacher / Parent / Student dashboards.

Thin wrappers around ``results.portal`` data services. All numbers are
computed from the existing models (no duplicates, no hard-coded stats)
and every query is scoped to the signed-in user's own school/records.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse

from .models import (
    Exam,
    Fee,
    FeeStructure,
    Invoice,
    ResultPublication,
    Student,
    User,
)
from .portal import (
    _current_term,
    is_accountant,
    is_school_chef,
    is_store_manager,
    parent_children,
    parent_dashboard_data,
    request_portal_nav,
    student_dashboard_data,
    teacher_dashboard_data,
)


# Note: _home_for_role is defined once above — do not duplicate.
def _home_for_role_live(user):
    role = getattr(user, "role", "")
    if user.is_superuser or role in ("ceo", "super_admin"):
        # Control Tower staff must never land on a school dashboard — that is
        # a cross-tenant exposure, not just a wrong link.
        return "ceo_dashboard"
    # A group director/office login belongs to a multi-campus account, so its
    # home is the Group Console — never a single school's dashboard.
    if role == "group_admin":
        return "group_console"
    # A group accountant, store manager or chef lands on the cumulative group
    # desk, then drills into one campus from there. A campus login keeps its
    # own campus desk below.
    from .group_access import group_for

    if group_for(user) is not None:
        if is_accountant(user):
            return "group_finance"
        if is_store_manager(user):
            return "group_store"
        if is_school_chef(user):
            return "group_kitchen"
    # Tuition identities resolve BEFORE the school role ladder. This helper is
    # what the shared shell's home link, portal_login and the news redirect
    # use, so it has to agree with login_view — otherwise a tuition tutor's
    # role='teacher' wins and the first click takes them to the ordinary
    # school Teacher Dashboard. Returns None for everyone else, which keeps
    # the school behaviour below untouched.
    try:
        from .tuition_auth import tuition_home_for
        tuition_home = tuition_home_for(user)
    except Exception:
        tuition_home = None
    if tuition_home:
        return tuition_home
    if not getattr(user, "school_id", None) and role not in ("student", "parent"):
        # An EduSport administrator created in the Control Tower has a login
        # but no school of its own (standalone clubs). Their dashboard is the
        # tenant workspace, not a school screen they cannot populate.
        try:
            from modules.edusport.access import memberships_for
            if memberships_for(user).exists():
                return "edusport:workspace"
        except Exception:
            pass
    # An accountant owns the finance workspace, not a teaching or generic
    # staff hub — checked before the role ladder so it is the same answer for
    # a "staff" login and for an accountant created from a teacher profile.
    if is_accountant(user):
        return "accountant_dashboard"
    # The store manager owns the store desk: ERP & Operations inside a portal
    # of their own, never the generic staff hub.
    if is_store_manager(user):
        return "module_erp:store_dashboard"
    # The chef owns the kitchen console, in the same portal shell.
    if is_school_chef(user):
        return "module_erp:chef_home"
    if role == "staff":
        return "staff_dashboard"

    return {
        "teacher": "teacher_dashboard",
        "admin": "school_admin_dashboard",
        "staff": "staff_dashboard",
        "student": "student_dashboard",
        "parent": "parent_dashboard",
    }.get(role, "dashboard")


def _home_for_role(user):
    """Cached ``_home_for_role_live`` (60 s).

    The live ladder asks the tuition tables whether the account owns a
    tuition identity, which cost two queries on every authenticated page via
    the portal shell's home link. The destination only changes when an
    account is granted or loses a tuition identity, so 60 s is safe.
    """
    from django.core.cache import cache
    key = ("home_for_role:%s:%s:%s:%s" % (
        user.pk, getattr(user, "role", ""), getattr(user, "school_id", None),
        getattr(user, "school_group_id", None)))
    cached = cache.get(key)
    if cached is not None:
        return cached
    result = _home_for_role_live(user)
    cache.set(key, result, 60)
    return result


def _portal_ctx(user, data, request=None):
    """Shared template context: nav, role, unread badge."""
    role = getattr(user, "role", "")
    try:
        home_url = reverse(_home_for_role(user))
    except Exception:
        home_url = "/"
    try:
        from .views import _sidebar_perms
        sidebar_perms = _sidebar_perms(user)
    except Exception:
        sidebar_perms = {}
    # Shared with the portal_shell context processor: one nav build per
    # request instead of two (the student fee/paper badges are not free).
    nav = request_portal_nav(request, role, user)
    if is_school_chef(user):
        _annotate_chef_nav(nav, request)
    return {
        "nav": nav,
        # Grouped sidebar (collapsible <details> in portal_base). Roles whose
        # items carry no `group` keep the flat list.
        # Short operational sidebars (store desk, kitchen) open every group:
        # collapsing them leaves a column of empty headings on arrival.
        "nav_grouped": _grouped_nav(
            nav, getattr(request, "path", None),
            open_all=(role == "teacher" or is_accountant(user)
                      or is_store_manager(user) or is_school_chef(user))),
        "portal_role": role,
        "unread": data.get("unread", 0) if isinstance(data, dict) else 0,
        "home_url": home_url,
        # The WhatsApp inbox is a school-admin screen. A chef, a store manager
        # or an accountant who clicks the bell is sent to the admin desk,
        # which sends them back again, so the bell is hidden for them here.
        "can_wa_inbox": bool(
            getattr(user, "is_superuser", False)
            or role in ("admin", "ceo", "group_admin")
        ),
        "sidebar_perms": sidebar_perms,
    }


def _annotate_chef_nav(nav, request):
    """Light the chef's open kitchen tab and show the live approval count.

    The kitchen rows share one path and differ only by ``?tab=``, so the shelf
    decides the active row here (the shell's path matching would light them
    all). The requisitions row carries the number actually waiting.
    """
    section = (request.GET.get("section") or "").strip() if request else ""
    tab = (request.GET.get("tab") or "").strip() if request else ""
    waiting = 0
    if request is not None:
        try:
            from modules.erp.models import KitchenRequisition
            school = getattr(request.user, "school", None)
            if school:
                waiting = KitchenRequisition.objects.filter(
                    school=school, status="awaiting_approval").count()
        except Exception:
            waiting = 0
    for item in nav:
        key = item.get("key")
        if not key:
            continue
        item["active"] = section == "kitchen" and tab == key
        if key == "requisitions" and waiting:
            item["badge"] = waiting


def _grouped_nav(nav, current_path=None, open_all=False):
    """Group nav items by their `group` key, never dropping one.

    Items without a group land in a trailing "More" section rather than
    disappearing. A group is marked ``open`` when it holds the page being
    viewed, so the current section is never collapsed on arrival.
    ``open_all`` seeds every section expanded (the teacher hub shows the
    whole map at once, like the design).
    """
    order, groups = [], {}
    for item in nav:
        g = item.get("group") or "More"
        if g not in groups:
            groups[g] = []
            order.append(g)
        groups[g].append(item)
    if not order:
        return None

    def paths(items, with_hash):
        out = set()
        for item in items:
            url = item.get("url") or ""
            has_hash = "#" in url
            if has_hash != with_hash:
                continue
            path = url.split("#")[0]
            if path:
                out.add(path)
        return out

    exact = [bool(current_path) and current_path in paths(groups[g], False) for g in order]
    any_match = any(exact)
    grouped = []
    for i, g in enumerate(order):
        opens = True if open_all else exact[i]
        if not opens and not any_match and current_path:
            opens = current_path in paths(groups[g], True)
        grouped.append({"label": g, "items": groups[g], "open": opens})
    return grouped


def _parent_display_helpers(data):
    """Presentation-only derived values for the parent dashboard.
    Adds new context keys; never renames or removes existing ones."""
    snap = data.get("snap") or {}
    # Position with medal for top 3 — computed from the child's real rank
    # in their class for the latest exam they sat (see _result_summary).
    rs = snap.get("results_summary") or {}
    pos = rs.get("position")
    cohort = rs.get("cohort_size")
    medals = {1: "\U0001F947", 2: "\U0001F948", 3: "\U0001F949"}
    if pos:
        data["position_display"] = f"{pos} of {cohort}" if cohort else str(pos)
    else:
        data["position_display"] = "—"
    data["position_exam"] = rs.get("exam_name") or None
    if pos:
        data["position_medal"] = medals.get(pos)
    # Outstanding fee, always positive, "KES X" format — real Invoice data.
    fees = snap.get("fees") or {}
    bal = fees.get("balance") or 0
    data["outstanding_display"] = f"{abs(int(round(bal))):,}"
    data["fee_context"] = (
        "In credit — no payment needed" if bal < 0
        else ("Fully paid 🎉" if bal == 0 else "Balance due this term")
    )
    data["fee_tone"] = "ic-green" if bal <= 0 else "ic-red"
    # Academic + attendance KPI displays (real snapshot values).
    avg = rs.get("average")
    data["academic_display"] = (f"{avg}%" if avg is not None else "—")
    att = snap.get("attendance_rate")
    if att is not None:
        target = 85
        data["attendance_display"] = f"{att}%"
        data["attendance_context"] = (
            f"{'Above' if att >= target else 'Below'} target of {target}%"
        )
    else:
        data["attendance_display"] = "—"
        data["attendance_context"] = "No attendance recorded yet"
    # Driver info from the vehicle's assigned driver
    transport = snap.get("transport")
    if transport and getattr(transport, "vehicle", None):
        drv = transport.vehicle.drivers.filter(status="active").first()
        if drv:
            data["driver_info"] = {"name": drv.name, "contact": drv.contact}
    return data


# ----------------------------------------------------------------------
# Parent fees statement (real billing data)
# ----------------------------------------------------------------------
@login_required
def parent_fee_statement(request):
    """Parent-facing fees statement: real invoices, payment history and the
    school's fee structures for the child's class. Replaces the old
    receipt_history redirect (which bounced parents to the accountant area)."""
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect(_home_for_role(user))
    children = parent_children(user)
    child = None
    selected = request.GET.get("child")
    if children:
        if selected:
            child = next((c for c in children if c.student_id == selected), None)
        child = child or children[0]
    ctx = _portal_ctx(user, {}, request)
    ctx.update({
        "children": children,
        "page_title": "Fees Statement",
        "page_subtitle": "Invoices • Payment History • Fee Structure",
    })
    if not child:
        ctx["no_child"] = True
        return render(request, "results/portal/parent_fee_statement.html", ctx)

    school = child.school
    invoices = Invoice.objects.filter(student=child).order_by("-academic_year", "-id")
    payments = Fee.objects.filter(student=child).order_by("-date_paid", "-id")[:50]
    structures = FeeStructure.objects.filter(
        school=school, student_class=child.student_class, is_active=True,
    ).order_by("-academic_year", "-id")

    billed = invoices.aggregate(t=Sum("grand_total"))["t"] or 0
    paid = invoices.aggregate(t=Sum("paid_amount"))["t"] or 0
    direct = (
        Fee.objects.filter(student=child, invoice_id__isnull=True)
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    paid_total = paid + direct
    ctx.update({
        "child": child,
        "selected": selected,
        "invoices": invoices,
        "payments": payments,
        "structures": structures,
        "billed_total": billed,
        "paid_total": paid_total,
        "outstanding": max(int(round(billed - paid_total)), 0),
        "in_credit": paid_total > billed,
        "in_credit_amount": max(int(round(paid_total - billed)), 0),
        "student_type": child.student_type,
    })
    return render(request, "results/portal/parent_fee_statement.html", ctx)


# ----------------------------------------------------------------------
# Teacher
# ----------------------------------------------------------------------
@login_required
def teacher_dashboard(request):
    user = request.user
    if getattr(user, "role", None) not in ("teacher", "staff"):
        return redirect(_home_for_role(user))
    if is_accountant(user):
        return redirect("accountant_dashboard")
    if is_store_manager(user):
        return redirect("module_erp:store_dashboard")
    if is_school_chef(user):
        return redirect("module_erp:chef_home")
    data = teacher_dashboard_data(user)
    ctx = _portal_ctx(user, data, request)
    ctx.update({
        "d": data,
        "page_title": "Teacher Dashboard",
        "page_subtitle": "My Teaching Hub • Plan • Teach • Assess • Inspire",
    })
    return render(request, "results/portal/teacher_dashboard.html", ctx)


def _private_communication_data(user):
    """Only the signed-in user's own conversations and notifications."""
    school = getattr(user, "school", None)
    memberships, notifications, unread = [], [], 0
    if school is not None:
        from modules.communication.models import (
            ConversationMember,
            Message,
            Notification,
        )

        memberships = list(
            ConversationMember.objects.filter(
                user=user,
                conversation__school=school,
                conversation__is_active=True,
            ).select_related("conversation").order_by("-conversation__created_at")
        )
        if memberships:
            # The inbox renders the last message and the unread count of every
            # row. Batch both onto the objects instead of letting each template
            # row run its own queries (that was two queries per conversation).
            from modules.communication.views import _annotate_conversations

            _annotate_conversations([m.conversation for m in memberships])
            ids = [m.conversation_id for m in memberships]
            condition = Q()
            for member in memberships:
                part = Q(conversation_id=member.conversation_id)
                if member.last_seen:
                    part &= Q(created_at__gt=member.last_seen)
                condition |= part
            counts = (
                Message.objects.filter(condition, is_deleted=False)
                .exclude(sender=user)
                .values("conversation_id")
                .annotate(n=Count("id"))
            )
            unread_map = {row["conversation_id"]: row["n"] for row in counts}
            for member in memberships:
                member.unread_count = unread_map.get(member.conversation_id, 0)
        notifications = list(
            Notification.objects.filter(school=school, user=user)
            .order_by("-created_at")[:50]
        )
        unread = Notification.objects.filter(
            school=school, user=user, is_read=False).count()
    return school, memberships, notifications, unread


# ----------------------------------------------------------------------
# Portal messaging (teacher, staff, parent, student)
# ----------------------------------------------------------------------
# Every portal except the school-admin hub has one private inbox. Each user
# starts a conversation with someone in their own school, replies in it, and
# sees only their own threads and notices.
PORTAL_MESSAGING_ROLES = ("teacher", "staff", "parent", "student")

# Who a portal user is allowed to see in the "New message" picker. Parents and
# students write to the school's adults; teachers and staff may also reach
# parents and students.
_SCHOOL_STAFF_ROLES = ("admin", "school_admin", "teacher", "staff")
_ROLE_LABELS = {
    "admin": "School Admin",
    "school_admin": "School Admin",
    "teacher": "Teacher",
    "staff": "Staff",
    "parent": "Parent",
    "student": "Student",
}
_ROLE_GROUPS = {
    "admin": ("Leadership", 0),
    "school_admin": ("Leadership", 0),
    "teacher": ("Teachers", 1),
    "staff": ("Staff", 2),
    "parent": ("Parents", 3),
    "student": ("Students", 4),
}


def _portal_contacts(user):
    """The people this portal user may start a conversation with.

    Same school only — a portal login never sees another tenant's staff.
    """
    school_id = getattr(user, "school_id", None)
    if not school_id:
        return []
    role = getattr(user, "role", "")
    allowed = list(_SCHOOL_STAFF_ROLES)
    if role in ("teacher", "staff"):
        allowed += ["parent", "student"]

    contacts, seen = [], set()
    rows = (
        User.objects.filter(school_id=school_id, role__in=allowed, is_active=True)
        .exclude(pk=user.pk)
        .order_by("first_name", "last_name", "username")[:400]
    )
    for person in rows:
        if person.pk in seen:
            continue
        seen.add(person.pk)
        label = (person.get_full_name() or person.username).strip()
        group, order = _ROLE_GROUPS.get(person.role, ("Other", 9))
        contacts.append({
            "value": f"u:{person.pk}",
            "name": label,
            "role": _ROLE_LABELS.get(person.role, (person.role or "User").title()),
            "initial": (label[:1] or "?").upper(),
            "group": group,
            "order": order,
        })
    contacts.sort(key=lambda c: (c["order"], c["name"].lower()))
    return contacts


def _portal_inbox_redirect(user):
    """The inbox this user owns, used for guards and after POSTs."""
    role = getattr(user, "role", "")
    if role == "parent":
        return "parent_communication"
    if role == "student":
        return "student_communication"
    return "teacher_communication"


def _render_portal_inbox(request, titles):
    user = request.user
    school, memberships, notifications, unread = _private_communication_data(user)
    ctx = _portal_ctx(user, {"unread": unread, "school": school}, request)
    ctx.update({
        "d": {"school": school},
        "school": school,
        "memberships": memberships,
        "notifications": notifications,
        "unread": unread,
        "contacts": _portal_contacts(user),
        "have_school": school is not None,
    })
    ctx.update(titles)
    return render(request, "results/portal/teacher_communication.html", ctx)


@login_required
def teacher_communication(request):
    """Private teacher/staff inbox: own conversations and own notices.

    Deliberately never loads the school-wide conversation list, alert logs or
    legacy school notification feed used by the admin Communication hub.
    """
    user = request.user
    if getattr(user, "role", None) not in ("teacher", "staff"):
        return redirect(_home_for_role(user))
    return _render_portal_inbox(request, {
        "page_title": "Communication",
        "page_subtitle": "My Messages • My Notifications",
    })


@login_required
def parent_communication(request):
    """Private parent inbox: own conversations and own notifications only."""
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect(_home_for_role(user))
    return _render_portal_inbox(request, {
        "page_title": "Notifications",
        "page_subtitle": "My Messages • My Alerts",
        "comm_title": "Notifications & Messages",
        "comm_subtitle": "Your private conversations and alerts — only you can see these.",
    })


@login_required
def student_communication(request):
    """Private student inbox: own conversations and own notices only."""
    user = request.user
    if getattr(user, "role", None) != "student":
        return redirect(_home_for_role(user))
    return _render_portal_inbox(request, {
        "page_title": "Communication",
        "page_subtitle": "My Messages • My Notices",
        "comm_title": "Messages",
        "comm_subtitle": "Talk to your teachers and school office — only you can see these.",
    })


def _portal_thread(request, pk, roles):
    """Shared body for opening one conversation from a portal."""
    from django.http import Http404
    from django.shortcuts import get_object_or_404
    from django.utils import timezone

    from modules.communication.models import Conversation

    user = request.user
    conv = get_object_or_404(Conversation, pk=pk)
    school_id = getattr(user, "school_id", None)
    # Membership is required: same-school alone is never enough, and a stray
    # membership row in another tenant is ignored.
    if not school_id or conv.school_id != school_id or not conv.is_active:
        raise Http404("Conversation not found")
    member = conv.members.filter(user=user).first()
    if member is None:
        raise Http404("Conversation not found")

    member.last_seen = timezone.now()
    member.save(update_fields=["last_seen"])

    msgs = list(
        conv.messages.filter(is_deleted=False)
        .select_related("sender")
        .order_by("created_at")
    )
    for msg in msgs:
        msg.mark_read_by(user)

    # Opening the thread is exactly where the "new message" notice points, so
    # that notice is now seen: clear it together with the message badge.
    try:
        from modules.communication.models import Notification
        Notification.objects.filter(
            user=user, is_read=False,
            action_url=reverse("portal_conversation", args=[conv.pk]),
        ).update(is_read=True)
        from django.core.cache import cache
        cache.delete(f"comm_unread:{user.pk}")
    except Exception:  # noqa: BLE001 — a badge must never break the thread
        pass

    school = getattr(user, "school", None)
    unread = 0
    try:
        from modules.communication.models import Notification
        unread = Notification.objects.filter(user=user, is_read=False).count()
    except Exception:  # noqa: BLE001 — badge only, never break the thread
        unread = 0

    ctx = _portal_ctx(user, {"unread": unread, "school": school}, request)
    ctx.update({
        "d": {"school": school},
        "school": school,
        "conv": conv,
        "portal_messages": msgs,
        "members": conv.members.select_related("user"),
        "inbox_url": _portal_inbox_redirect(user),
        "page_title": conv.title or "Conversation",
        "page_subtitle": conv.get_conversation_type_display(),
    })
    return render(request, "results/portal/portal_conversation.html", ctx)


@login_required
def portal_conversation(request, pk):
    """Open a conversation inside the portal shell (read + reply)."""
    user = request.user
    if getattr(user, "role", "") not in PORTAL_MESSAGING_ROLES:
        return redirect(_home_for_role(user))
    return _portal_thread(request, pk, PORTAL_MESSAGING_ROLES)


@login_required
def portal_message_start(request):
    """Start (or reopen) a private direct conversation with one contact."""
    from modules.communication.models import (
        Conversation, ConversationMember, Message,
    )

    user = request.user
    if getattr(user, "role", "") not in PORTAL_MESSAGING_ROLES:
        return redirect(_home_for_role(user))
    inbox = _portal_inbox_redirect(user)
    if request.method != "POST":
        return redirect(inbox)

    target = (request.POST.get("contact") or "").strip()
    school = getattr(user, "school", None)
    other = None
    if school is not None and target.startswith("u:"):
        other = (
            User.objects.filter(pk=target[2:], school=school, is_active=True)
            .exclude(pk=user.pk)
            .first()
        )
    # Never let a portal login open a thread with someone it may not see.
    allowed_values = {c["value"] for c in _portal_contacts(user)}
    if other is None or target not in allowed_values:
        messages.error(request, "Please choose someone from your school.")
        return redirect(inbox)

    content = (request.POST.get("content") or "").strip()
    if not content:
        messages.error(request, "Write a message before sending it.")
        return redirect(inbox)

    conv = (
        Conversation.objects.filter(
            school=school, conversation_type="direct", is_active=True,
            members__user=user,
        )
        .filter(members__user=other)
        .first()
    )
    if conv is None:
        conv = Conversation.objects.create(
            school=school,
            title=f"{user.get_full_name() or user.username} & "
                  f"{other.get_full_name() or other.username}",
            conversation_type="direct",
            created_by=user,
        )
        ConversationMember.objects.create(
            conversation=conv, user=user, is_admin=True)
        ConversationMember.objects.create(conversation=conv, user=other)

    Message.objects.create(
        conversation=conv, sender=user, content=content, message_type="text")

    try:
        from modules.communication.models import Notification
        Notification.objects.create(
            school=school, user=other,
            title=f"💬 New message from {user.get_full_name() or user.username}",
            body=content[:200],
            notification_type="info",
            action_url=reverse("portal_conversation", args=[conv.pk]),
        )
    except Exception:  # noqa: BLE001 — the message is already saved
        pass

    return redirect("portal_conversation", pk=conv.pk)


# ----------------------------------------------------------------------
# Staff (non-teaching) portal
# ----------------------------------------------------------------------
@login_required
def staff_dashboard(request):
    """Portal home for non-teaching staff logins created from the
    Add-Staff form. Reuses the teacher hub shell, which degrades gracefully
    when the account has no Teacher record (empty classes / schedule)."""
    user = request.user
    if getattr(user, "role", None) != "staff":
        return redirect(_home_for_role(user))
    if is_accountant(user):
        return redirect("accountant_dashboard")
    if is_store_manager(user):
        return redirect("module_erp:store_dashboard")
    if is_school_chef(user):
        return redirect("module_erp:chef_home")
    data = teacher_dashboard_data(user)
    ctx = _portal_ctx(user, data, request)
    ctx.update({
        "d": data,
        "page_title": "Staff Dashboard",
        "page_subtitle": "My Workspace • School Support Hub",
    })
    return render(request, "results/portal/teacher_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Parent
# ----------------------------------------------------------------------
@login_required
def parent_dashboard(request):
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect(_home_for_role(user))
    from .audit import log_event
    log_event(user, getattr(user, "school", None), "Visited parent portal dashboard",
              module="portal", model_name="Portal", request=request)
    selected = request.GET.get("child") or None
    data = parent_dashboard_data(user, selected_student_id=selected)
    helpers = _parent_display_helpers(data)
    ctx = _portal_ctx(user, data, request)
    ctx.update({
        "d": helpers,
        # Derived display values also exposed top-level so partials can use
        # them directly in {% include ... with value=... %}.
        **{k: v for k, v in helpers.items()},
        "selected": selected,
        "page_title": "Parent Dashboard",
        "page_subtitle": "Your Child's Journey • Academic • Wellbeing • Future",
    })
    # URL helpers (additive) so partials can link without nested template tags.
    from django.urls import reverse as _rev
    try:
        ctx["pay_url"] = _rev("module_payments:parent_payment_home")
    except Exception:
        ctx["pay_url"] = "#finance"
    try:
        ctx["results_url"] = _rev("parent_results")
    except Exception:
        ctx["results_url"] = "#academics"
    try:
        ctx["notifications_url"] = _rev("parent_communication")
    except Exception:
        ctx["notifications_url"] = "#"
    try:
        from results.help_reachout import get_help_reachout as _hr_get
        ctx["help_contact"] = _hr_get()
    except Exception:
        try:
            from results.models import HelpReachoutSettings
            ctx["help_contact"] = HelpReachoutSettings.objects.first()
        except Exception:
            pass
    return render(request, "results/portal/parent_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Student
# ----------------------------------------------------------------------
@login_required
def student_dashboard(request):
    from .audit import log_event
    _u = request.user
    log_event(_u, getattr(_u, "school", None), "Visited student portal dashboard",
              module="portal", model_name="Portal", request=request)
    user = request.user
    if getattr(user, "role", None) != "student":
        return redirect(_home_for_role(user))
    data = student_dashboard_data(user)
    if data is None:
        messages.error(request, "No student profile is linked to this account yet.")
        return redirect("login")
    ctx = _portal_ctx(user, data, request)
    ctx.update({
        "d": data,
        "page_title": "Student Dashboard",
        "page_subtitle": "Learn • Grow • Achieve",
    })
    return render(request, "results/portal/student_dashboard.html", ctx)


# ----------------------------------------------------------------------
# Student portal — exams, fees, library, report card PDF
# ----------------------------------------------------------------------
def _student_or_redirect(request):
    """``(student, None)`` for a signed-in student, else ``(None, redirect)``.

    Every student page resolves the learner from the session, never from a
    URL id, so a student can only ever read their own records.
    """
    user = request.user
    if getattr(user, "role", None) != "student":
        return None, redirect(_home_for_role(user))
    student = getattr(user, "student_profile", None)
    if student is None:
        messages.error(request, "No student profile is linked to this account yet.")
        return None, redirect("login")
    return student, None


@login_required
def student_exams(request):
    """The school's active papers for the current term and their state."""
    student, bounce = _student_or_redirect(request)
    if bounce:
        return bounce
    school = student.school
    term = _current_term(school)
    exams = Exam.objects.filter(school=school, is_active=True)
    if term:
        exams = exams.filter(term=term)
    if not exams.exists():
        exams = Exam.objects.filter(school=school, is_active=True)
    published = bool(
        student.student_class
        and ResultPublication.is_published(school, student.student_class)
    )
    ctx = _portal_ctx(request.user, {}, request)
    ctx.update({
        "student": student,
        "term": term,
        "exams": exams.order_by("year", "id"),
        "results_published": published,
        "page_title": "My Exams",
        "page_subtitle": "Papers and results for this term",
    })
    return render(request, "results/portal/student_exams.html", ctx)


@login_required
def student_fees(request):
    """Fee statement for the signed-in learner (same data as the parent view)."""
    student, bounce = _student_or_redirect(request)
    if bounce:
        return bounce
    school = student.school
    invoices = Invoice.objects.filter(student=student).order_by("-academic_year", "-id")
    payments = Fee.objects.filter(student=student).order_by("-date_paid", "-id")[:50]
    structures = FeeStructure.objects.filter(
        school=school, student_class=student.student_class, is_active=True,
    ).order_by("-academic_year", "-id")

    billed = invoices.aggregate(t=Sum("grand_total"))["t"] or 0
    paid = invoices.aggregate(t=Sum("paid_amount"))["t"] or 0
    direct = (
        Fee.objects.filter(student=student, invoice_id__isnull=True)
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    paid_total = paid + direct
    balance = max(int(round(billed - paid_total)), 0)

    ctx = _portal_ctx(request.user, {}, request)
    ctx.update({
        "child": student,
        "children": [student],
        "selected": None,
        "invoices": invoices,
        "payments": payments,
        "structures": structures,
        "billed": billed,
        "paid_total": paid_total,
        "balance": balance,
        "paid_pct": int(round(100 * float(paid_total) / float(billed))) if billed else 0,
        "back_url": reverse("student_dashboard"),
        "page_title": "Fees Statement",
        "page_subtitle": "Invoices • Payment History • Fee Structure",
    })
    return render(request, "results/portal/parent_fee_statement.html", ctx)


@login_required
def student_library(request):
    """Own library position: loans, reservations and unpaid fines."""
    student, bounce = _student_or_redirect(request)
    if bounce:
        return bounce
    loans = reservations = fines = []
    unpaid = 0
    try:
        from modules.library.models import BookFine, BookLoan, BookReservation

        loans = list(
            BookLoan.objects.filter(student=student)
            .select_related("copy__book")
            .order_by("-borrowed_at")[:40]
        )
        reservations = list(
            BookReservation.objects.filter(student=student)
            .select_related("book")
            .exclude(status="cancelled")
            .order_by("created_at")[:20]
        )
        fines = list(
            BookFine.objects.filter(student=student).select_related("loan__copy__book")
            .order_by("-created_at")[:20]
        )
        unpaid = sum(
            (f.amount for f in fines if f.status == "unpaid"), start=0
        )
    except Exception:  # noqa: BLE001 — module optional
        pass
    ctx = _portal_ctx(request.user, {}, request)
    ctx.update({
        "student": student,
        "loans": loans,
        "reservations": reservations,
        "fines": fines,
        "unpaid_total": unpaid,
        "active_loans": [ln for ln in loans if ln.status == "borrowed"],
        "page_title": "My Library",
        "page_subtitle": "Loans • Reservations • Fines",
    })
    return render(request, "results/portal/student_library.html", ctx)


@login_required
def student_report_card_pdf(request):
    """Download the signed-in learner's own published report card as a PDF."""
    from django.http import HttpResponse

    student, bounce = _student_or_redirect(request)
    if bounce:
        return bounce
    school = student.school
    from .report_cards import published_exam_rows

    # Only exams published to this learner's class can be downloaded — the
    # ?exam= parameter can never open an unpublished one.
    rows = published_exam_rows(student)
    if not rows:
        messages.warning(request, "Your results have not been published yet.")
        return redirect("student_results")
    wanted = (request.GET.get("exam") or "").strip()
    exam = None
    if wanted.isdigit():
        exam = next(
            (r["exam"] for r in rows if r["exam"].id == int(wanted)), None)
    exam = exam or rows[-1]["exam"]

    from .portal_modules import _render_report_pdf

    pdf = _render_report_pdf(school, student, exam, request)
    if pdf is None:
        messages.warning(request, "Your report card could not be generated yet.")
        return redirect("student_results")
    try:
        from .audit import EVENT_TYPE_REPORT_CARD, log_event

        log_event(request.user, school, f"Downloaded own report card (PDF): {student.name}",
                  action_type=EVENT_TYPE_REPORT_CARD, module="portal",
                  model_name="ReportCard", object_id=student.id, request=request)
    except Exception:  # noqa: BLE001 — audit never blocks the download
        pass
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = (
        f'attachment; filename="report_card_{student.student_id or student.id}.pdf"'
    )
    return resp


# ----------------------------------------------------------------------
# Portal login (CODE:IDENTIFIER forms)
# ----------------------------------------------------------------------
def portal_login(request):
    """Dedicated login for the school-code portal formats.

    Students:    CODE:STUDENT-ID  + student ID as password
    Parents:     CODE:PHONE       + phone number as password
    Teachers:    normal username/password issued by the school
    """
    if request.user.is_authenticated:
        return redirect(_home_for_role(request.user))
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""

        # Portal identifiers (SCHOOL-CODE:STUDENT-ID / SCHOOL-CODE:PHONE) are
        # short and predictable, so this form needs the same brute-force guard
        # as /login/: a failure counter per IP+identifier and per IP, kept in
        # the shared cache so every worker agrees. Checked before the password
        # hash so a flood cannot burn CPU.
        from . import login_throttle

        if login_throttle.is_locked(request, username):
            messages.error(
                request,
                "Too many failed sign-in attempts. Please wait 15 minutes "
                "and try again.",
            )
            return render(request, "results/portal/login.html", status=429)

        user = authenticate(request, username=username, password=password)
        if user is not None:
            login_throttle.clear(request, username)
            login(request, user)
            return redirect(_home_for_role(user))
        login_throttle.record_failure(request, username)
        messages.error(request, "Invalid credentials. Check your school code, ID and password.")
    return render(request, "results/portal/login.html")


