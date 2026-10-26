"""Intelligent live-tracking engine: GPS ingestion, geofencing, ETA, alerts.

Pure Django (no external geo libs) — distances use the haversine formula.
Every alert is written to NotificationLog so parent/staff alerts are audited.
"""
import math
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from .models import (
    Driver,
    GeofenceEvent,
    NotificationLog,
    RouteStop,
    TripSession,
    VehicleLocation,
    VehiclePosition,
)

# Geofence radius around each stop (metres). A stop with no coordinates
# is simply skipped — geofencing requires GPS on the stop.
GEOFENCE_RADIUS_M = 150
# "Bus approaching" alert ring (metres) — larger than the geofence itself.
APPROACH_RADIUS_M = 800
# Minimum speed used in ETA maths so we never divide by zero.
MIN_SPEED_KMH = 5

# GPS freshness thresholds (seconds). Operational guidance, configurable
# per deployment — they describe how old the last ACCEPTED update is, they
# do not claim anything about GPS satellite connectivity.
FRESH_SECONDS = 30
STALE_SECONDS = 180


def freshness_thresholds():
    """(fresh, stale) window in seconds — settings-overridable."""
    from django.conf import settings

    fresh = getattr(settings, "TRACKING_FRESH_SECONDS", FRESH_SECONDS)
    stale = getattr(settings, "TRACKING_STALE_SECONDS", STALE_SECONDS)
    try:
        fresh = int(fresh)
    except (TypeError, ValueError):
        fresh = FRESH_SECONDS
    try:
        stale = int(stale)
    except (TypeError, ValueError):
        stale = STALE_SECONDS
    return fresh, max(stale, fresh)


def age_seconds(timestamp, now=None):
    """Seconds since ``timestamp`` (None when there is no timestamp)."""
    if timestamp is None:
        return None
    now = now or timezone.now()
    try:
        delta = (now - timestamp).total_seconds()
    except TypeError:
        # Naive timestamp (tests / legacy rows) — treat as UTC.
        delta = (now.replace(tzinfo=None) - timestamp.replace(tzinfo=None)).total_seconds()
    return max(0.0, delta)


def freshness_status(timestamp, now=None):
    """fresh | stale | offline | no_signal for a last-accepted update."""
    if timestamp is None:
        return "no_signal"
    age = age_seconds(timestamp, now)
    fresh, stale = freshness_thresholds()
    if age <= fresh:
        return "fresh"
    if age <= stale:
        return "stale"
    return "offline"


def haversine_m(lat1, lng1, lat2, lng2):
    """Great-circle distance between two points in metres."""
    if None in (lat1, lng1, lat2, lng2):
        return None
    lat1, lng1, lat2, lng2 = (float(v) for v in (lat1, lng1, lat2, lng2))
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def eta_minutes_km(distance_km, speed_kmh):
    """Travel time in whole minutes for a distance at a given speed."""
    if distance_km is None:
        return None
    speed = max(float(speed_kmh or 0), MIN_SPEED_KMH)
    return max(1, round((float(distance_km) / speed) * 60))


def active_trip_type(now=None):
    """Morning runs before noon, evening runs from noon on."""
    return "morning" if (now or timezone.now()).hour < 12 else "evening"


def _vehicle_driver(vehicle):
    return (
        Driver.objects.filter(assigned_vehicle=vehicle, status="active")
        .select_related("user")
        .first()
    )


def get_or_start_trip(vehicle):
    """Return the vehicle's active trip, auto-starting one when a GPS ping
    arrives with no active session (route comes from the vehicle assignment)."""
    trip = TripSession.objects.filter(vehicle=vehicle, is_active=True).first()
    if trip:
        return trip
    trip = TripSession.objects.create(
        vehicle=vehicle,
        route=vehicle.assigned_route,
        trip_type=active_trip_type(),
        driver=_vehicle_driver(vehicle),
        is_active=True,
    )
    NotificationLog.objects.create(
        event_type="trip_started",
        channel="in_app",
        status="sent",
        message=(
            f"Trip started: {vehicle.registration_number} "
            f"{trip.get_trip_type_display()}"
            + (f" on route {trip.route.route_name}" if trip.route else "")
        ),
    )
    return trip


def end_trip(vehicle):
    """Close the vehicle's active trip (returns the session or None)."""
    trip = TripSession.objects.filter(vehicle=vehicle, is_active=True).first()
    if not trip:
        return None
    trip.is_active = False
    trip.ended_at = timezone.now()
    trip.save(update_fields=["is_active", "ended_at"])
    NotificationLog.objects.create(
        event_type="trip_ended",
        channel="in_app",
        status="sent",
        message=(
            f"Trip ended: {vehicle.registration_number} "
            f"{trip.get_trip_type_display()}"
        ),
    )
    return trip


