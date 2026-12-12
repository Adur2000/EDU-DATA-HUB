"""Accommodation module views.

All data comes from real ORM queries scoped to the logged-in user's school.
Includes the Bed Allocations dashboard with live analytics, the
Allocate-Bed modal endpoint, vacating, CSV download, and full CRUD for
Dorms, Rooms, Beds and Bed Types.
"""
import csv
import logging

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from functools import wraps

from results.group_access import has_school_admin_rights
from results.models import AuditLog, School, Student
from results.views import require_perm
from .forms import (
    BedAllocationForm,
    BedForm,
    BedTypeForm,
    DormitoryForm,
    RoomForm,
)
from .models import Bed, BedAllocation, BedType, Dormitory, Room

logger = logging.getLogger(__name__)

User = get_user_model()


def _user_school(user):
    """Resolve the acting user's school (same convention as core views)."""
    if getattr(user, "school", None) is not None:
        return user.school
    admin = getattr(user, "schooladmin", None)
    if admin is not None and admin.school_id is not None:
        return admin.school
    return None


def accommodation_required(view_func):
    """Admins always pass; staff/teachers need can_access_accommodation."""
    return require_perm("can_access_accommodation")(view_func)


def _safe_next(request, fallback):
    candidate = request.POST.get("next") or request.GET.get("next")
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}
    ):
        return candidate
    return fallback


def _log(user, school, action, details, obj):
    AuditLog.objects.create(
        user=user,
        school=school,
        action=action,
        action_type="update" if "Edited" in action else "create" if "Added" in action else "delete",
        action_details=details[:255],
        model_name=obj.__class__.__name__,
        object_id=str(getattr(obj, "id", "")),
        ip_address=None,
    )


# =========================================================
# BED ALLOCATIONS DASHBOARD
# =========================================================
BOARDING_TYPES = ("Boarding", "Weekly Boarding")


def _dorm_rollup(school):
    """Per-dormitory bed totals, shared by the dashboard and the reports page."""
    return (
        Dormitory.objects.filter(school=school)
        .annotate(
            bed_total=Count("rooms__beds", distinct=True),
            occupied_total=Count(
                "rooms__beds", filter=Q(rooms__beds__is_occupied=True), distinct=True
            ),
            maintenance_total=Count(
                "rooms__beds",
                filter=Q(rooms__beds__is_under_maintenance=True),
                distinct=True,
            ),
            vacant_total=Count(
                "rooms__beds",
                filter=Q(
                    rooms__beds__is_occupied=False,
                    rooms__beds__is_under_maintenance=False,
                ),
                distinct=True,
            ),
            room_total=Count("rooms", distinct=True),
        )
        .order_by("name")
    )


def _boarding_waiting(school):
    """Boarders on the register that hold no bed right now."""
    housed = BedAllocation.objects.filter(
        school=school, is_active=True
    ).values("student_id")
    return Student.objects.filter(
        school=school, student_type__in=BOARDING_TYPES
    ).exclude(pk__in=housed)


def _attention_items(school, dorms):
    """The 'Needs attention' list: what a matron has to fix today."""
    items = []

    waiting = _boarding_waiting(school).count()
    if waiting:
        items.append({
            "icon": "🛏",
            "text": ("1 boarder has no bed yet" if waiting == 1
                     else f"{waiting} boarders have no bed yet"),
            "link_label": "Allocate now",
            "link_url": "",
            "modal": "allocate",
        })

    maintenance = Bed.objects.filter(
        room__dormitory__school=school, is_under_maintenance=True
    )
    maintenance_count = maintenance.count()
    if maintenance_count:
        rooms = maintenance.values("room_id").distinct().count()
        items.append({
            "icon": "🔧",
            "text": (
                f"{maintenance_count} bed is under maintenance in {rooms} "
                f"room{'s' if rooms != 1 else ''}"
                if maintenance_count == 1
                else f"{maintenance_count} beds are under maintenance in {rooms} "
                     f"room{'s' if rooms != 1 else ''}"
            ),
            "link_label": "Open beds page",
            "link_url": reverse("module_accommodation:bed_list"),
        })

    over_capacity = (
        Room.objects.filter(dormitory__school=school, capacity__gt=0)
        .annotate(bed_count=Count("beds"))
        .filter(bed_count__gt=F("capacity"))
        .order_by("-bed_count")[:2]
    )
    for room in over_capacity:
        items.append({
            "icon": "⚠️",
            "text": (f"Room {room.room_number} has {room.bed_count} beds, "
                     f"capacity {room.capacity}"),
            "link_label": "Review rooms",
            "link_url": reverse("module_accommodation:room_list"),
        })

    for dorm in dorms:
        if dorm.warden_id is None:
            items.append({
                "icon": "🧑‍💼",
                "text": f"{dorm.name} has no warden",
                "link_label": "Manage dorms",
                "link_url": reverse("module_accommodation:dorm_list"),
            })

    return items[:5]


