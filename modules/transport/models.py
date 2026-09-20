"""
Module 3: School Transport & Fleet Management
Models for vehicles, drivers, routes, boarding, maintenance, fuel, safety, GPS.

FK conventions (from docs/ARCHITECTURE.md):
- Every per-school table has school = FK("results.School")
- User refs use settings.AUTH_USER_MODEL with SET_NULL, null=True
- Time-scoped data FKs to AcademicYear / Term (nullable)
- Never duplicate a core model here
"""
from django.db import models
from django.conf import settings
from django.utils import timezone
import os


def vehicle_doc_path(instance, filename):
    return f"transport/vehicles/{instance.vehicle.registration_number}/{filename}"

def driver_doc_path(instance, filename):
    return f"transport/drivers/{instance.id}/{filename}"

def incident_photo_path(instance, filename):
    return f"transport/incidents/{filename}"

def qr_code_path(instance, filename):
    return f"transport/qr/{filename}"


# ─── VEHICLE ──────────────────────────────────────────────────────────────────

class Vehicle(models.Model):
    FUEL_CHOICES = [
        ("petrol", "Petrol"),
        ("diesel", "Diesel"),
        ("electric", "Electric"),
        ("hybrid", "Hybrid"),
        ("cng", "CNG"),
    ]
    STATUS_CHOICES = [
        ("active", "Active"),
        ("maintenance", "Under Maintenance"),
        ("retired", "Retired"),
        ("grounded", "Grounded"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="transport_vehicles"
    )
    registration_number = models.CharField(max_length=20)
    make = models.CharField(max_length=60, help_text="e.g. Toyota")
    model = models.CharField(max_length=60, help_text="e.g. Coaster")
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    color = models.CharField(max_length=30, blank=True)
    capacity = models.PositiveIntegerField(default=30, help_text="Passenger seats")
    fuel_type = models.CharField(max_length=20, choices=FUEL_CHOICES, default="diesel")
    odometer_km = models.DecimalField(max_digits=10, decimal_places=1, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    assigned_route = models.ForeignKey(
        "TransportRoute",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vehicles",
    )
    # Compliance dates
    insurance_expiry = models.DateField(null=True, blank=True)
    inspection_date = models.DateField(null=True, blank=True)
    ntsa_inspection_expiry = models.DateField(null=True, blank=True)
    # Documents
    insurance_doc = models.FileField(upload_to="transport/docs/", null=True, blank=True)
    inspection_doc = models.FileField(upload_to="transport/docs/", null=True, blank=True)

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("school", "registration_number")
        ordering = ["registration_number"]

    def __str__(self):
        return f"{self.registration_number} ({self.make} {self.model})"

    @property
    def insurance_days_left(self):
        if self.insurance_expiry:
            return (self.insurance_expiry - timezone.now().date()).days
        return None

    @property
    def inspection_days_left(self):
        if self.ntsa_inspection_expiry:
            return (self.ntsa_inspection_expiry - timezone.now().date()).days
        return None

    @property
    def is_compliant(self):
        today = timezone.now().date()
        ins_ok = self.insurance_expiry and self.insurance_expiry >= today
        insp_ok = (not self.ntsa_inspection_expiry) or self.ntsa_inspection_expiry >= today
        return ins_ok and insp_ok


# ─── DRIVER ───────────────────────────────────────────────────────────────────

class Driver(models.Model):
    STATUS_CHOICES = [
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("on_leave", "On Leave"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="transport_drivers"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="driver_profile",
    )
    name = models.CharField(max_length=100)
    license_number = models.CharField(max_length=40)
    license_expiry = models.DateField()
    contact = models.CharField(max_length=20)
    emergency_contact = models.CharField(max_length=20, blank=True)
    assigned_vehicle = models.ForeignKey(
        Vehicle,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="drivers",
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    license_doc = models.FileField(upload_to="transport/docs/", null=True, blank=True)
    photo = models.ImageField(upload_to="transport/drivers/", null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def license_days_left(self):
        return (self.license_expiry - timezone.now().date()).days


# ─── ROUTE & STOPS ────────────────────────────────────────────────────────────

class TransportRoute(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="transport_routes"
    )
    route_name = models.CharField(max_length=100)
    start_location = models.CharField(max_length=120)
    end_location = models.CharField(max_length=120)
    distance_km = models.DecimalField(max_digits=8, decimal_places=1, null=True, blank=True)
    estimated_time_minutes = models.PositiveIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("school", "route_name")
        ordering = ["route_name"]

    def __str__(self):
        return self.route_name


class RouteStop(models.Model):
    route = models.ForeignKey(
        TransportRoute, on_delete=models.CASCADE, related_name="stops"
    )
    stop_name = models.CharField(max_length=100)
    stop_order = models.PositiveSmallIntegerField(default=1)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    morning_pickup = models.TimeField(null=True, blank=True)
    evening_dropoff = models.TimeField(null=True, blank=True)

    class Meta:
        ordering = ["route", "stop_order"]

    def __str__(self):
        return f"{self.route.route_name} → {self.stop_name}"


# ─── STUDENT BUS ASSIGNMENT ───────────────────────────────────────────────────

class StudentBusAssignment(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="bus_assignments"
    )
    student = models.ForeignKey(
        "results.Student",
        on_delete=models.CASCADE,
        related_name="bus_assignments",
    )
    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.SET_NULL, null=True, related_name="student_assignments"
    )
    route = models.ForeignKey(
        TransportRoute,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_assignments",
    )
    stop = models.ForeignKey(
        RouteStop,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    seat_number = models.CharField(max_length=10, blank=True)
    academic_year = models.ForeignKey(
        "results.AcademicYear",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transport_assignments",
    )
    is_active = models.BooleanField(default=True)
    qr_code = models.ImageField(upload_to="transport/qr/", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "academic_year")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.student} → {self.vehicle}"


# ─── BOARDING RECORD ──────────────────────────────────────────────────────────

class BoardingRecord(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="boarding_records"
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.CASCADE, related_name="boarding_records"
    )
    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="boarding_records"
    )
    date = models.DateField(default=timezone.now)
    morning_boarded = models.BooleanField(default=False)
    morning_alighted = models.BooleanField(default=False)
    evening_boarded = models.BooleanField(default=False)
    evening_alighted = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="boarding_records_recorded",
    )

    class Meta:
        unique_together = ("student", "vehicle", "date")
        ordering = ["-date"]

    def __str__(self):
        return f"{self.student} on {self.date}"


# ─── MAINTENANCE ──────────────────────────────────────────────────────────────

class MaintenanceRecord(models.Model):
    MAINTENANCE_TYPES = [
        ("oil_change", "Oil Change"),
        ("tyre_rotation", "Tyre Rotation"),
        ("brake_service", "Brake Service"),
        ("engine_service", "Engine Service"),
        ("body_repair", "Body Repair"),
        ("electrical", "Electrical"),
        ("general_service", "General Service"),
        ("other", "Other"),
    ]
    STATUS_CHOICES = [
        ("scheduled", "Scheduled"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
        ("overdue", "Overdue"),
    ]

    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="maintenance_records"
    )
    maintenance_type = models.CharField(max_length=30, choices=MAINTENANCE_TYPES)
    date = models.DateField()
    cost = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    provider = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    odometer_at_service = models.DecimalField(
        max_digits=10, decimal_places=1, null=True, blank=True
    )
    next_due_date = models.DateField(null=True, blank=True)
    next_due_km = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="scheduled")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="maintenance_records_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.vehicle} — {self.get_maintenance_type_display()} ({self.date})"


# ─── FUEL RECORDS ─────────────────────────────────────────────────────────────

class FuelRecord(models.Model):
    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="fuel_records"
    )
    driver = models.ForeignKey(
        Driver,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="fuel_records",
    )
    date = models.DateField(default=timezone.now)
    amount_liters = models.DecimalField(max_digits=8, decimal_places=2)
    cost_per_liter = models.DecimalField(max_digits=8, decimal_places=2)
    total_cost = models.DecimalField(max_digits=12, decimal_places=2)
    odometer_reading = models.DecimalField(max_digits=10, decimal_places=1)
    supplier = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.vehicle} — {self.amount_liters}L on {self.date}"


