"""
Module 3: School Transport & Fleet Management — Views
All views are function-based, school-scoped, and gated with
@login_required + @subscription_required following the existing convention.
"""
import hmac
import io
import json
import logging
import os
import qrcode
from decimal import Decimal
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth.decorators import login_required
from results.views import require_perm
from django.contrib import messages
from django.shortcuts import render, get_object_or_404, redirect
from django.http import JsonResponse, HttpResponse
from django.utils import timezone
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
    TripSession, VehicleLocation,
    IncidentReport, VehicleLocation, TransportAnnouncement,
)


def get_school(request):
    """Return the school for this user (None for super_admin/ceo)."""
    if request.user.role in ("super_admin", "ceo"):
        return None
    return getattr(request.user, "school", None)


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

    context = {
        # Core data
        "vehicles": vehicles.select_related("assigned_route"),
        "drivers": drivers.select_related("assigned_vehicle"),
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
        # Leaflet/OpenStreetMap fallback otherwise (see dashboard template)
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
        Driver.objects.create(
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
        driver.assigned_vehicle_id = request.POST.get("assigned_vehicle") or None
        driver.status = request.POST.get("status", driver.status)
        driver.notes = request.POST.get("notes", driver.notes).strip()
        if request.FILES.get("photo"):
            driver.photo = request.FILES["photo"]
        if request.FILES.get("license_doc"):
            driver.license_doc = request.FILES["license_doc"]
        driver.save()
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
    stop = get_object_or_404(RouteStop, pk=pk)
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

        # Deactivate any existing active assignment for same student + year
        StudentBusAssignment.objects.filter(
            student_id=student_id, academic_year_id=academic_year_id, is_active=True
        ).update(is_active=False)

        assignment = StudentBusAssignment.objects.create(
            school=school,
            student_id=student_id,
            vehicle_id=vehicle_id,
            route_id=route_id,
            stop_id=stop_id,
            academic_year_id=academic_year_id,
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
    assignment = get_object_or_404(StudentBusAssignment, pk=pk)
    assignment.is_active = False
    assignment.save(update_fields=["is_active"])
    messages.success(request, "Student unassigned from bus.")
    return redirect("module_transport:dashboard")


@login_required
@subscription_required
def assignment_qr(request, pk):
    assignment = get_object_or_404(StudentBusAssignment, pk=pk)
    if not assignment.qr_code:
        _generate_qr(assignment)
        assignment.refresh_from_db()
    if assignment.qr_code:
        response = HttpResponse(assignment.qr_code.read(), content_type="image/png")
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
        student_id = request.POST["student_id"]
        vehicle_id = request.POST["vehicle_id"]
        obj, _ = BoardingRecord.objects.get_or_create(
            school=school,
            student_id=student_id,
            vehicle_id=vehicle_id,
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
    try:
        vehicle_id = request.POST["vehicle_id"]
        MaintenanceRecord.objects.create(
            vehicle_id=vehicle_id,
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
    record = get_object_or_404(MaintenanceRecord, pk=pk)
    record.status = "completed"
    record.save(update_fields=["status"])
    messages.success(request, "Maintenance marked as completed.")
    return redirect("module_transport:dashboard")


# ─── FUEL ─────────────────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def fuel_add(request):
    try:
        amount = Decimal(request.POST.get("amount_liters", "0") or "0")
        cost_per = Decimal(request.POST.get("cost_per_liter", "0") or "0")
        total = Decimal(request.POST.get("total_cost", "0") or str(amount * cost_per))
        FuelRecord.objects.create(
            vehicle_id=request.POST["vehicle_id"],
            driver_id=request.POST.get("driver_id") or None,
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
                v = Vehicle.objects.get(pk=request.POST["vehicle_id"], school=school)
                new_odo = Decimal(odo)
                if new_odo > v.odometer_km:
                    v.odometer_km = new_odo
                    v.save(update_fields=["odometer_km"])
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
    try:
        SafetyChecklist.objects.create(
            vehicle_id=request.POST["vehicle_id"],
            driver_id=request.POST.get("driver_id") or None,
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
    return redirect("module_transport:dashboard")


# ─── INCIDENT REPORT ──────────────────────────────────────────────────────────

@login_required
@subscription_required
@require_POST
def incident_add(request):
    try:
        IncidentReport.objects.create(
            vehicle_id=request.POST["vehicle_id"],
            driver_id=request.POST.get("driver_id") or None,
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
    incident = get_object_or_404(IncidentReport, pk=pk)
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
        speed = data.get("speed_kmh", data.get("speed"))
        heading = data.get("heading")

        result = tracking.process_location(
            vehicle,
            lat=float(lat),
            lng=float(lng),
            speed_kmh=float(speed) if speed is not None else None,
            heading=float(heading) if heading is not None else None,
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


@login_required
def api_tracking_feed(request):
    """Everything the intelligent live map needs in one poll: vehicles
    (same fields as api_vehicle_locations plus trip/route/stop ETAs),
    route polylines, stop geofences and recent geofence activity."""
    school = get_school(request)
    locations = (
        VehicleLocation.objects.filter(vehicle__school=school, is_active=True)
        if school
        else VehicleLocation.objects.filter(is_active=True)
    ).select_related("vehicle", "vehicle__assigned_route")

    vehicles, route_ids = [], set()
    for loc in locations:
        v = loc.vehicle
        trip = (
            TripSession.objects.filter(vehicle=v, is_active=True)
            .select_related("route", "driver")
            .first()
        )
        route = trip.route if trip else v.assigned_route
        if route:
            route_ids.add(route.id)
        vehicles.append({
            "id": v.id,
            "reg": v.registration_number,
            "make": v.make,
            "model": v.model,
            "status": v.status,
            "lat": float(loc.latitude),
            "lng": float(loc.longitude),
            "speed": float(loc.speed_kmh),
            "heading": float(loc.heading),
            "timestamp": loc.timestamp.strftime("%H:%M:%S"),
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
            "stops": tracking.stop_eta_list(v),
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
    if school:
        for ev in tracking.recent_geofence_events(school):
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
        "server_time": timezone.now().strftime("%H:%M:%S"),
    })


@login_required
@require_POST
def api_trip_start(request, pk):
    """Manually start a trip for a vehicle (driver PWA / dashboard)."""
    vehicle = get_object_or_404(Vehicle, pk=pk)
    school = get_school(request)
    if school and vehicle.school_id != school.id:
        return JsonResponse({"error": "Not your vehicle"}, status=403)
    trip = tracking.get_or_start_trip(vehicle)
    return JsonResponse({"ok": True, "trip_id": trip.id, "trip_type": trip.trip_type})


@login_required
@require_POST
def api_trip_end(request, pk):
    """Close the vehicle's active trip."""
    vehicle = get_object_or_404(Vehicle, pk=pk)
    school = get_school(request)
    if school and vehicle.school_id != school.id:
        return JsonResponse({"error": "Not your vehicle"}, status=403)
    trip = tracking.end_trip(vehicle)
    return JsonResponse({
        "ok": True,
        "ended": trip is not None,
        "ended_at": trip.ended_at.isoformat() if trip else None,
    })