def _bed_map(school, dorm_id):
    """Dorm chips + room/bed grid for the bed-map card."""
    dorms = list(Dormitory.objects.filter(school=school).order_by("name"))
    selected = None
    if dorm_id:
        selected = next((d for d in dorms if str(d.pk) == str(dorm_id)), None)
    if selected is None:
        selected = next((d for d in dorms if d.rooms.exists()), dorms[0] if dorms else None)

    rooms = []
    if selected is not None:
        room_list = list(Room.objects.filter(dormitory=selected).order_by("room_number"))
        beds = list(
            Bed.objects.filter(room__in=room_list).order_by("bed_number")
        )
        active = {
            alloc.bed_id: alloc
            for alloc in BedAllocation.objects.filter(
                bed__in=beds, is_active=True
            ).select_related("student")
        }
        by_room = {}
        for bed in beds:
            alloc = active.get(bed.pk)
            by_room.setdefault(bed.room_id, []).append({
                "number": bed.bed_number,
                "status": (
                    "maintenance" if bed.is_under_maintenance
                    else "occupied" if bed.is_occupied else "vacant"
                ),
                "occupant": alloc.student.name if alloc else "",
                "alloc_id": alloc.pk if alloc else None,
            })
        for room in room_list:
            room_beds = by_room.get(room.pk, [])
            rooms.append({
                "room": room,
                "beds": room_beds,
                "occupied": sum(1 for b in room_beds if b["status"] == "occupied"),
                "total": len(room_beds),
            })
    return selected, dorms, rooms


