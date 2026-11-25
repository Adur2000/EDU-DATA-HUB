"""
Module 3: School Transport & Fleet Management — Views
All views are function-based, school-scoped, and gated with
@login_required + @subscription_required following the existing convention.
"""
import hmac
import io
import json
import logging
import math
import os
import qrcode
import time
from decimal import Decimal
from datetime import date, timedelta, timezone as dt_timezone

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from results.views import require_perm, has_perm_flag
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse, HttpResponseForbidden
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.core.files.base import ContentFile
from django.db.models import Sum, Count, Q, Avg

from results.decorators import subscription_required
from results.models import School, Student, AcademicYear

from . import tracking
from .models import (
    Vehicle, Driver, TransportRoute, RouteStop,
    StudentBusAssignment, BoardingRecord,
    MaintenanceRecord, FuelRecord, SafetyChecklist,
    TripSession, VehicleLocation, VehiclePosition, NotificationLog,
    IncidentReport, TransportAnnouncement, GeofenceEvent,
)

logger = logging.getLogger(__name__)


def get_school(request):
    """Return the tenant school for this user (None for Control Tower).

    An account attached to a school stays pinned to that school whatever its
    role; only accounts without a school read across tenants.
    """
    school = getattr(request.user, "school", None)
    if school is not None:
        return school
    return None


def _vehicle_in_scope(pk, school):
    """Fetch a vehicle, pinned to the school unless this is Control Tower."""
    qs = Vehicle.objects.filter(school=school) if school else Vehicle.objects.all()
    return qs.get(pk=pk)


def _driver_in_scope(pk, school):
    """Fetch a driver, pinned to the school unless this is Control Tower."""
    qs = Driver.objects.filter(school=school) if school else Driver.objects.all()
    return qs.get(pk=pk)


def active_driver_for(user):
    """The Driver record linked to this account (Driver Tracking Mode's
    identity — there is no separate driver login)."""
    if not getattr(user, "is_authenticated", False):
        return None
    return (
        Driver.objects.select_related(
            "school", "assigned_vehicle", "assigned_vehicle__assigned_route"
        )
        .filter(user=user, status="active")
        .first()
    )


def is_school_admin(user):
    return bool(getattr(user, "is_authenticated", False)) and (
        user.is_superuser or user.role in ("ceo", "super_admin", "admin")
    )


User = get_user_model()


def driver_login_options(school):
    """Accounts an admin may link to a Driver profile.

    Driver Tracking Mode is authenticated by ``Driver.user`` — without a
    linked login the driver page 403s and no GPS can ever be ingested, so
    the transport dashboard exposes this link. Only active accounts are
    offered, school-scoped when there is a school (school isolation). An
    account already linked to another driver is still listed so the edit
    form can show its current selection; ``_link_driver_user`` rejects a
    second link at save time. Student and parent portal accounts are never
    offered — they must not be able to report positions for a school bus.
    """
    qs = User.objects.filter(is_active=True).exclude(
        role__in=["student", "parent"]
    ).order_by("username")
    if school:
        return list(qs.filter(school=school))
    # No school context (CEO / super admin): keep the dropdown usable.
    return list(qs[:500])


def _link_driver_user(driver, request):
    """Apply the optional ``user`` field of a driver form to ``driver``.

    Invalid or foreign-school accounts are rejected with a message and the
    driver is simply left unlinked — never a silent cross-school link.
    """
    raw = str(request.POST.get("user") or "").strip()
    if not raw:
        driver.user = None
        driver.save(update_fields=["user"])
        return
    try:
        user = User.objects.get(pk=raw, is_active=True)
    except (User.DoesNotExist, ValueError):
        messages.error(request, "That login account does not exist.")
        return
    if getattr(user, "role", None) in ("student", "parent"):
        messages.error(
            request, "Student and parent accounts cannot be linked to a driver.",
        )
        return
    school = getattr(driver, "school", None)
    if school and getattr(user, "school_id", None) != school.id:
        messages.error(request, "That login account belongs to a different school.")
        return
    if Driver.objects.filter(user=user).exclude(pk=driver.pk).exists():
        messages.error(
            request,
            "That login account is already linked to another driver.",
        )
        return
    driver.user = user
    driver.save(update_fields=["user"])


# ─── DASHBOARD ───────────────────────────────────────────────────────────────