def _alert_students_at_stop(stop, vehicle, event, trip_type):
    """Queue an SMS for the parents of every student assigned to this stop
    and log each alert in NotificationLog."""
    from django.contrib.auth import get_user_model
    from modules.sms.services import enqueue_sms

    User = get_user_model()
    assignments = stop.students.select_related("student").filter(is_active=True)
    event_type = "bus_arrived"

    for assignment in assignments:
        student = assignment.student
        phone = (student.parent_phone or "").strip()
        message = (
            f"EduData Hub: The school bus {vehicle.registration_number} "
            f"has arrived at {stop.stop_name} "
            f"({'morning pickup' if trip_type == 'morning' else 'evening drop-off'}). "
            f"Please ensure {student.name} is ready."
        )
        if phone:
            enqueue_sms(
                school=vehicle.school,
                sender=None,
                phone=phone,
                recipient_name=student.parent_name
                if hasattr(student, "parent_name")
                else student.name,
                message=message,
                source="transport_tracking",
                students=[student],
            )
            NotificationLog.objects.create(
                student=student,
                event_type=event_type,
                message=message,
                channel="sms",
                status="pending",
                related_geofence_event=event,
            )
    # One in-app note to the school so admins see geofence activity.
    NotificationLog.objects.create(
        event_type=event_type,
        message=(
            f"Bus {vehicle.registration_number} entered the geofence of "
            f"stop {stop.stop_name} ({stop.route.route_name})."
        ),
        channel="in_app",
        status="sent",
        related_geofence_event=event,
    )


def process_location(vehicle, lat, lng, speed_kmh=None, heading=None):
    """Ingest one GPS ping: store history + latest location, keep the trip
    session alive, run geofence checks and queue alerts.

    Returns {"trip": TripSession, "events": [GeofenceEvent, ...]}.
    """
    lat = Decimal(str(lat))
    lng = Decimal(str(lng))
    speed_kmh = Decimal(str(speed_kmh)) if speed_kmh is not None else None
    heading = Decimal(str(heading)) if heading is not None else None

    VehicleLocation.objects.update_or_create(
        vehicle=vehicle,
        defaults={
            "latitude": lat,
            "longitude": lng,
            "speed_kmh": speed_kmh if speed_kmh is not None else Decimal("0"),
            "heading": heading if heading is not None else Decimal("0"),
            "is_active": True,
            "timestamp": timezone.now(),
        },
    )

    trip = get_or_start_trip(vehicle) if vehicle.assigned_route else None
    VehiclePosition.objects.create(
        vehicle=vehicle,
        latitude=lat,
        longitude=lng,
        speed_kmh=speed_kmh,
        heading=heading,
        route=trip.route if trip else vehicle.assigned_route,
        is_active_trip=trip is not None,
    )
    result = {"trip": trip, "events": []}
    if not trip or not trip.route:
        return result

    for stop in trip.route.stops.exclude(latitude=None).exclude(longitude=None):
        dist = haversine_m(lat, lng, stop.latitude, stop.longitude)
        if dist is None:
            continue
        last = (
            GeofenceEvent.objects.filter(vehicle=vehicle, route_stop=stop)
            .order_by("-timestamp")
            .first()
        )
        inside = dist <= GEOFENCE_RADIUS_M
        if inside and (not last or last.event_type != "entered"):
            event = GeofenceEvent.objects.create(
                vehicle=vehicle, route_stop=stop, event_type="entered"
            )
            _alert_students_at_stop(stop, vehicle, event, trip.trip_type)
            event.notified = True
            event.save(update_fields=["notified"])
            result["events"].append(event)
        elif not inside and last and last.event_type == "entered":
            result["events"].append(
                GeofenceEvent.objects.create(
                    vehicle=vehicle, route_stop=stop, event_type="exited"
                )
            )
    return result


def stop_eta_list(vehicle, lat=None, lng=None, speed_kmh=None, timestamp=None):
    """ETA from the vehicle's current position to every stop on its route,
    in stop order. Stops without coordinates get eta=None.

    Pass ``lat``/``lng`` (and optionally ``timestamp``) when the caller
    already holds the position — that skips the extra VehicleLocation
    query. ETAs are suppressed unless the position is fresh: a stale bus
    must never be shown with a confident arrival time.
    """
    location = None
    if lat is None or lng is None:
        location = VehicleLocation.objects.filter(vehicle=vehicle).first()
        if not location:
            return []
        lat, lng = location.latitude, location.longitude
        speed_kmh = speed_kmh or location.speed_kmh
        timestamp = location.timestamp
    elif timestamp is None:
        # Caller supplied a live position with no age — treat as current.
        timestamp = None

    route = vehicle.assigned_route
    if not route or lat is None or lng is None:
        return []

    status = freshness_status(timestamp) if timestamp is not None else "fresh"
    eta_allowed = status == "fresh"

    etas = []
    for stop in route.stops.all():
        dist_m = haversine_m(lat, lng, stop.latitude, stop.longitude)
        dist_km = round(dist_m / 1000.0, 2) if dist_m is not None else None
        eta = (
            eta_minutes_km(dist_km, speed_kmh)
            if (dist_m is not None and eta_allowed)
            else None
        )
        etas.append({
            "stop_id": stop.id,
            "stop_name": stop.stop_name,
            "stop_order": stop.stop_order,
            "lat": float(stop.latitude) if stop.latitude is not None else None,
            "lng": float(stop.longitude) if stop.longitude is not None else None,
            "distance_km": dist_km,
            "eta_min": eta,
            "eta_time": (
                (timezone.now() + timedelta(minutes=eta)).strftime("%H:%M")
                if eta is not None
                else None
            ),
            "eta_status": status if dist_m is not None else "unknown",
        })
    return etas


def recent_geofence_events(school, limit=15):
    """Latest geofence activity for a school's fleet (for the live feed)."""
    return (
        GeofenceEvent.objects.filter(vehicle__school=school)
        .select_related("vehicle", "route_stop", "route_stop__route")
        .order_by("-timestamp")[:limit]
    )