@accommodation_required
def bed_allocations(request):
    school = _user_school(request.user)
    date_filter = request.GET.get("date") or ""
    search = (request.GET.get("q") or "").strip()
    dorm_filter = request.GET.get("dorm") or ""
    status_filter = request.GET.get("status") or ""
    show_all = request.GET.get("all") == "1"

    dorm_rollup = list(_dorm_rollup(school))
    total_beds = sum(d.bed_total for d in dorm_rollup)
    occupied_beds = sum(d.occupied_total for d in dorm_rollup)
    maintenance_beds = sum(d.maintenance_total for d in dorm_rollup)
    vacant_beds = max(0, total_beds - occupied_beds - maintenance_beds)
    total_rooms = Room.objects.filter(dormitory__school=school).count()
    total_dorms = len(dorm_rollup)

    allocation_pct = round((occupied_beds / total_beds) * 100, 1) if total_beds else 0
    # Circle math: r=54, circumference ~= 339.3
    dash_offset = round(339.3 * (1 - min(allocation_pct, 100) / 100), 1)

    dorm_rows = []
    for dorm in dorm_rollup:
        pct = round((dorm.occupied_total / dorm.bed_total) * 100) if dorm.bed_total else 0
        dorm_rows.append({
            "dorm": dorm,
            "occupied": dorm.occupied_total,
            "total": dorm.bed_total,
            "pct": pct,
            "bar": (
                "full" if dorm.bed_total and dorm.occupied_total >= dorm.bed_total
                else "high" if pct >= 90 else "ok"
            ),
        })

    allocations = (
        BedAllocation.objects.select_related(
            "bed", "bed__room", "bed__room__dormitory", "student", "allocated_by"
        ).filter(school=school)
    )
    if date_filter:
        allocations = allocations.filter(allocated_date__date=date_filter)
    if search:
        allocations = allocations.filter(
            Q(student__name__icontains=search)
            | Q(student__student_id__icontains=search)
        )
    if dorm_filter:
        allocations = allocations.filter(bed__room__dormitory_id=dorm_filter)
    if status_filter == "active":
        allocations = allocations.filter(is_active=True)
    elif status_filter == "vacated":
        allocations = allocations.filter(is_active=False)
    allocations = allocations.order_by("-allocated_date")

    allocation_total = allocations.count()
    allocation_rows = list(allocations if show_all else allocations[:12])

    selected_dorm, dorms, bed_map_rooms = _bed_map(school, dorm_filter or request.GET.get("map"))

    beds = (
        Bed.objects.filter(room__dormitory__school=school)
        .select_related("room", "room__dormitory")
        .order_by("room__dormitory__name", "room__room_number", "bed_number")
    )
    occupants = {
        alloc.bed_id: alloc.student.name
        for alloc in BedAllocation.objects.filter(
            bed__in=beds, is_active=True
        ).select_related("student")
    }
    bed_options = [
        {
            "id": bed.pk,
            "label": f"{bed.room.dormitory.name} · {bed.room.room_number} · {bed.bed_number}",
            "occupant": occupants.get(bed.pk, ""),
        }
        for bed in beds
    ]

    context = {
        "school": school,
        "tab": "allocations" if request.GET.get("tab") == "allocations" else "overview",
        # Importing a bed roll-up is an admin action: the linked group head
        # office holds it on every campus, exactly like that campus's admin.
        "can_import": bool(
            has_school_admin_rights(request.user)
        ),
        "allocations": allocation_rows,
        "allocation_total": allocation_total,
        "allocations_capped": len(allocation_rows) < allocation_total,
        "show_all_allocations": show_all,
        "search": search,
        "dorm_filter": dorm_filter,
        "status_filter": status_filter,
        "allocated_beds_count": occupied_beds,
        "vacant_beds_count": vacant_beds,
        "maintenance_beds_count": maintenance_beds,
        "total_beds_count": total_beds,
        "total_rooms_count": total_rooms,
        "total_dorms_count": total_dorms,
        "allocation_pct": allocation_pct,
        "dash_offset": dash_offset,
        "dorm_rows": dorm_rows,
        "attention": _attention_items(school, dorm_rollup),
        "selected_dorm": selected_dorm,
        "bed_map_rooms": bed_map_rooms,
        "bed_options": bed_options,
        "waiting_boarders": _boarding_waiting(school).count(),
        "as_at": date_filter or timezone.localdate(),
        "current_date": date_filter or timezone.localdate(),
        "date_filter": date_filter,
        # modal selects
        "form": BedAllocationForm(school=school),
        "vacant_beds": Bed.objects.filter(
            room__dormitory__school=school,
            is_occupied=False,
            is_under_maintenance=False,
        ).select_related("room", "room__dormitory", "bed_type"),
        "dormitories": Dormitory.objects.filter(school=school, is_active=True),
    }
    return render(request, "accommodation/bed_allocations.html", context)


@accommodation_required
@transaction.atomic
def move_bed(request, allocation_id):
    """Move a student to another bed, swapping when the target is taken."""
    school = _user_school(request.user)
    if request.method != "POST":
        return redirect("module_accommodation:bed_allocations")

    allocation = get_object_or_404(
        BedAllocation, pk=allocation_id, school=school, is_active=True
    )
    target = get_object_or_404(
        Bed, pk=request.POST.get("bed"), room__dormitory__school=school
    )

    if target.pk == allocation.bed_id:
        messages.info(request, f"{allocation.student.name} is already in that bed.")
        return redirect(_safe_next(request, reverse("module_accommodation:bed_allocations")))
    if target.is_under_maintenance:
        messages.error(request, "That bed is under maintenance — pick another one.")
        return redirect(_safe_next(request, reverse("module_accommodation:bed_allocations")))

    previous_bed = allocation.bed
    tenant = BedAllocation.objects.filter(bed=target, is_active=True).select_related(
        "student"
    ).first()

    if tenant is not None:
        # Swap the two boarders. The partial unique constraint only looks at
        # active rows, so parking the other row inactive while the first one
        # moves keeps both beds valid throughout the transaction.
        tenant.is_active = False
        tenant.save(update_fields=["is_active"])
        allocation.bed = target
        allocation.save(update_fields=["bed"])
        tenant.bed = previous_bed
        tenant.is_active = True
        tenant.save(update_fields=["bed", "is_active"])
        Bed.objects.filter(pk__in=[previous_bed.pk, target.pk]).update(is_occupied=True)
        _log(
            request.user, school, "Swapped beds",
            f"Swapped {allocation.student} and {tenant.student} "
            f"({previous_bed} ↔ {target})", allocation,
        )
        messages.success(
            request,
            f"Swapped {allocation.student.name} and {tenant.student.name}.",
        )
    else:
        allocation.bed = target
        allocation.save(update_fields=["bed"])
        Bed.objects.filter(pk=previous_bed.pk).update(is_occupied=False)
        Bed.objects.filter(pk=target.pk).update(is_occupied=True)
        _log(
            request.user, school, "Moved bed",
            f"Moved {allocation.student} from {previous_bed} to {target}", allocation,
        )
        messages.success(
            request,
            f"{allocation.student.name} moved to {target}.",
        )

    return redirect(_safe_next(request, reverse("module_accommodation:bed_allocations")))