@require_perm("can_access_transport")
@login_required
@subscription_required
def dashboard(request):
    school = get_school(request)
    today = timezone.now().date()

    # Base querysets scoped to school
    if school:
        vehicles = Vehicle.objects.filter(school=school)
        drivers = Driver.objects.filter(school=school)
        routes = TransportRoute.objects.filter(school=school).prefetch_related("stops", "vehicles")
        assignments = StudentBusAssignment.objects.filter(school=school, is_active=True).select_related("student", "vehicle", "route", "stop")
        boarding_records = BoardingRecord.objects.filter(school=school).select_related("student", "vehicle")
        announcements = TransportAnnouncement.objects.filter(school=school, is_active=True)
        students = Student.objects.filter(school=school)
        academic_years = AcademicYear.objects.filter(school=school)
    else:
        # CEO / super_admin sees all
        vehicles = Vehicle.objects.all()
        drivers = Driver.objects.all()
        routes = TransportRoute.objects.all().prefetch_related("stops", "vehicles")
        assignments = StudentBusAssignment.objects.filter(is_active=True).select_related("student", "vehicle", "route", "stop")
        boarding_records = BoardingRecord.objects.all().select_related("student", "vehicle")
        announcements = TransportAnnouncement.objects.filter(is_active=True)
        students = Student.objects.all()
        academic_years = AcademicYear.objects.all()

    maintenance = MaintenanceRecord.objects.filter(vehicle__in=vehicles).order_by("-date")
    fuel_records = FuelRecord.objects.filter(vehicle__in=vehicles).order_by("-date")
    safety_checks = SafetyChecklist.objects.filter(vehicle__in=vehicles).order_by("-date")
    incidents = IncidentReport.objects.filter(vehicle__in=vehicles).order_by("-date")

    # --- KPIs ---
    total_vehicles = vehicles.count()
    active_vehicles = vehicles.filter(status="active").count()
    vehicles_in_maintenance = vehicles.filter(status="maintenance").count()
    total_drivers = drivers.count()
    active_drivers = drivers.filter(status="active").count()
    total_routes = routes.count()
    total_assigned_students = assignments.count()

    # Compliance alerts (expiring in ≤30 days or already expired)
    alert_threshold = today + timedelta(days=30)
    insurance_alerts = vehicles.filter(insurance_expiry__lte=alert_threshold)
    inspection_alerts = vehicles.filter(ntsa_inspection_expiry__lte=alert_threshold)
    license_alerts = drivers.filter(license_expiry__lte=alert_threshold)
    maintenance_due = maintenance.filter(next_due_date__lte=today, status__in=["scheduled", "overdue"])

    # Fuel stats
    fuel_total_cost = fuel_records.aggregate(t=Sum("total_cost"))["t"] or 0
    fuel_total_liters = fuel_records.aggregate(t=Sum("amount_liters"))["t"] or 0

    # Maintenance total cost
    maint_total_cost = maintenance.aggregate(t=Sum("cost"))["t"] or 0

    # Today's boarding
    today_boarding = boarding_records.filter(date=today)

    # Live locations
    locations = VehicleLocation.objects.filter(vehicle__in=vehicles, is_active=True)

    # Open incidents
    open_incidents = incidents.filter(status__in=["open", "investigating"]).count()

    # --- Live tracking operational summary (Part 9) ---
    vehicle_ids = list(vehicles.values_list("id", flat=True))
    loc_map = {l.vehicle_id: l for l in locations.select_related("vehicle")}
    trip_map = {
        t.vehicle_id: t
        for t in TripSession.objects.filter(
            vehicle_id__in=vehicle_ids, is_active=True
        ).select_related("route", "driver")
    }
    driver_map = {}
    for d in Driver.objects.filter(
        assigned_vehicle_id__in=vehicle_ids, status="active"
    ).order_by("name"):
        driver_map.setdefault(d.assigned_vehicle_id, d.name)

    gps_fresh_count = gps_stale_count = gps_offline_count = 0
    tracking_rows = []
    vehicle_list = list(vehicles.select_related("assigned_route"))
    for v in vehicle_list:
        loc = loc_map.get(v.id)
        status = tracking.freshness_status(loc.timestamp if loc else None)
        if status == "fresh":
            gps_fresh_count += 1
        elif status == "stale":
            gps_stale_count += 1
        else:
            gps_offline_count += 1
        trip = trip_map.get(v.id)
        route = (trip.route if trip and trip.route else v.assigned_route)
        stops = (
            tracking.stop_eta_list(
                v,
                lat=loc.latitude,
                lng=loc.longitude,
                speed_kmh=loc.speed_kmh,
                timestamp=loc.timestamp,
            )
            if loc and route
            else []
        )
        next_stop = stops[0] if stops else None
        tracking_rows.append({
            "vehicle": v,
            "driver_name": driver_map.get(v.id) or (trip.driver.name if trip and trip.driver else None),
            "route": route,
            "trip": trip,
            "status": status,
            "location": loc,
            "last_update": loc.timestamp if loc else None,
            "next_stop": next_stop,
            "eta_min": next_stop.get("eta_min") if next_stop else None,
        })

    vehicles_on_trip = len(trip_map)
    compliance_expiries = (
        insurance_alerts.count()
        + inspection_alerts.count()
        + license_alerts.count()
    )
    driver_profile = active_driver_for(request.user)

    context = {
        # Core data
        "vehicles": vehicle_list,
        "drivers": drivers.select_related("assigned_vehicle", "user"),
        # Login accounts an admin may link to a driver (Driver Tracking Mode)
        "driver_login_options": driver_login_options(school),
        "routes": routes,
        "assignments": assignments,
        "boarding_records": boarding_records[:50],
        "maintenance_records": maintenance[:50],
        "fuel_records": fuel_records[:50],
        "safety_checks": safety_checks[:30],
        "incidents": incidents[:30],
        "announcements": announcements,
        "locations": locations,
        # Intelligent tracking: recent geofence activity for the live feed table
        "geofence_events": (
            tracking.recent_geofence_events(school, limit=10) if school else []
        ),
        # Live map provider: Google Maps when a key is configured,
        # Leaflet + keyless OpenFreeMap otherwise (see dashboard template)
        "google_maps_api_key": os.environ.get("GOOGLE_MAPS_API_KEY", ""),
        # KPIs
        "total_vehicles": total_vehicles,
        "active_vehicles": active_vehicles,
        "vehicles_in_maintenance": vehicles_in_maintenance,
        "total_drivers": total_drivers,
        "active_drivers": active_drivers,
        "total_routes": total_routes,
        "total_assigned_students": total_assigned_students,
        "open_incidents": open_incidents,
        # Live tracking operational summary
        "vehicles_on_trip": vehicles_on_trip,
        "gps_fresh_count": gps_fresh_count,
        "gps_stale_count": gps_stale_count,
        "gps_offline_count": gps_offline_count,
        "compliance_expiries": compliance_expiries,
        "tracking_rows": tracking_rows,
        "fresh_seconds": tracking.freshness_thresholds()[0],
        "stale_seconds": tracking.freshness_thresholds()[1],
        "driver_profile": driver_profile,
        # Alerts
        "insurance_alerts": insurance_alerts,
        "inspection_alerts": inspection_alerts,
        "license_alerts": license_alerts,
        "maintenance_due": maintenance_due,
        # Financials
        "fuel_total_cost": fuel_total_cost,
        "fuel_total_liters": fuel_total_liters,
        "maint_total_cost": maint_total_cost,
        # For forms
        "today": today,
        "students": students,
        "academic_years": academic_years,
        "today_boarding": today_boarding,
    }
    return render(request, "transport/dashboard.html", context)


# ─── LIVE TRACKING DASHBOARD ──────────────────────────────────────────────────────────────

@require_perm("can_access_transport")
@login_required
@subscription_required
def tracking_dashboard(request):
    """Full-screen live tracking operations view (map + fleet panel).

    Deliberately thin: every live datum is polled client-side from
    ``api_tracking_feed`` (already school-scoped), so this page adds no
    queries of its own and never drifts out of sync with the tracking tab.
    Positions come from Driver Tracking Mode / GPS devices through the
    same ingest pipeline — no paid tracking API involved.
    """
    fresh, stale = tracking.freshness_thresholds()
    return render(request, "transport/tracking_dashboard.html", {
        "school": get_school(request),
        "fresh_seconds": fresh,
        "stale_seconds": stale,
    })


