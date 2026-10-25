"""
Module 3: School Transport & Fleet Management — Tests
"""
import json
import os
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from modules.sms.models import SmsLog
from results.models import School, SchoolSubscription, Student

from .models import (
    GeofenceEvent,
    NotificationLog,
    RouteStop,
    StudentBusAssignment,
    TransportRoute,
    TripSession,
    Vehicle,
    VehicleLocation,
    VehiclePosition,
)
from .tracking import (
    GEOFENCE_RADIUS_M,
    eta_minutes_km,
    haversine_m,
    process_location,
)

User = get_user_model()


class TransportDashboardMapProviderTests(TestCase):
    """The live-tracking map must use Google Maps when GOOGLE_MAPS_API_KEY is
    set and fall back to Leaflet/OpenStreetMap without it (never broken)."""

    def setUp(self):
        self.school = School.objects.create(name="Test Academy")
        self.user = User.objects.create_user(username="transport_admin", email="t@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
        # The School model may auto-create a subscription; make sure it's valid
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={
                "plan_type": "trial",
                "start_date": date.today(),
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        self.client.force_login(self.user)

    def test_fallback_without_key(self):
        # No GOOGLE_MAPS_API_KEY configured → Leaflet/OSM fallback + setup banner
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_MAPS_API_KEY", None)
            resp = self.client.get(reverse("module_transport:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("unpkg.com/leaflet", body)                # Leaflet fallback is loaded
        self.assertNotIn("maps.googleapis.com", body)           # Google script is NOT loaded
        self.assertIn("Google Maps not connected yet", body)    # key-missing banner is shown

    def test_google_maps_with_key(self):
        # GOOGLE_MAPS_API_KEY configured → Google Maps script loads, no Leaflet, no banner
        with mock.patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "AIza-test-key"}, clear=False):
            resp = self.client.get(reverse("module_transport:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("maps.googleapis.com/maps/api/js?key=AIza-test-key", body)
        self.assertNotIn("unpkg.com/leaflet", body)             # Leaflet not loaded when Google is active
        self.assertNotIn("Google Maps not connected yet", body)  # banner hidden


class TrackingEngineTests(TestCase):
    """Pure maths: haversine + ETA."""

    def test_haversine_known_distance(self):
        # Nairobi CBD → Jomo Kenyatta International Airport ≈ 15.5 km
        dist = haversine_m(-1.286389, 36.817223, -1.319167, 36.927778)
        self.assertAlmostEqual(dist, 12500, delta=2500)

    def test_haversine_zero(self):
        self.assertEqual(haversine_m(-1.0, 36.8, -1.0, 36.8), 0)

    def test_eta_floor(self):
        # 10 km at 60 km/h -> 10 minutes
        self.assertEqual(eta_minutes_km(10, 60), 10)
        # Division-by-zero guard: speed floors at 5 km/h
        self.assertEqual(eta_minutes_km(10, 0), 120)
        self.assertIsNone(eta_minutes_km(None, 60))


class GeofenceTrackingTests(TestCase):
    """Full ingestion pipeline: history, trip sessions, geofence events,
    parent alerts and NotificationLog audit rows."""

    def setUp(self):
        self.school = School.objects.create(name="Track Academy")
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KAA 123A",
            make="Toyota", model="Coaster",
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="Mbiata",
            start_location="Sindo", end_location="Mbiata",
        )
        self.vehicle.assigned_route = self.route
        self.vehicle.save()
        # Gingo stop with real coordinates; ping lands inside its geofence
        self.stop = RouteStop.objects.create(
            route=self.route, stop_name="Gingo", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
            morning_pickup="07:00", evening_dropoff="16:30",
        )
        self.student = Student.objects.create(
            school=self.school, student_id="T001", name="Asha Otieno",
            gender="F", parent_phone="+254700111222",
        )
        StudentBusAssignment.objects.create(
            school=self.school, student=self.student,
            vehicle=self.vehicle, route=self.route, stop=self.stop,
        )
        self.url = "/modules/transport/api/location/update/"

    def _post(self, payload):
        import json as _json
        return self.client.post(
            self.url, data=_json.dumps(payload), content_type="application/json"
        )

    def test_spec_payload_creates_position_trip_and_geofence_entry(self):
        # Ping ~55 m from the stop → inside the geofence
        resp = self._post({
            "vehicle_id": self.vehicle.id,
            "latitude": -1.292500, "longitude": 36.821900,
            "speed_kmh": 32.0, "heading": 180.5,
            "timestamp": "2026-09-20T10:00:00Z",
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertIn("trip_id", body)
        self.assertEqual(
            [e["type"] for e in body["geofence_events"]], ["entered"]
        )
        self.assertEqual(body["geofence_events"][0]["stop"], "Gingo")

        # History row + upserted latest location
        self.assertEqual(VehiclePosition.objects.filter(vehicle=self.vehicle).count(), 1)
        loc = VehicleLocation.objects.get(vehicle=self.vehicle)
        self.assertAlmostEqual(float(loc.latitude), -1.2925, places=5)

        # Auto-started trip session
        trip = TripSession.objects.get(vehicle=self.vehicle, is_active=True)
        self.assertEqual(body["trip_id"], trip.id)
        self.assertIn(trip.trip_type, ("morning", "evening"))

        # Geofence event + alert audit trail (SMS queued + in-app copy)
        event = GeofenceEvent.objects.get(
            vehicle=self.vehicle, route_stop=self.stop, event_type="entered"
        )
        self.assertTrue(event.notified)
        self.assertTrue(
            NotificationLog.objects.filter(
                student=self.student, channel="sms",
                related_geofence_event=event,
            ).exists()
        )
        self.assertTrue(
            NotificationLog.objects.filter(
                event_type="trip_started", channel="in_app"
            ).exists()
        )
        # SMS actually queued in the existing outbox pipeline
        self.assertEqual(
            SmsLog.objects.filter(source="transport_tracking").count(), 1
        )

    def test_enter_then_exit_creates_both_events_without_duplicates(self):
        inside = {
            "vehicle_id": self.vehicle.id,
            "latitude": -1.292500, "longitude": 36.821900,
        }
        far = {
            "vehicle_id": self.vehicle.id,
            "latitude": -1.25, "longitude": 36.90,
        }
        self._post(inside)
        self._post(inside)   # duplicate inside ping → no second 'entered'
        self._post(far)      # leaving → 'exited'
        self._post(far)      # still outside → nothing new
        types = list(
            GeofenceEvent.objects.filter(vehicle=self.vehicle)
            .order_by("timestamp").values_list("event_type", flat=True)
        )
        self.assertEqual(types, ["entered", "exited"])

    def test_legacy_payload_still_accepted(self):
        resp = self._post({
            "vehicle_id": self.vehicle.id,
            "lat": -1.286389, "lng": 36.817223, "speed": 45.5, "heading": 270.0,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(VehiclePosition.objects.count(), 1)

    def test_vehicle_without_route_skips_trip_and_geofence(self):
        orphan = Vehicle.objects.create(
            school=self.school, registration_number="KDX 001B",
            make="Isuzu", model="Bus",
        )
        resp = self._post({
            "vehicle_id": orphan.id, "latitude": -1.29, "longitude": 36.82,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()["trip_id"])
        self.assertEqual(VehiclePosition.objects.filter(vehicle=orphan).count(), 1)
        self.assertFalse(
            TripSession.objects.filter(vehicle=orphan).exists()
        )

    def test_unknown_vehicle_404(self):
        resp = self._post({"vehicle_id": 99999, "latitude": 0, "longitude": 0})
        self.assertEqual(resp.status_code, 404)

    def test_missing_coordinates_400(self):
        resp = self._post({"vehicle_id": self.vehicle.id})
        self.assertEqual(resp.status_code, 400)

    def test_no_geofence_alerts_for_stops_without_coordinates(self):
        RouteStop.objects.create(route=self.route, stop_name="No GPS", stop_order=2)
        resp = self._post({
            "vehicle_id": self.vehicle.id,
            "latitude": -1.292100, "longitude": 36.821900,
        })
        self.assertEqual(resp.status_code, 200)
        # Only the geo-tagged Gingo stop fires
        self.assertEqual(
            GeofenceEvent.objects.count(), 1
        )


class TrackingFeedTests(TestCase):
    """Live map feed + manual trip control endpoints."""

    def setUp(self):
        self.school = School.objects.create(name="Feed Academy")
        self.user = User.objects.create_user(
            username="feed_admin", email="f@s.test", password="x", role="admin"
        )
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KBB 456C",
            make="Toyota", model="Hiace",
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="Sindo Loop",
            start_location="Sindo", end_location="Sindo",
        )
        self.vehicle.assigned_route = self.route
        self.vehicle.save()
        RouteStop.objects.create(
            route=self.route, stop_name="Gingo", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
        )
        VehicleLocation.objects.create(
            vehicle=self.vehicle, latitude=-1.2925, longitude=36.8219,
            speed_kmh=30, heading=90,
        )
        self.feed_url = "/modules/transport/api/tracking-feed/"

    def test_feed_requires_login(self):
        self.client.logout()
        resp = self.client.get(self.feed_url)
        self.assertEqual(resp.status_code, 302)

    def test_feed_returns_vehicles_routes_and_stops(self):
        resp = self.client.get(self.feed_url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["vehicles"]), 1)
        v = data["vehicles"][0]
        self.assertEqual(v["reg"], "KBB 456C")
        self.assertEqual(v["route"]["name"], "Sindo Loop")
        self.assertEqual(v["stops"][0]["stop_name"], "Gingo")
        self.assertIsNotNone(v["stops"][0]["eta_min"])
        self.assertEqual(data["routes"][0]["stops"][0]["name"], "Gingo")
        self.assertEqual(data["geofence_radius_m"], GEOFENCE_RADIUS_M)

    def test_tenant_isolation(self):
        other = School.objects.create(name="Other Academy")
        other_vehicle = Vehicle.objects.create(
            school=other, registration_number="KZZ 999Z", make="X", model="Y",
        )
        VehicleLocation.objects.create(
            vehicle=other_vehicle, latitude=0.5, longitude=0.5,
        )
        data = self.client.get(self.feed_url).json()
        regs = [v["reg"] for v in data["vehicles"]]
        self.assertIn("KBB 456C", regs)
        self.assertNotIn("KZZ 999Z", regs)

    def test_trip_start_end(self):
        start = self.client.post(
            f"/modules/transport/api/vehicles/{self.vehicle.id}/trip/start/"
        )
        self.assertEqual(start.status_code, 200)
        self.assertTrue(TripSession.objects.filter(
            vehicle=self.vehicle, is_active=True
        ).exists())
        end = self.client.post(
            f"/modules/transport/api/vehicles/{self.vehicle.id}/trip/end/"
        )
        self.assertEqual(end.status_code, 200)
        trip = TripSession.objects.get(vehicle=self.vehicle)
        self.assertFalse(trip.is_active)
        self.assertIsNotNone(trip.ended_at)
        self.assertTrue(NotificationLog.objects.filter(
            event_type="trip_ended"
        ).exists())

    def test_trip_end_without_active_trip(self):
        resp = self.client.post(
            f"/modules/transport/api/vehicles/{self.vehicle.id}/trip/end/"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["ended"])

    def test_dashboard_shows_geofence_feed_and_trip_controls(self):
        resp = self.client.get("/modules/transport/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("id=\"eta-panel\"", body)
        self.assertIn("id=\"geofence-body\"", body)
        self.assertIn("api_tracking_feed", body)
        self.assertIn("tripAction", body)


class GpsEndpointTokenTests(TestCase):
    """With GPS_DEVICE_TOKEN configured the ingest endpoint requires the
    X-Device-Token header; without it the legacy open behaviour remains so
    already-deployed trackers keep working until the token is set."""

    def setUp(self):
        self.url = reverse("module_transport:api_update_location")
        self.payload = {"vehicle_id": 999999, "lat": -1.0, "lng": 36.0}

    def _post(self, token=None):
        headers = {"HTTP_X_DEVICE_TOKEN": token} if token else {}
        return self.client.post(
            self.url, json.dumps(self.payload),
            content_type="application/json", **headers)

    def test_open_when_token_not_configured(self):
        # Legacy behaviour: auth passes, then the unknown vehicle 404s.
        self.assertEqual(self._post().status_code, 404)

    @override_settings(GPS_DEVICE_TOKEN="bus-gps-secret")
    def test_missing_token_rejected(self):
        self.assertEqual(self._post().status_code, 403)

    @override_settings(GPS_DEVICE_TOKEN="bus-gps-secret")
    def test_wrong_token_rejected(self):
        self.assertEqual(self._post(token="nope").status_code, 403)

    @override_settings(GPS_DEVICE_TOKEN="bus-gps-secret")
    def test_correct_token_passes_auth(self):
        # Auth OK → request proceeds to the vehicle lookup (404 = unknown id).
        self.assertEqual(self._post(token="bus-gps-secret").status_code, 404)