@accommodation_required
def reports(request):
    """Boarding occupancy reports for the module."""
    school = _user_school(request.user)
    dorm_rollup = list(_dorm_rollup(school))
    maintenance = (
        Bed.objects.filter(room__dormitory__school=school, is_under_maintenance=True)
        .select_related("room", "room__dormitory")
        .order_by("room__dormitory__name", "room__room_number", "bed_number")
    )
    waiting = (
        _boarding_waiting(school)
        .select_related("student_class")
        .order_by("name")[:50]
    )
    over_capacity = (
        Room.objects.filter(dormitory__school=school, capacity__gt=0)
        .annotate(bed_count=Count("beds"))
        .filter(bed_count__gt=F("capacity"))
        .select_related("dormitory")
        .order_by("dormitory__name", "room_number")
    )
    return render(request, "accommodation/reports.html", {
        "school": school,
        "dorms": dorm_rollup,
        "maintenance_beds": maintenance,
        "waiting_boarders": waiting,
        "over_capacity_rooms": over_capacity,
    })


@accommodation_required
@transaction.atomic
def allocate_bed(request):
    school = _user_school(request.user)
    if request.method != "POST":
        return redirect("module_accommodation:bed_allocations")

    form = BedAllocationForm(request.POST, school=school)
    if form.is_valid():
        allocation = form.save(commit=False)
        bed = allocation.bed
        # Re-check inside the transaction to avoid races.
        if bed.is_occupied or bed.is_under_maintenance:
            messages.error(request, "That bed just became unavailable. Try again.")
            return redirect("module_accommodation:bed_allocations")
        allocation.school = school
        allocation.allocated_by = request.user
        allocation.is_active = True
        allocation.save()
        Bed.objects.filter(pk=bed.pk).update(is_occupied=True)
        _log(
            request.user, school, "Allocated bed",
            f"Allocated {allocation.student} to {bed}", allocation,
        )
        messages.success(
            request,
            f"Bed allocated: {allocation.student.name} → {bed}",
        )
    else:
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect(_safe_next(request, reverse("module_accommodation:bed_allocations")))


@accommodation_required
@transaction.atomic
def vacate_bed(request, allocation_id):
    school = _user_school(request.user)
    allocation = get_object_or_404(
        BedAllocation, pk=allocation_id, school=school, is_active=True
    )
    allocation.is_active = False
    allocation.vacated_date = timezone.now()
    allocation.save(update_fields=["is_active", "vacated_date"])
    Bed.objects.filter(pk=allocation.bed_id).update(is_occupied=False)
    _log(
        request.user, school, "Vacated bed",
        f"Vacated {allocation.student} from {allocation.bed}", allocation,
    )
    messages.success(request, f"{allocation.student.name} vacated {allocation.bed}.")
    return redirect(
        _safe_next(request, reverse("module_accommodation:bed_allocations"))
    )


@accommodation_required
def allocation_delete(request, allocation_id):
    school = _user_school(request.user)
    allocation = get_object_or_404(BedAllocation, pk=allocation_id, school=school)
    if allocation.is_active:
        Bed.objects.filter(pk=allocation.bed_id).update(is_occupied=False)
    allocation.delete()
    _log(request.user, school, "Deleted allocation", f"{allocation}", allocation)
    messages.success(request, "Allocation record deleted.")
    return redirect(_safe_next(request, reverse("module_accommodation:bed_allocations")))


@accommodation_required
def allocations_download(request):
    school = _user_school(request.user)
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="bed_allocations_{timezone.localdate()}.csv"'
    )
    writer = csv.writer(response)
    writer.writerow(
        ["Student", "Adm. #", "Dorm", "Room", "Bed", "Allocated Date",
         "Status", "Vacated Date"]
    )
    qs = (
        BedAllocation.objects.select_related(
            "bed", "bed__room", "bed__room__dormitory", "student"
        )
        .filter(school=school)
        .order_by("-allocated_date")
    )
    date_filter = request.GET.get("date")
    if date_filter:
        qs = qs.filter(allocated_date__date=date_filter)
    for a in qs:
        writer.writerow(
            [
                a.student.name,
                a.student.student_id,
                a.bed.room.dormitory.name,
                a.bed.room.room_number,
                a.bed.bed_number,
                timezone.localtime(a.allocated_date).strftime("%Y-%m-%d %H:%M"),
                "Active" if a.is_active else "Vacated",
                (
                    timezone.localtime(a.vacated_date).strftime("%Y-%m-%d %H:%M")
                    if a.vacated_date
                    else ""
                ),
            ]
        )
    return response