# ─── SAFETY CHECKLIST ─────────────────────────────────────────────────────────

class SafetyChecklist(models.Model):
    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="safety_checklists"
    )
    driver = models.ForeignKey(
        Driver,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_checklists",
    )
    date = models.DateField(default=timezone.now)
    tires_ok = models.BooleanField(default=False)
    brakes_ok = models.BooleanField(default=False)
    lights_ok = models.BooleanField(default=False)
    horn_ok = models.BooleanField(default=False)
    mirrors_ok = models.BooleanField(default=False)
    fuel_level_ok = models.BooleanField(default=False)
    fire_extinguisher_ok = models.BooleanField(default=False)
    first_aid_ok = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    checked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="safety_checklists_checked",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.vehicle} safety check on {self.date}"

    @property
    def pass_count(self):
        checks = [
            self.tires_ok, self.brakes_ok, self.lights_ok, self.horn_ok,
            self.mirrors_ok, self.fuel_level_ok, self.fire_extinguisher_ok, self.first_aid_ok
        ]
        return sum(checks)

    @property
    def total_checks(self):
        return 8

    @property
    def is_passed(self):
        return self.pass_count == self.total_checks


# ─── INCIDENT REPORT ──────────────────────────────────────────────────────────

class IncidentReport(models.Model):
    INCIDENT_TYPES = [
        ("accident", "Accident"),
        ("breakdown", "Breakdown"),
        ("near_miss", "Near Miss"),
        ("theft", "Theft/Vandalism"),
        ("delay", "Route Delay"),
        ("medical", "Medical Emergency"),
        ("other", "Other"),
    ]
    STATUS_CHOICES = [
        ("open", "Open"),
        ("investigating", "Under Investigation"),
        ("resolved", "Resolved"),
        ("closed", "Closed"),
    ]

    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="incidents"
    )
    driver = models.ForeignKey(
        Driver, on_delete=models.SET_NULL, null=True, blank=True, related_name="incidents"
    )
    date = models.DateField(default=timezone.now)
    incident_type = models.CharField(max_length=20, choices=INCIDENT_TYPES)
    location = models.CharField(max_length=200, blank=True)
    description = models.TextField()
    actions_taken = models.TextField(blank=True)
    injuries_reported = models.BooleanField(default=False)
    photo = models.ImageField(upload_to="transport/incidents/", null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open")
    reported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transport_incidents_reported",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.get_incident_type_display()} — {self.vehicle} ({self.date})"


# ─── GPS / LIVE LOCATION ──────────────────────────────────────────────────────

class VehicleLocation(models.Model):
    """Stores the latest known GPS location per vehicle (upserted, not appended)."""
    vehicle = models.OneToOneField(
        Vehicle, on_delete=models.CASCADE, related_name="location"
    )
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, default=0)
    speed_kmh = models.DecimalField(max_digits=6, decimal_places=1, default=0)
    heading = models.DecimalField(max_digits=5, decimal_places=1, default=0)
    is_active = models.BooleanField(default=True)
    timestamp = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f"{self.vehicle} @ {self.latitude},{self.longitude}"