# ─── VEHICLE CRUD ─────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def vehicle_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        Vehicle.objects.create(
            school=school,
            registration_number=request.POST["registration_number"].strip().upper(),
            make=request.POST.get("make", "").strip(),
            model=request.POST.get("model", "").strip(),
            year=request.POST.get("year") or None,
            color=request.POST.get("color", "").strip(),
            capacity=int(request.POST.get("capacity", 30)),
            fuel_type=request.POST.get("fuel_type", "diesel"),
            odometer_km=Decimal(request.POST.get("odometer_km", "0") or "0"),
            status=request.POST.get("status", "active"),
            assigned_route=(
                TransportRoute.objects.filter(
                    pk=request.POST.get("assigned_route") or 0, school=school,
                ).first()
            ),
            insurance_expiry=request.POST.get("insurance_expiry") or None,
            inspection_date=request.POST.get("inspection_date") or None,
            ntsa_inspection_expiry=request.POST.get("ntsa_inspection_expiry") or None,
            notes=request.POST.get("notes", "").strip(),
            insurance_doc=request.FILES.get("insurance_doc"),
            inspection_doc=request.FILES.get("inspection_doc"),
        )
        messages.success(request, "Vehicle added successfully.")
    except Exception as e:
        messages.error(request, f"Error adding vehicle: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def vehicle_edit(request, pk):
    school = get_school(request)
    if school is None:
        return JsonResponse({"error": "Not allowed"}, status=403)
    vehicle = get_object_or_404(Vehicle, pk=pk, school=school)
    try:
        vehicle.registration_number = request.POST.get("registration_number", vehicle.registration_number).strip().upper()
        vehicle.make = request.POST.get("make", vehicle.make).strip()
        vehicle.model = request.POST.get("model", vehicle.model).strip()
        vehicle.year = request.POST.get("year") or vehicle.year
        vehicle.color = request.POST.get("color", vehicle.color).strip()
        vehicle.capacity = int(request.POST.get("capacity", vehicle.capacity))
        vehicle.fuel_type = request.POST.get("fuel_type", vehicle.fuel_type)
        vehicle.status = request.POST.get("status", vehicle.status)
        route_id = (request.POST.get("assigned_route") or "").strip()
        vehicle.assigned_route = (
            TransportRoute.objects.filter(pk=route_id, school=school).first()
            if route_id else None
        )
        vehicle.odometer_km = Decimal(request.POST.get("odometer_km", str(vehicle.odometer_km)) or "0")
        vehicle.insurance_expiry = request.POST.get("insurance_expiry") or vehicle.insurance_expiry
        vehicle.inspection_date = request.POST.get("inspection_date") or vehicle.inspection_date
        vehicle.ntsa_inspection_expiry = request.POST.get("ntsa_inspection_expiry") or vehicle.ntsa_inspection_expiry
        vehicle.notes = request.POST.get("notes", vehicle.notes).strip()
        if request.FILES.get("insurance_doc"):
            vehicle.insurance_doc = request.FILES["insurance_doc"]
        if request.FILES.get("inspection_doc"):
            vehicle.inspection_doc = request.FILES["inspection_doc"]
        vehicle.save()
        messages.success(request, f"Vehicle {vehicle.registration_number} updated.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def vehicle_delete(request, pk):
    school = get_school(request)
    if school is None:
        return JsonResponse({"error": "Not allowed"}, status=403)
    vehicle = get_object_or_404(Vehicle, pk=pk, school=school)
    reg = vehicle.registration_number
    vehicle.delete()
    messages.success(request, f"Vehicle {reg} deleted.")
    return redirect("module_transport:dashboard")


# ─── DRIVER CRUD ──────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def driver_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        assigned_vehicle_id = request.POST.get("assigned_vehicle") or None
        if assigned_vehicle_id and not Vehicle.objects.filter(
            pk=assigned_vehicle_id, school=school,
        ).exists():
            messages.error(request, "That vehicle belongs to a different school.")
            return redirect("module_transport:dashboard")
        driver = Driver.objects.create(
            school=school,
            name=request.POST["name"].strip(),
            license_number=request.POST["license_number"].strip(),
            license_expiry=request.POST["license_expiry"],
            contact=request.POST.get("contact", "").strip(),
            emergency_contact=request.POST.get("emergency_contact", "").strip(),
            assigned_vehicle_id=assigned_vehicle_id,
            status=request.POST.get("status", "active"),
            notes=request.POST.get("notes", "").strip(),
            photo=request.FILES.get("photo"),
            license_doc=request.FILES.get("license_doc"),
        )
        _link_driver_user(driver, request)
        messages.success(request, "Driver added successfully.")
    except Exception as e:
        messages.error(request, f"Error adding driver: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def driver_edit(request, pk):
    school = get_school(request)
    if school is None:
        return JsonResponse({"error": "Not allowed"}, status=403)
    driver = get_object_or_404(Driver, pk=pk, school=school)
    try:
        driver.name = request.POST.get("name", driver.name).strip()
        driver.license_number = request.POST.get("license_number", driver.license_number).strip()
        driver.license_expiry = request.POST.get("license_expiry") or driver.license_expiry
        driver.contact = request.POST.get("contact", driver.contact).strip()
        driver.emergency_contact = request.POST.get("emergency_contact", driver.emergency_contact).strip()
        assigned_vehicle_id = request.POST.get("assigned_vehicle") or None
        if assigned_vehicle_id and not Vehicle.objects.filter(
            pk=assigned_vehicle_id, school=school,
        ).exists():
            messages.error(request, "That vehicle belongs to a different school.")
            return redirect("module_transport:dashboard")
        driver.assigned_vehicle_id = assigned_vehicle_id
        driver.status = request.POST.get("status", driver.status)
        driver.notes = request.POST.get("notes", driver.notes).strip()
        if request.FILES.get("photo"):
            driver.photo = request.FILES["photo"]
        if request.FILES.get("license_doc"):
            driver.license_doc = request.FILES["license_doc"]
        driver.save()
        _link_driver_user(driver, request)
        messages.success(request, f"Driver {driver.name} updated.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def driver_delete(request, pk):
    school = get_school(request)
    if school is None:
        return JsonResponse({"error": "Not allowed"}, status=403)
    driver = get_object_or_404(Driver, pk=pk, school=school)
    name = driver.name
    driver.delete()
    messages.success(request, f"Driver {name} deleted.")
    return redirect("module_transport:dashboard")


# ─── ROUTE CRUD ───────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def route_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        TransportRoute.objects.create(
            school=school,
            route_name=request.POST["route_name"].strip(),
            start_location=request.POST.get("start_location", "").strip(),
            end_location=request.POST.get("end_location", "").strip(),
            distance_km=request.POST.get("distance_km") or None,
            estimated_time_minutes=request.POST.get("estimated_time_minutes") or None,
            notes=request.POST.get("notes", "").strip(),
        )
        messages.success(request, "Route added.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def route_edit(request, pk):
    school = get_school(request)
    route = get_object_or_404(TransportRoute, pk=pk, school=school) if school else get_object_or_404(TransportRoute, pk=pk)
    try:
        route.route_name = request.POST.get("route_name", route.route_name).strip()
        route.start_location = request.POST.get("start_location", route.start_location).strip()
        route.end_location = request.POST.get("end_location", route.end_location).strip()
        route.distance_km = request.POST.get("distance_km") or route.distance_km
        route.estimated_time_minutes = request.POST.get("estimated_time_minutes") or route.estimated_time_minutes
        route.notes = request.POST.get("notes", route.notes).strip()
        route.is_active = request.POST.get("is_active") == "on"
        # Assign vehicle
        vehicle_id = request.POST.get("vehicle_id") or None
        if vehicle_id:
            try:
                v = Vehicle.objects.get(pk=vehicle_id, school=school)
                v.assigned_route = route
                v.save(update_fields=["assigned_route"])
            except Vehicle.DoesNotExist:
                pass
        route.save()
        messages.success(request, f"Route '{route.route_name}' updated.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def route_delete(request, pk):
    school = get_school(request)
    route = get_object_or_404(TransportRoute, pk=pk, school=school) if school else get_object_or_404(TransportRoute, pk=pk)
    name = route.route_name
    route.delete()
    messages.success(request, f"Route '{name}' deleted.")
    return redirect("module_transport:dashboard")


# ─── STOP CRUD ────────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def stop_add(request, route_pk):
    school = get_school(request)
    route = get_object_or_404(TransportRoute, pk=route_pk, school=school) if school else get_object_or_404(TransportRoute, pk=route_pk)
    try:
        RouteStop.objects.create(
            route=route,
            stop_name=request.POST["stop_name"].strip(),
            stop_order=int(request.POST.get("stop_order", 1)),
            latitude=request.POST.get("latitude") or None,
            longitude=request.POST.get("longitude") or None,
            morning_pickup=request.POST.get("morning_pickup") or None,
            evening_dropoff=request.POST.get("evening_dropoff") or None,
        )
        messages.success(request, "Stop added.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def stop_delete(request, pk):
    school = get_school(request)
    stop = (
        get_object_or_404(RouteStop, pk=pk, route__school=school)
        if school else get_object_or_404(RouteStop, pk=pk)
    )
    stop.delete()
    messages.success(request, "Stop removed.")
    return redirect("module_transport:dashboard")


# ─── STUDENT ASSIGNMENT ───────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def assignment_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        student_id = request.POST["student_id"]
        vehicle_id = request.POST["vehicle_id"]
        route_id = request.POST.get("route_id") or None
        stop_id = request.POST.get("stop_id") or None
        academic_year_id = request.POST.get("academic_year_id") or None

        # Every linked record must belong to the acting school.
        student = Student.objects.filter(pk=student_id, school=school).first()
        vehicle = Vehicle.objects.filter(pk=vehicle_id, school=school).first()
        route = (
            TransportRoute.objects.filter(pk=route_id, school=school).first()
            if route_id else None
        )
        stop = (
            RouteStop.objects.filter(pk=stop_id, route__school=school).first()
            if stop_id else None
        )
        academic_year = (
            AcademicYear.objects.filter(pk=academic_year_id, school=school).first()
            if academic_year_id else None
        )
        if not student or not vehicle:
            messages.error(request, "Student or vehicle not found in this school.")
            return redirect("module_transport:dashboard")
        if route_id and not route:
            messages.error(request, "That route belongs to a different school.")
            return redirect("module_transport:dashboard")
        if stop_id and not stop:
            messages.error(request, "That stop belongs to a different school.")
            return redirect("module_transport:dashboard")
        if academic_year_id and not academic_year:
            messages.error(request, "That academic year belongs to a different school.")
            return redirect("module_transport:dashboard")

        # Deactivate any existing active assignment for same student + year
        StudentBusAssignment.objects.filter(
            school=school, student=student,
            academic_year=academic_year, is_active=True,
        ).update(is_active=False)

        assignment = StudentBusAssignment.objects.create(
            school=school,
            student=student,
            vehicle=vehicle,
            route=route,
            stop=stop,
            academic_year=academic_year,
            seat_number=request.POST.get("seat_number", "").strip(),
            is_active=True,
        )
        # Generate QR code
        _generate_qr(assignment)
        messages.success(request, "Student assigned to bus.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


def _generate_qr(assignment):
    """Generate QR code image for a student bus assignment."""
    try:
        data = f"TRANSPORT|{assignment.id}|{assignment.student.id}|{assignment.vehicle.registration_number}"
        qr = qrcode.QRCode(version=1, box_size=8, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        filename = f"qr_assign_{assignment.id}.png"
        assignment.qr_code.save(filename, ContentFile(buf.getvalue()), save=True)
    except Exception:
        pass  # QR generation is non-critical


@login_required
@subscription_required
@require_POST
def assignment_delete(request, pk):
    school = get_school(request)
    assignment = (
        get_object_or_404(StudentBusAssignment, pk=pk, school=school)
        if school else get_object_or_404(StudentBusAssignment, pk=pk)
    )
    assignment.is_active = False
    assignment.save(update_fields=["is_active"])
    messages.success(request, "Student unassigned from bus.")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
def assignment_qr(request, pk):
    school = get_school(request)
    assignment = (
        get_object_or_404(StudentBusAssignment, pk=pk, school=school)
        if school else get_object_or_404(StudentBusAssignment, pk=pk)
    )
    def _qr_bytes():
        try:
            return assignment.qr_code.read() if assignment.qr_code else None
        except (FileNotFoundError, OSError, ValueError):
            return None

    data = _qr_bytes()
    if data is None:
        # The field can point at a file that was never written (or was
        # removed from the media volume); rebuild it before serving.
        _generate_qr(assignment)
        assignment.refresh_from_db()
        data = _qr_bytes()
    if data:
        response = HttpResponse(data, content_type="image/png")
        response["Content-Disposition"] = f'attachment; filename="qr_{assignment.student.id}.png"'
        return response
    messages.error(request, "QR code not available.")
    return redirect("module_transport:dashboard")


# ─── BOARDING RECORDS ─────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def boarding_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        record_date = request.POST.get("date") or timezone.now().date()
        student = Student.objects.filter(
            pk=request.POST["student_id"], school=school,
        ).first()
        vehicle = Vehicle.objects.filter(
            pk=request.POST["vehicle_id"], school=school,
        ).first()
        if not student or not vehicle:
            messages.error(request, "Student or vehicle not found in this school.")
            return redirect("module_transport:dashboard")
        obj, _ = BoardingRecord.objects.get_or_create(
            school=school,
            student=student,
            vehicle=vehicle,
            date=record_date,
        )
        obj.morning_boarded = request.POST.get("morning_boarded") == "on"
        obj.morning_alighted = request.POST.get("morning_alighted") == "on"
        obj.evening_boarded = request.POST.get("evening_boarded") == "on"
        obj.evening_alighted = request.POST.get("evening_alighted") == "on"
        obj.notes = request.POST.get("notes", "").strip()
        obj.recorded_by = request.user
        obj.save()
        messages.success(request, "Boarding record saved.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


# ─── MAINTENANCE ──────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def maintenance_add(request):
    school = get_school(request)
    try:
        vehicle = _vehicle_in_scope(request.POST["vehicle_id"], school)
        MaintenanceRecord.objects.create(
            vehicle=vehicle,
            maintenance_type=request.POST["maintenance_type"],
            date=request.POST["date"],
            cost=Decimal(request.POST.get("cost", "0") or "0"),
            provider=request.POST.get("provider", "").strip(),
            description=request.POST.get("description", "").strip(),
            odometer_at_service=request.POST.get("odometer_at_service") or None,
            next_due_date=request.POST.get("next_due_date") or None,
            next_due_km=request.POST.get("next_due_km") or None,
            status=request.POST.get("status", "scheduled"),
            created_by=request.user,
        )
        messages.success(request, "Maintenance record added.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def maintenance_complete(request, pk):
    school = get_school(request)
    record = (
        get_object_or_404(MaintenanceRecord, pk=pk, vehicle__school=school)
        if school else get_object_or_404(MaintenanceRecord, pk=pk)
    )
    record.status = "completed"
    record.save(update_fields=["status"])
    messages.success(request, "Maintenance marked as completed.")
    return redirect("module_transport:dashboard")


# ─── FUEL ─────────────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def fuel_add(request):
    school = get_school(request)
    try:
        vehicle = _vehicle_in_scope(request.POST["vehicle_id"], school)
        driver_id = request.POST.get("driver_id") or None
        driver = _driver_in_scope(driver_id, school) if driver_id else None
        amount = Decimal(request.POST.get("amount_liters", "0") or "0")
        cost_per = Decimal(request.POST.get("cost_per_liter", "0") or "0")
        total = Decimal(request.POST.get("total_cost", "0") or str(amount * cost_per))
        FuelRecord.objects.create(
            vehicle=vehicle,
            driver=driver,
            date=request.POST.get("date") or timezone.now().date(),
            amount_liters=amount,
            cost_per_liter=cost_per,
            total_cost=total,
            odometer_reading=Decimal(request.POST.get("odometer_reading", "0") or "0"),
            supplier=request.POST.get("supplier", "").strip(),
            notes=request.POST.get("notes", "").strip(),
        )
        # Update vehicle odometer
        odo = request.POST.get("odometer_reading")
        if odo:
            try:
                new_odo = Decimal(odo)
                if new_odo > vehicle.odometer_km:
                    vehicle.odometer_km = new_odo
                    vehicle.save(update_fields=["odometer_km"])
            except Exception:
                pass
        messages.success(request, "Fuel record added.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


# ─── SAFETY CHECKLIST ─────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def safety_add(request):
    school = get_school(request)
    try:
        vehicle = _vehicle_in_scope(request.POST["vehicle_id"], school)
        driver_id = request.POST.get("driver_id") or None
        driver = _driver_in_scope(driver_id, school) if driver_id else None
        SafetyChecklist.objects.create(
            vehicle=vehicle,
            driver=driver,
            date=request.POST.get("date") or timezone.now().date(),
            tires_ok=request.POST.get("tires_ok") == "on",
            brakes_ok=request.POST.get("brakes_ok") == "on",
            lights_ok=request.POST.get("lights_ok") == "on",
            horn_ok=request.POST.get("horn_ok") == "on",
            mirrors_ok=request.POST.get("mirrors_ok") == "on",
            fuel_level_ok=request.POST.get("fuel_level_ok") == "on",
            fire_extinguisher_ok=request.POST.get("fire_extinguisher_ok") == "on",
            first_aid_ok=request.POST.get("first_aid_ok") == "on",
            notes=request.POST.get("notes", "").strip(),
            checked_by=request.user,
        )
        messages.success(request, "Safety checklist saved.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    # Optional same-page return (Driver Tracking Mode posts ``next``).
    # Only local paths are honoured so this cannot redirect off-site.
    next_url = request.POST.get("next", "")
    if next_url.startswith("/") and not next_url.startswith("//"):
        return redirect(next_url)
    return redirect("module_transport:dashboard")


# ─── INCIDENT REPORT ──────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def incident_add(request):
    school = get_school(request)
    try:
        vehicle = _vehicle_in_scope(request.POST["vehicle_id"], school)
        driver_id = request.POST.get("driver_id") or None
        driver = _driver_in_scope(driver_id, school) if driver_id else None
        IncidentReport.objects.create(
            vehicle=vehicle,
            driver=driver,
            date=request.POST.get("date") or timezone.now().date(),
            incident_type=request.POST["incident_type"],
            location=request.POST.get("location", "").strip(),
            description=request.POST["description"].strip(),
            actions_taken=request.POST.get("actions_taken", "").strip(),
            injuries_reported=request.POST.get("injuries_reported") == "on",
            photo=request.FILES.get("photo"),
            status="open",
            reported_by=request.user,
        )
        messages.success(request, "Incident report submitted.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
@require_POST
def incident_resolve(request, pk):
    school = get_school(request)
    incident = (
        get_object_or_404(IncidentReport, pk=pk, vehicle__school=school)
        if school else get_object_or_404(IncidentReport, pk=pk)
    )
    incident.status = "resolved"
    incident.actions_taken = request.POST.get("actions_taken", incident.actions_taken).strip()
    incident.save(update_fields=["status", "actions_taken"])
    messages.success(request, "Incident marked as resolved.")
    return redirect("module_transport:dashboard")


# ─── ANNOUNCEMENTS ────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def announcement_add(request):
    school = get_school(request)
    if not school:
        messages.error(request, "School context required.")
        return redirect("module_transport:dashboard")
    try:
        TransportAnnouncement.objects.create(
            school=school,
            title=request.POST["title"].strip(),
            message=request.POST["message"].strip(),
            created_by=request.user,
        )
        messages.success(request, "Announcement posted.")
    except Exception as e:
        messages.error(request, f"Error: {e}")
    return redirect("module_transport:dashboard")


# ─── DRIVER TRACKING MODE ─────────────────────────────────────────────────────
#
# Mobile-first page driven by the driver's own Android phone GPS
# (navigator.geolocation.watchPosition). No paid tracking API, no second
# GPS history model — pings go through the same tracking engine as device
# trackers, but on a session-authenticated, CSRF-protected endpoint that is
# locked to the driver's own assigned vehicle.

#: Sliding window rate limit for browser pings (per vehicle).
DRIVER_PING_WINDOW_S = 60
DRIVER_PING_MAX = 24
#: Two identical pings within this many seconds are treated as a duplicate.
DRIVER_PING_DEDUPE_S = 8
_driver_ping_hits = {}   # vehicle_id -> [monotonic seconds]


def _driver_ping_allowed(vehicle_id):
    """Simple in-process sliding-window limiter (no new dependency)."""
    now = time.monotonic()
    hits = _driver_ping_hits.setdefault(vehicle_id, [])
    hits[:] = [t for t in hits if now - t < DRIVER_PING_WINDOW_S]
    if len(hits) >= DRIVER_PING_MAX:
        return False
    hits.append(now)
    if len(_driver_ping_hits) > 500:
        for key in [k for k, v in _driver_ping_hits.items() if not v]:
            _driver_ping_hits.pop(key, None)
    return True


def _validate_gps_payload(data, check_time=True):
    """Validate a browser ping. Returns (payload, error).

    payload = {"lat", "lng", "speed", "heading", "client_time"} where
    speed/heading/client_time stay None when the device did not report them
    (a missing value is never treated as a confirmed zero).
    """
    lat = data.get("latitude", data.get("lat"))
    lng = data.get("longitude", data.get("lng"))
    if lat is None or lng is None:
        return None, "latitude/longitude required"
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None, "coordinates must be numbers"
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None, "coordinates must be finite numbers"
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lng <= 180.0):
        return None, "coordinates out of range"
    if lat == 0.0 and lng == 0.0:
        return None, "implausible coordinates (0,0)"

    speed = data.get("speed_kmh", data.get("speed"))
    if speed in (None, ""):
        speed = None
    else:
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            return None, "speed must be a number"
        if not math.isfinite(speed) or not (0.0 <= speed <= 400.0):
            return None, "speed out of range"

    heading = data.get("heading")
    if heading in (None, ""):
        heading = None
    else:
        try:
            heading = float(heading)
        except (TypeError, ValueError):
            return None, "heading must be a number"
        if not math.isfinite(heading) or not (0.0 <= heading <= 360.0):
            return None, "heading out of range"

    client_time = data.get("timestamp")
    if client_time in (None, "") or not check_time:
        # Device trackers supply their own (often stale) clocks and the
        # server has never stored them — only browser pings are checked.
        client_time = None
    else:
        parsed = parse_datetime(str(client_time))
        if parsed is None:
            return None, "invalid timestamp"
        if timezone.is_naive(parsed):
            parsed = parsed.replace(tzinfo=dt_timezone.utc)
        now = timezone.now()
        if parsed > now + timedelta(minutes=5):
            return None, "timestamp is in the future"
        if parsed < now - timedelta(hours=24):
            return None, "timestamp is too old"
        client_time = parsed

    return {"lat": lat, "lng": lng, "speed": speed,
            "heading": heading, "client_time": client_time}, None


def _duplicate_ping(vehicle, lat, lng):
    """True when this exact position was already accepted moments ago —
    keeps history rows and geofence work from piling up."""
    last = (
        VehiclePosition.objects.filter(vehicle=vehicle)
        .order_by("-timestamp")
        .first()
    )
    if not last:
        return False
    if abs(float(last.latitude) - lat) > 1e-6 or abs(float(last.longitude) - lng) > 1e-6:
        return False
    age = tracking.age_seconds(last.timestamp) or 0
    return age <= DRIVER_PING_DEDUPE_S


def _vehicle_control_error(user, vehicle):
    """None when this user may start/end trips for the vehicle.

    School admins keep their existing school-scoped access; teachers/staff
    keep it when the school granted can_access_transport; a driver may only
    ever touch the vehicle assigned to them.
    """
    if not getattr(user, "is_authenticated", False):
        return "Login required"
    if is_school_admin(user):
        if user.role in ("ceo", "super_admin") or user.is_superuser:
            return None
        school = getattr(user, "school", None)
        if school and vehicle.school_id == school.id:
            return None
        return "Not your vehicle"
    driver = active_driver_for(user)
    if driver:
        if driver.assigned_vehicle_id == vehicle.id and vehicle.school_id == driver.school_id:
            return None
        return "Not your vehicle"
    if has_perm_flag(user, "can_access_transport"):
        school = getattr(user, "school", None)
        if school and vehicle.school_id == school.id:
            return None
    return "Not authorized to control trips for this vehicle"


# ─── APPROXIMATE / SCHEDULE TRACKING ───────────────────────────────────────────

@login_required
def approximate_tracking(request):
    """Read-only schedule tracker for schools without vehicle GPS.

    The same page serves school staff, teachers, parents and students: the
    queryset is narrowed to the routes a parent/student is actually assigned
    to, while staff see the school's routes. Arrival times and the map marker
    come from ``RouteStop`` times and route distance when no tracker exists.
    """
    rows = _approximate_rows(request.user)
    return render(request, "transport/approximate_tracking.html", {
        "rows": rows,
        "map_payload": json.dumps(_approximate_payload(rows)),
        "fresh_seconds": tracking.freshness_thresholds()[0],
        "stale_seconds": tracking.freshness_thresholds()[1],
    })


@login_required
def api_approximate_tracking(request):
    """JSON feed for the schedule tracker (same role scoping as the page)."""
    rows = _approximate_rows(request.user)
    return JsonResponse({
        "routes": _approximate_payload(rows),
        "server_time": timezone.now().strftime("%H:%M:%S"),
    })


def _approximate_rows(user):
    """Resolve the routes visible to this account, with schedule snapshots."""
    role = (getattr(user, "role", "") or "").lower()
    assignments = []
    school = getattr(user, "school", None)

    if role == "parent":
        child_ids = [c.id for c in _parent_children(user)]
        assignments = list(
            StudentBusAssignment.objects.filter(
                student_id__in=child_ids, is_active=True,
            ).select_related(
                "student", "vehicle", "route", "route__school", "stop",
            ).order_by("route__route_name", "student__name")
        )
        school = next((a.route.school for a in assignments if a.route_id), school)
    elif role == "student":
        student = getattr(user, "student_profile", None)
        if student is not None:
            assignments = list(
                StudentBusAssignment.objects.filter(
                    student=student, is_active=True,
                ).select_related(
                    "student", "vehicle", "route", "route__school", "stop",
                )
            )
            school = student.school

    if role in ("parent", "student"):
        route_map = {}
        for assignment in assignments:
            route = assignment.route or (
                assignment.vehicle.assigned_route if assignment.vehicle else None
            )
            if route is not None:
                route_map.setdefault(route.id, (route, assignment))
    else:
        if school is None:
            return []
        routes = (
            TransportRoute.objects.filter(school=school, is_active=True)
            .prefetch_related("stops", "vehicles")
            .select_related("school")
            .order_by("route_name")
        )
        route_map = {route.id: (route, None) for route in routes}

    if not route_map:
        return []

    vehicles = []
    routes = []
    for route, assignment in route_map.values():
        vehicle = assignment.vehicle if assignment else None
        if vehicle is None:
            vehicle = next(iter(route.vehicles.all()), None)
        if vehicle is not None:
            vehicles.append(vehicle)
        routes.append((route, assignment, vehicle))

    vehicle_ids = [vehicle.id for vehicle in vehicles]
    location_map = {
        loc.vehicle_id: loc
        for loc in VehicleLocation.objects.filter(
            vehicle_id__in=vehicle_ids, is_active=True,
        )
    }
    driver_map = {}
    for driver in Driver.objects.filter(
        assigned_vehicle_id__in=vehicle_ids, status="active",
    ).order_by("name"):
        driver_map.setdefault(driver.assigned_vehicle_id, driver.name)

    rows = []
    for route, assignment, vehicle in routes:
        location = location_map.get(vehicle.id) if vehicle else None
        snapshot = tracking.approximate_route_snapshot(
            route, vehicle=vehicle, location=location,
        )
        snapshot["driver_name"] = driver_map.get(vehicle.id) if vehicle else None
        rows.append({
            "route": route,
            "vehicle": vehicle,
            "assignment": assignment,
            "student": assignment.student if assignment else None,
            "stop": assignment.stop if assignment else None,
            "snapshot": snapshot,
        })
    return rows


def _approximate_payload(rows):
    """JSON-safe route/stops/marker payload shared by the page and API."""
    payload = []
    for row in rows:
        route = row["route"]
        vehicle = row["vehicle"]
        snapshot = row["snapshot"]
        student = row["student"]
        stop = row["stop"]
        payload.append({
            "id": route.id,
            "name": route.route_name,
            "start": route.start_location,
            "end": route.end_location,
            "vehicle": (
                {"id": vehicle.id, "reg": vehicle.registration_number}
                if vehicle else None
            ),
            "driver": snapshot.get("driver_name"),
            "student": student.name if student else None,
            "assigned_stop": stop.stop_name if stop else None,
            "state": snapshot["state"],
            "status_label": snapshot["status_label"],
            "approximate": snapshot["approximate"],
            "trip_type": snapshot["trip_type"],
            "eta_min": snapshot.get("eta_min"),
            "eta_time": snapshot.get("eta_time"),
            "next_stop": snapshot.get("next_stop"),
            "distance_remaining_km": snapshot.get("distance_remaining_km"),
            "speed_kmh": snapshot.get("speed_kmh"),
            "progress_pct": snapshot.get("progress_pct"),
            "marker": (
                {"lat": snapshot["marker"][0], "lng": snapshot["marker"][1]}
                if snapshot.get("marker") else None
            ),
            "stops": snapshot.get("stops", []),
        })
    return payload


@login_required
@subscription_required
def driver_tracking(request):
    """Driver Tracking Mode — the mobile page a driver opens on their phone."""
    driver = active_driver_for(request.user)
    vehicle = driver.assigned_vehicle if driver else None
    route = vehicle.assigned_route if vehicle else None
    trip = (
        TripSession.objects.filter(vehicle=vehicle, is_active=True)
        .select_related("route", "driver")
        .first()
        if vehicle
        else None
    )
    location = VehicleLocation.objects.filter(vehicle=vehicle).first() if vehicle else None
    checklist = (
        SafetyChecklist.objects.filter(
            vehicle=vehicle, date=timezone.now().date()
        )
        .order_by("-created_at")
        .first()
        if vehicle
        else None
    )
    fresh, stale = tracking.freshness_thresholds()
    context = {
        "driver": driver,
        "vehicle": vehicle,
        "route": route,
        "trip": trip,
        "location": location,
        "checklist": checklist,
        "gps_status": tracking.freshness_status(location.timestamp if location else None),
        "fresh_seconds": fresh,
        "stale_seconds": stale,
        "stops": (
            tracking.stop_eta_list(vehicle)
            if vehicle and location and route
            else []
        ),
        "access_denied": driver is None,
    }
    # 403 for accounts with no active Driver record (no admin bypass: this
    # page reports real positions, so it stays limited to assigned drivers.
    return render(request, "transport/driver_tracking.html", context,
                  status=403 if driver is None else 200)


@login_required
@subscription_required
@require_POST
def api_driver_location(request):
    """Session-authenticated GPS ingest for Driver Tracking Mode.

    Deliberately NOT csrf_exempt (browser requests carry the Django CSRF
    token) and deliberately not usable for arbitrary vehicles: the vehicle
    is taken from the driver's own assignment, never from the payload.
    Device trackers keep using /api/location/update/ untouched.
    """
    driver = active_driver_for(request.user)
    if driver is None:
        logger.warning(
            "driver ping rejected: user=%s is not an authorized driver",
            request.user.pk,
        )
        return JsonResponse({"error": "Not an authorized driver"}, status=403)

    vehicle = driver.assigned_vehicle
    if vehicle is None:
        return JsonResponse({"error": "No vehicle is assigned to you"}, status=400)
    if vehicle.school_id != driver.school_id:
        logger.warning(
            "driver ping rejected: driver=%s vehicle=%s school mismatch",
            driver.pk, vehicle.pk,
        )
        return JsonResponse({"error": "Vehicle does not belong to your school"}, status=403)

    try:
        data = json.loads(request.body or b"{}")
    except (ValueError, TypeError):
        return JsonResponse({"error": "Invalid JSON body"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "JSON object expected"}, status=400)

    supplied = data.get("vehicle_id")
    if supplied not in (None, "", vehicle.id):
        logger.warning(
            "driver ping rejected: driver=%s tried to report for vehicle=%s "
            "(assigned=%s)", driver.pk, supplied, vehicle.pk,
        )
        return JsonResponse(
            {"error": "You may only report locations for your assigned vehicle"},
            status=403,
        )

    payload, error = _validate_gps_payload(data)
    if error:
        logger.warning("driver ping rejected: driver=%s — %s", driver.pk, error)
        return JsonResponse({"error": error}, status=400)

    trip = (
        TripSession.objects.filter(vehicle=vehicle, is_active=True)
        .select_related("route")
        .first()
    )
    if trip is None:
        return JsonResponse(
            {"error": "no_active_trip", "detail": "Start your trip before tracking."},
            status=409,
        )

    if not _driver_ping_allowed(vehicle.id):
        logger.warning("driver ping rate-limited: vehicle=%s", vehicle.pk)
        return JsonResponse({"error": "Too many updates — slow down."}, status=429)

    if _duplicate_ping(vehicle, payload["lat"], payload["lng"]):
        return JsonResponse({
            "ok": True,
            "duplicate": True,
            "vehicle_id": vehicle.id,
            "trip_id": trip.id,
            "server_time": timezone.now().isoformat(),
        })

    result = tracking.process_location(
        vehicle,
        lat=payload["lat"],
        lng=payload["lng"],
        speed_kmh=payload["speed"],
        heading=payload["heading"],
    )
    return JsonResponse({
        "ok": True,
        "duplicate": False,
        "vehicle_id": vehicle.id,
        "trip_id": result["trip"].id if result["trip"] else trip.id,
        "trip_type": (result["trip"] or trip).trip_type,
        "server_time": timezone.now().isoformat(),
        "geofence_events": [
            {"stop": e.route_stop.stop_name, "type": e.event_type}
            for e in result["events"]
        ],
    })


# ─── GPS / LIVE TRACKING API ──────────────────────────────────────────────────

_GPS_TOKEN_WARNED = False


def _gps_token_ok(request):
    """Shared-secret gate for device pings (no session, no CSRF).

    Devices send the token as an ``X-Device-Token`` header or a ``token``
    field in the JSON body. Enforcement only activates once GPS_DEVICE_TOKEN
    is configured — until then the endpoint keeps its legacy open behaviour
    (warning logged once) so already-deployed trackers do not break.
    """
    expected = str(getattr(settings, "GPS_DEVICE_TOKEN", "") or "")
    if not expected:
        global _GPS_TOKEN_WARNED
        if not _GPS_TOKEN_WARNED:
            _GPS_TOKEN_WARNED = True
            logging.getLogger(__name__).warning(
                "GPS_DEVICE_TOKEN is not set — the GPS ingest endpoint "
                "accepts unauthenticated pings. Set GPS_DEVICE_TOKEN to "
                "require the X-Device-Token header.")
        return True
    given = request.META.get("HTTP_X_DEVICE_TOKEN", "")
    if not given:
        try:
            given = str(
                (json.loads(request.body or b"{}") or {}).get("token") or "")
        except (ValueError, TypeError):
            given = ""
    return hmac.compare_digest(given, expected)


@csrf_exempt
def api_update_location(request):
    """
    POST endpoint for GPS devices / driver PWA to update vehicle location.

    Accepts both the original compact payload and the spec payload:
      {"vehicle_id": 1, "lat": -1.286389, "lng": 36.817223,
       "speed": 45.5, "heading": 270.0}
      {"vehicle_id": 1, "latitude": -1.2921, "longitude": 36.8219,
       "speed_kmh": 45.2, "heading": 180.5,
       "timestamp": "2026-09-20T10:00:00Z"}

    Every ping appends to VehiclePosition, refreshes the upserted
    VehicleLocation, keeps/starts the active TripSession, and runs the
    geofence engine (which may queue parent SMS alerts).
    """
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)
    if not _gps_token_ok(request):
        return JsonResponse({"error": "invalid device token"}, status=403)
    try:
        data = json.loads(request.body)
        vehicle = Vehicle.objects.select_related("assigned_route").get(
            pk=data["vehicle_id"]
        )
        lat = data.get("latitude", data.get("lat"))
        lng = data.get("longitude", data.get("lng"))
        if lat is None or lng is None:
            return JsonResponse({"error": "latitude/longitude required"}, status=400)
        payload, error = _validate_gps_payload(data, check_time=False)
        if error:
            logger.warning(
                "gps ping rejected: vehicle=%s — %s", data.get("vehicle_id"), error
            )
            return JsonResponse({"error": error}, status=400)

        result = tracking.process_location(
            vehicle,
            lat=payload["lat"],
            lng=payload["lng"],
            speed_kmh=payload["speed"],
            heading=payload["heading"],
        )
        return JsonResponse({
            "ok": True,
            "vehicle_id": vehicle.id,
            "trip_id": result["trip"].id if result["trip"] else None,
            "trip_type": result["trip"].trip_type if result["trip"] else None,
            "geofence_events": [
                {"stop": e.route_stop.stop_name, "type": e.event_type}
                for e in result["events"]
            ],
        })
    except Vehicle.DoesNotExist:
        return JsonResponse({"error": "Unknown vehicle_id"}, status=404)
    except (KeyError, ValueError, json.JSONDecodeError) as e:
        return JsonResponse({"error": str(e)}, status=400)


@login_required
def api_vehicle_locations(request):
    """Return JSON of all active vehicle locations for the live map."""
    school = get_school(request)
    if school:
        locations = VehicleLocation.objects.filter(
            vehicle__school=school, is_active=True
        ).select_related("vehicle")
    else:
        locations = VehicleLocation.objects.filter(is_active=True).select_related("vehicle")

    data = []
    for loc in locations:
        data.append({
            "id": loc.vehicle.id,
            "reg": loc.vehicle.registration_number,
            "make": loc.vehicle.make,
            "model": loc.vehicle.model,
            "status": loc.vehicle.status,
            "lat": float(loc.latitude),
            "lng": float(loc.longitude),
            "speed": float(loc.speed_kmh),
            "heading": float(loc.heading),
            "timestamp": loc.timestamp.strftime("%H:%M:%S"),
        })
    return JsonResponse({"vehicles": data})


def _parent_vehicle_scope(user):
    """Vehicle ids a parent account may see: strictly the vehicles their
    own linked children are assigned to. Empty set when nothing links."""
    from results.portal import parent_children

    children = parent_children(user)
    if not children:
        return set()
    return set(
        StudentBusAssignment.objects.filter(
            student_id__in=[c.id for c in children],
            is_active=True,
            vehicle__isnull=False,
        ).values_list("vehicle_id", flat=True)
    )


@login_required
def api_tracking_feed(request):
    """Everything the intelligent live map needs in one poll: the fleet
    (position, GPS freshness, driver, trip, route, next stop + ETA), route
    polylines, stop geofences and recent geofence activity.

    Vehicles are never dropped for having no position — they report
    gps_status=\"no_signal\" so the dashboard can say \"not reporting\"
    instead of silently hiding them. Parents only ever receive the
    vehicles assigned to their own children.
    """
    school = get_school(request)
    vehicles_qs = Vehicle.objects.all() if not school else Vehicle.objects.filter(school=school)

    if getattr(request.user, "role", None) == "parent":
        vehicles_qs = vehicles_qs.filter(id__in=_parent_vehicle_scope(request.user))

    vehicle_list = list(
        vehicles_qs.select_related("assigned_route").order_by("registration_number")
    )
    vehicle_ids = [v.id for v in vehicle_list]

    # Batched lookups — one query each instead of per-vehicle (no N+1).
    loc_map = {
        l.vehicle_id: l
        for l in VehicleLocation.objects.filter(
            vehicle_id__in=vehicle_ids, is_active=True
        )
    }
    trip_map = {
        t.vehicle_id: t
        for t in TripSession.objects.filter(
            vehicle_id__in=vehicle_ids, is_active=True
        ).select_related("route", "driver")
    }
    driver_map = {}
    for d in Driver.objects.filter(
        assigned_vehicle_id__in=vehicle_ids, status="active"
    ).order_by("name"):
        driver_map.setdefault(d.assigned_vehicle_id, d.name)

    fresh_s, stale_s = tracking.freshness_thresholds()
    vehicles, route_ids = [], set()
    for v in vehicle_list:
        loc = loc_map.get(v.id)
        trip = trip_map.get(v.id)
        route = trip.route if trip and trip.route else v.assigned_route
        if route:
            route_ids.add(route.id)
        status = tracking.freshness_status(loc.timestamp if loc else None)
        stops = (
            tracking.stop_eta_list(
                v,
                lat=loc.latitude,
                lng=loc.longitude,
                speed_kmh=loc.speed_kmh,
                timestamp=loc.timestamp,
            )
            if loc and route
            else []
        )
        next_stop = stops[0] if stops else None
        vehicles.append({
            "id": v.id,
            "reg": v.registration_number,
            "make": v.make,
            "model": v.model,
            "status": v.status,
            "has_location": loc is not None,
            "lat": float(loc.latitude) if loc else None,
            "lng": float(loc.longitude) if loc else None,
            "speed": float(loc.speed_kmh) if loc else None,
            "heading": float(loc.heading) if loc else None,
            "timestamp": loc.timestamp.strftime("%H:%M:%S") if loc else None,
            "age_seconds": (
                int(tracking.age_seconds(loc.timestamp) or 0) if loc else None
            ),
            "gps_status": status,
            "driver": driver_map.get(v.id)
            or (trip.driver.name if trip and trip.driver else None),
            "next_stop": next_stop["stop_name"] if next_stop else None,
            "eta_min": next_stop["eta_min"] if next_stop else None,
            "trip": (
                {
                    "id": trip.id,
                    "type": trip.trip_type,
                    "started": trip.started_at.strftime("%H:%M"),
                    "driver": trip.driver.name if trip.driver else None,
                }
                if trip
                else None
            ),
            "route": {"id": route.id, "name": route.route_name} if route else None,
            "stops": stops,
        })

    routes = []
    for route in TransportRoute.objects.filter(id__in=route_ids).prefetch_related("stops"):
        route_stops = []
        for stop in route.stops.all():
            route_stops.append({
                "id": stop.id,
                "name": stop.stop_name,
                "order": stop.stop_order,
                "lat": float(stop.latitude) if stop.latitude is not None else None,
                "lng": float(stop.longitude) if stop.longitude is not None else None,
                "pickup": (
                    stop.morning_pickup.strftime("%H:%M") if stop.morning_pickup else None
                ),
                "dropoff": (
                    stop.evening_dropoff.strftime("%H:%M") if stop.evening_dropoff else None
                ),
            })
        routes.append({
            "id": route.id,
            "name": route.route_name,
            "start": route.start_location,
            "end": route.end_location,
            "stops": route_stops,
        })

    events = []
    if vehicle_ids:
        for ev in (
            GeofenceEvent.objects.filter(vehicle_id__in=vehicle_ids)
            .select_related("vehicle", "route_stop", "route_stop__route")
            .order_by("-timestamp")[:10]
        ):
            events.append({
                "vehicle": ev.vehicle.registration_number,
                "stop": ev.route_stop.stop_name,
                "route": ev.route_stop.route.route_name,
                "type": ev.event_type,
                "at": ev.timestamp.strftime("%H:%M:%S"),
                "notified": ev.notified,
            })

    return JsonResponse({
        "vehicles": vehicles,
        "routes": routes,
        "geofence_radius_m": tracking.GEOFENCE_RADIUS_M,
        "events": events,
        "fresh_seconds": fresh_s,
        "stale_seconds": stale_s,
        "server_time": timezone.now().strftime("%H:%M:%S"),
    })


@login_required
@require_POST
def api_trip_start(request, pk):
    """Start a trip for a vehicle (Driver Tracking Mode / dashboard)."""
    vehicle = get_object_or_404(Vehicle, pk=pk)
    error = _vehicle_control_error(request.user, vehicle)
    if error:
        return JsonResponse({"error": error}, status=403)
    trip = tracking.get_or_start_trip(vehicle)
    return JsonResponse({"ok": True, "trip_id": trip.id, "trip_type": trip.trip_type})


@login_required
@require_POST
def api_trip_end(request, pk):
    """Close the vehicle's active trip."""
    vehicle = get_object_or_404(Vehicle, pk=pk)
    error = _vehicle_control_error(request.user, vehicle)
    if error:
        return JsonResponse({"error": error}, status=403)
    trip = tracking.end_trip(vehicle)
    return JsonResponse({
        "ok": True,
        "ended": trip is not None,
        "ended_at": trip.ended_at.isoformat() if trip else None,
    })


# ─── PARENT READ-ONLY TRACKING ─────────────────────────────────────────────────

def _parent_children(user):
    """Linked children via the portal's own resolver (link table, then phone).
    Nothing here may assume a relationship the models do not record."""
    from results.portal import parent_children

    return parent_children(user)


@login_required
def parent_tracking(request):
    """Read-only bus tracking for parents.

    Strictly scoped to the parent's own linked children: vehicle, route,
    assigned stop, live position (when fresh), trip status and ETA at their
    stop. No fleet controls, no other students, no other schools.
    """
    user = request.user
    if getattr(user, "role", None) != "parent":
        return redirect("module_transport:dashboard")

    children = _parent_children(user)
    child_ids = [c.id for c in children]
    rows, notifications = [], []
    fresh_s, stale_s = tracking.freshness_thresholds()

    if child_ids:
        assignments = (
            StudentBusAssignment.objects.filter(
                student_id__in=child_ids, is_active=True
            )
            .select_related(
                "student", "vehicle", "vehicle__assigned_route",
                "route", "stop", "stop__route",
            )
            .order_by("student__name")
        )
        for assignment in assignments:
            vehicle = assignment.vehicle
            row = {
                "assignment": assignment,
                "student": assignment.student,
                "vehicle": vehicle,
                "route": assignment.route or (vehicle.assigned_route if vehicle else None),
                "stop": assignment.stop,
                "location": None,
                "trip": None,
                "status": "no_signal",
                "last_update": None,
                "age_seconds": None,
                "lat": None,
                "lng": None,
                "distance_km": None,
                "eta_min": None,
                "eta_time": None,
                "approximate": False,
                "schedule_status": "",
                "schedule_stop": None,
            }
            if vehicle:
                location = VehicleLocation.objects.filter(
                    vehicle=vehicle, is_active=True
                ).first()
                trip = (
                    TripSession.objects.filter(vehicle=vehicle, is_active=True)
                    .select_related("route")
                    .first()
                )
                row["trip"] = trip
                row["status"] = tracking.freshness_status(
                    location.timestamp if location else None
                )
                if location:
                    row["location"] = location
                    row["lat"] = float(location.latitude)
                    row["lng"] = float(location.longitude)
                    row["last_update"] = location.timestamp
                    row["age_seconds"] = int(
                        tracking.age_seconds(location.timestamp) or 0
                    )
                    stop = assignment.stop
                    if (
                        row["status"] == "fresh"
                        and stop
                        and stop.latitude is not None
                        and stop.longitude is not None
                    ):
                        dist_m = tracking.haversine_m(
                            location.latitude, location.longitude,
                            stop.latitude, stop.longitude,
                        )
                        if dist_m is not None:
                            row["distance_km"] = round(dist_m / 1000.0, 2)
                            eta = tracking.eta_minutes_km(
                                row["distance_km"], location.speed_kmh
                            )
                            row["eta_min"] = eta
                            row["eta_time"] = (
                                (timezone.now() + timedelta(minutes=eta)).strftime("%H:%M")
                                if eta is not None
                                else None
                            )

            # No tracker / stale tracker: fall back to the route timetable so
            # a parent still sees an approximate bus position and the
            # expected time at their child's stop.
            if vehicle and row["route"] and row["status"] != "fresh":
                snapshot = tracking.approximate_route_snapshot(
                    row["route"], vehicle=vehicle, location=row["location"],
                )
                row["approximate"] = True
                row["schedule_status"] = snapshot["status_label"]
                if row["lat"] is None and snapshot.get("marker"):
                    row["lat"], row["lng"] = snapshot["marker"]
                target = next(
                    (stop for stop in snapshot["stops"]
                     if assignment.stop_id and stop["id"] == assignment.stop_id),
                    None,
                )
                if target is not None:
                    minutes = target.get("minutes_to")
                    row["eta_min"] = minutes if minutes is not None and minutes >= 0 else None
                    row["eta_time"] = target.get("scheduled")
                    row["schedule_stop"] = target
            rows.append(row)

        notifications = list(
            NotificationLog.objects.filter(student_id__in=child_ids)
            .select_related("related_geofence_event")
            .order_by("-timestamp")[:10]
        )

    context = {
        "children": children,
        "rows": rows,
        "notifications": notifications,
        "fresh_seconds": fresh_s,
        "stale_seconds": stale_s,
        "has_children": bool(child_ids),
        "map_payload": json.dumps([
            {
                "id": r["vehicle"].id,
                "reg": r["vehicle"].registration_number,
                "lat": r["lat"],
                "lng": r["lng"],
                "status": r["status"],
                "stop": (
                    {
                        "name": r["stop"].stop_name,
                        "lat": float(r["stop"].latitude)
                        if r["stop"].latitude is not None else None,
                        "lng": float(r["stop"].longitude)
                        if r["stop"].longitude is not None else None,
                    }
                    if r["stop"]
                    else None
                ),
            }
            for r in rows
            if r["vehicle"]
        ]),
    }
    return render(request, "transport/parent_tracking.html", context)