# =========================================================
# DORMS CRUD
# =========================================================
@accommodation_required
def dorm_list(request):
    school = _user_school(request.user)
    dorms = (
        Dormitory.objects.filter(school=school)
        .annotate(
            room_total=Count("rooms", distinct=True),
            bed_total=Count("rooms__beds", distinct=True),
            occupied_total=Count(
                "rooms__beds", filter=Q(rooms__beds__is_occupied=True), distinct=True
            ),
        )
    )
    form = DormitoryForm()
    wardens = User.objects.filter(
        Q(school=school) | Q(schooladmin__school=school)
    ).distinct()
    return render(
        request,
        "accommodation/dorm_list.html",
        {"dorms": dorms, "form": form, "wardens": wardens},
    )


@accommodation_required
def dorm_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        form = DormitoryForm(request.POST)
        if form.is_valid():
            dorm = form.save(commit=False)
            dorm.school = school
            dorm.save()
            _log(request.user, school, "Added dormitory", f"{dorm.name}", dorm)
            messages.success(request, f"Dormitory '{dorm.name}' created.")
            return redirect("module_accommodation:dorm_list")
    return redirect("module_accommodation:dorm_list")


@accommodation_required
def dorm_edit(request, pk):
    school = _user_school(request.user)
    dorm = get_object_or_404(Dormitory, pk=pk, school=school)
    if request.method == "POST":
        form = DormitoryForm(request.POST, instance=dorm)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.school = school
            obj.save()
            _log(request.user, school, "Edited dormitory", f"{dorm.name}", dorm)
            messages.success(request, "Dormitory updated.")
    return redirect("module_accommodation:dorm_list")


@accommodation_required
def dorm_delete(request, pk):
    school = _user_school(request.user)
    dorm = get_object_or_404(Dormitory, pk=pk, school=school)
    if request.method == "POST":
        dorm.delete()
        _log(request.user, school, "Deleted dormitory", dorm.name, dorm)
        messages.success(request, f"Dormitory '{dorm.name}' deleted.")
    return redirect("module_accommodation:dorm_list")


# =========================================================
# ROOMS CRUD
# =========================================================
@accommodation_required
def room_list(request):
    school = _user_school(request.user)
    rooms = (
        Room.objects.filter(dormitory__school=school)
        .select_related("dormitory")
        .annotate(
            bed_total=Count("beds", distinct=True),
            occupied_beds=Count(
                "beds", filter=Q(beds__is_occupied=True), distinct=True
            ),
        )
    )
    return render(
        request,
        "accommodation/room_list.html",
        {"rooms": rooms, "form": RoomForm(school=school),
         "dormitories": Dormitory.objects.filter(school=school)},
    )


@accommodation_required
def room_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        form = RoomForm(request.POST, school=school)
        if form.is_valid():
            room = form.save(commit=False)
            if room.dormitory.school_id != school.id:
                messages.error(request, "Invalid dormitory.")
                return redirect("module_accommodation:room_list")
            room.save()
            _log(request.user, school, "Added room", str(room), room)
            messages.success(request, f"Room '{room.room_number}' created.")
            return redirect("module_accommodation:room_list")
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("module_accommodation:room_list")


@accommodation_required
def room_edit(request, pk):
    school = _user_school(request.user)
    room = get_object_or_404(Room, pk=pk, dormitory__school=school)
    if request.method == "POST":
        form = RoomForm(request.POST, instance=room, school=school)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.dormitory.school_id != school.id:
                messages.error(request, "Invalid dormitory.")
            else:
                obj.save()
                _log(request.user, school, "Edited room", str(room), room)
                messages.success(request, "Room updated.")
    return redirect("module_accommodation:room_list")