# ─── ANNOUNCEMENTS ────────────────────────────────────────────────────────────

class TransportAnnouncement(models.Model):
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="transport_announcements"
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="transport_announcements",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title


# ─── INTELLIGENT LIVE TRACKING ───────────────────────────────────────────────

class VehiclePosition(models.Model):
    """Append-only GPS ping history (VehicleLocation keeps only the latest)."""

    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="positions"
    )
    latitude = models.DecimalField(max_digits=10, decimal_places=7)
    longitude = models.DecimalField(max_digits=10, decimal_places=7)
    speed_kmh = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )
    heading = models.DecimalField(
        max_digits=5, decimal_places=1, null=True, blank=True,
        help_text="Direction of travel in degrees (0-360)",
    )
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    route = models.ForeignKey(
        TransportRoute, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="positions",
        help_text="Route the vehicle was running when this ping arrived",
    )
    is_active_trip = models.BooleanField(default=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["vehicle", "-timestamp"]),
        ]

    def __str__(self):
        return f"{self.vehicle} @ {self.latitude},{self.longitude}"


class GeofenceEvent(models.Model):
    """Every entry/exit of a vehicle into/out of a route stop's geofence."""

    EVENT_CHOICES = [
        ("entered", "Entered geofence"),
        ("exited", "Exited geofence"),
    ]

    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="geofence_events"
    )
    route_stop = models.ForeignKey(
        RouteStop, on_delete=models.CASCADE, related_name="geofence_events"
    )
    event_type = models.CharField(max_length=10, choices=EVENT_CHOICES)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    notified = models.BooleanField(
        default=False,
        help_text="Whether parents/staff were alerted for this event",
    )

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["vehicle", "route_stop", "-timestamp"]),
        ]

    def __str__(self):
        return f"{self.vehicle} {self.event_type} {self.route_stop}"


class TripSession(models.Model):
    """One school run (morning pickup or evening drop-off) for a vehicle."""

    TRIP_CHOICES = [
        ("morning", "Morning run"),
        ("evening", "Evening run"),
    ]

    vehicle = models.ForeignKey(
        Vehicle, on_delete=models.CASCADE, related_name="trip_sessions"
    )
    route = models.ForeignKey(
        TransportRoute, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="trip_sessions",
    )
    trip_type = models.CharField(max_length=10, choices=TRIP_CHOICES)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    driver = models.ForeignKey(
        Driver, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="trip_sessions",
    )

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.vehicle} {self.get_trip_type_display()} @ {self.started_at:%Y-%m-%d %H:%M}"


class NotificationLog(models.Model):
    """Audit trail of every tracking alert sent to parents/staff."""

    EVENT_CHOICES = [
        ("bus_approaching", "Bus approaching stop"),
        ("bus_arrived", "Bus arrived at stop"),
        ("student_boarded", "Student boarded"),
        ("student_alighted", "Student alighted"),
        ("trip_started", "Trip started"),
        ("trip_ended", "Trip ended"),
    ]
    CHANNEL_CHOICES = [
        ("sms", "SMS"),
        ("email", "Email"),
        ("in_app", "In-app"),
    ]
    STATUS_CHOICES = [
        ("sent", "Sent"),
        ("failed", "Failed"),
        ("pending", "Pending"),
    ]

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="transport_notifications",
    )
    student = models.ForeignKey(
        "results.Student", on_delete=models.SET_NULL,
        null=True, blank=True, related_name="transport_notifications",
    )
    event_type = models.CharField(max_length=20, choices=EVENT_CHOICES)
    message = models.TextField()
    channel = models.CharField(max_length=10, choices=CHANNEL_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending")
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    related_geofence_event = models.ForeignKey(
        GeofenceEvent, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notification_logs",
    )

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.get_event_type_display()} → {self.channel}/{self.status}"