@accommodation_required
def room_delete(request, pk):
    school = _user_school(request.user)
    room = get_object_or_404(Room, pk=pk, dormitory__school=school)
    if request.method == "POST":
        room.delete()
        _log(request.user, school, "Deleted room", str(room), room)
        messages.success(request, f"Room '{room.room_number}' deleted.")
    return redirect("module_accommodation:room_list")


# =========================================================
# BEDS CRUD
# =========================================================
@accommodation_required
def bed_list(request):
    school = _user_school(request.user)
    beds = (
        Bed.objects.filter(room__dormitory__school=school)
        .select_related("room", "room__dormitory", "bed_type")
    )
    return render(
        request,
        "accommodation/bed_list.html",
        {"beds": beds, "form": BedForm(school=school),
         "rooms": Room.objects.filter(dormitory__school=school).select_related("dormitory"),
         "bed_types": BedType.objects.filter(school=school)},
    )


@accommodation_required
def bed_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        form = BedForm(request.POST, school=school)
        if form.is_valid():
            bed = form.save(commit=False)
            if bed.room.dormitory.school_id != school.id:
                messages.error(request, "Invalid room.")
                return redirect("module_accommodation:bed_list")
            bed.save()
            _log(request.user, school, "Added bed", str(bed), bed)
            messages.success(request, f"Bed '{bed.bed_number}' created.")
            return redirect("module_accommodation:bed_list")
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("module_accommodation:bed_list")


@accommodation_required
def bed_edit(request, pk):
    school = _user_school(request.user)
    bed = get_object_or_404(Bed, pk=pk, room__dormitory__school=school)
    if request.method == "POST":
        form = BedForm(request.POST, instance=bed, school=school)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.room.dormitory.school_id != school.id:
                messages.error(request, "Invalid room.")
            else:
                obj.save()
                _log(request.user, school, "Edited bed", str(bed), bed)
                messages.success(request, "Bed updated.")
    return redirect("module_accommodation:bed_list")


@accommodation_required
def bed_delete(request, pk):
    school = _user_school(request.user)
    bed = get_object_or_404(Bed, pk=pk, room__dormitory__school=school)
    if request.method == "POST":
        bed.delete()
        _log(request.user, school, "Deleted bed", str(bed), bed)
        messages.success(request, f"Bed '{bed.bed_number}' deleted.")
    return redirect("module_accommodation:bed_list")


# =========================================================
# BED TYPES CRUD
# =========================================================
@accommodation_required
def bedtype_list(request):
    school = _user_school(request.user)
    types = BedType.objects.filter(school=school).annotate(
        bed_total=Count("beds", distinct=True)
    )
    # Editing happens in the same card as adding, so the form never floats
    # over the table. "?edit=<id>" fills it with that bed type.
    edit_obj = None
    edit_id = (request.GET.get("edit") or "").strip()
    if edit_id.isdigit():
        edit_obj = BedType.objects.filter(pk=edit_id, school=school).first()
    form = BedTypeForm(instance=edit_obj) if edit_obj else BedTypeForm()
    return render(
        request,
        "accommodation/bedtype_list.html",
        {"types": types, "form": form, "edit_obj": edit_obj},
    )


@accommodation_required
def bedtype_add(request):
    school = _user_school(request.user)
    if request.method == "POST":
        form = BedTypeForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.school = school
            obj.save()
            _log(request.user, school, "Added bed type", obj.name, obj)
            messages.success(request, f"Bed type '{obj.name}' created.")
            return redirect("module_accommodation:bedtype_list")
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("module_accommodation:bedtype_list")


@accommodation_required
def bedtype_edit(request, pk):
    school = _user_school(request.user)
    obj = get_object_or_404(BedType, pk=pk, school=school)
    if request.method == "POST":
        form = BedTypeForm(request.POST, instance=obj)
        if form.is_valid():
            saved = form.save(commit=False)
            saved.school = school
            saved.save()
            _log(request.user, school, "Edited bed type", obj.name, obj)
            messages.success(request, "Bed type updated.")
    return redirect("module_accommodation:bedtype_list")


@accommodation_required
def bedtype_delete(request, pk):
    school = _user_school(request.user)
    obj = get_object_or_404(BedType, pk=pk, school=school)
    if request.method == "POST":
        try:
            obj.delete()
            _log(request.user, school, "Deleted bed type", obj.name, obj)
            messages.success(request, f"Bed type '{obj.name}' deleted.")
        except Exception:
            messages.error(
                request,
                "Cannot delete: beds of this type exist. Reassign them first.",
            )
    return redirect("module_accommodation:bedtype_list")
