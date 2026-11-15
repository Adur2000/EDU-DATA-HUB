"""
Module 3: School Transport & Fleet Management — Tests
"""
import json
import os
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from modules.sms.models import SmsLog
from results.models import School, SchoolSubscription, Student

from .models import (
    BoardingRecord,
    Driver,
    FuelRecord,
    GeofenceEvent,
    IncidentReport,
    MaintenanceRecord,
    NotificationLog,
    RouteStop,
    SafetyChecklist,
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
    set and fall back to Leaflet + OpenFreeMap (both keyless) without it
    (never broken, never a watermarked CARTO tile)."""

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
        self.assertIn("tiles.openfreemap.org/styles/", body)    # keyless OpenFreeMap base style
        self.assertNotIn("maps.googleapis.com", body)           # Google script is NOT loaded
        self.assertNotIn("basemaps.cartocdn.com", body)         # CARTO's key-gated CDN is gone
        self.assertIn("Google Maps not connected yet", body)    # key-missing banner is shown

    def test_google_maps_with_key(self):
        # GOOGLE_MAPS_API_KEY configured → Google Maps script loads, no Leaflet, no banner
        with mock.patch.dict(os.environ, {"GOOGLE_MAPS_API_KEY": "AIza-test-key"}, clear=False):
            resp = self.client.get(reverse("module_transport:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("maps.googleapis.com/maps/api/js?key=AIza-test-key", body)
        self.assertNotIn("unpkg.com/leaflet", body)             # Leaflet not loaded when Google is active
        self.assertNotIn("tiles.openfreemap.org", body)         # neither is the OpenFreeMap bootstrap
        self.assertNotIn("Google Maps not connected yet", body)  # banner hidden


class TrackingDashboardTests(TestCase):
    """The full-screen tracking dashboard exists, is gated by the transport
    permission, and no tracking map points at OSM's blocked tile servers
    (tile.openstreetmap.org answers apps with a 403 "osm.wiki/Blocked" page)
    or at CARTO's basemaps CDN (since 25 Sep 2026 it serves HTTP 200
    "API KEY REQUIRED" watermark tiles to unauthenticated clients, which no
    tileerror fallback can detect)."""

    def setUp(self):
        self.school = School.objects.create(name="Track View Academy")
        self.user = User.objects.create_user(username="track_admin", email="tv@s.test",
                                             password="x", role="admin")
        self.user.school = self.school
        self.user.save()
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

    def test_tracking_dashboard_renders(self):
        resp = self.client.get(reverse("module_transport:tracking_dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("unpkg.com/leaflet", body)          # Leaflet, no key needed
        self.assertIn("tiles.openfreemap.org/styles/", body)  # keyless OpenFreeMap style
        self.assertIn("maplibre-gl", body)                # rendered inside Leaflet via MapLibre
        self.assertNotIn("basemaps.cartocdn.com", body)   # no key-gated watermark tiles
        self.assertIn("api/tracking-feed", body)          # polls the shared feed
        # The blocked tile *URL* must never be wired up (comments may mention it).
        self.assertNotIn(".tile.openstreetmap.org/{z}", body)

    def test_tracking_dashboard_requires_login(self):
        self.client.logout()
        resp = self.client.get(reverse("module_transport:tracking_dashboard"))
        self.assertEqual(resp.status_code, 302)  # redirected to the login page

    def test_dashboard_tab_drops_blocked_tiles(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GOOGLE_MAPS_API_KEY", None)
            body = self.client.get(reverse("module_transport:dashboard")).content.decode()
        self.assertNotIn(".tile.openstreetmap.org/{z}", body)
        self.assertIn("tiles.openfreemap.org/styles/", body)   # keyless OpenFreeMap style
        self.assertNotIn("basemaps.cartocdn.com", body)        # no watermark tiles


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

    def test_out_of_range_coordinates_rejected(self):
        # Server-side validation: junk never reaches the Decimal columns.
        school = School.objects.create(name="Validator Academy")
        vehicle = Vehicle.objects.create(
            school=school, registration_number="KVA 901Z", make="T", model="C"
        )
        resp = self.client.post(
            self.url,
            json.dumps({"vehicle_id": vehicle.id, "lat": 91.0, "lng": 36.0}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(VehiclePosition.objects.filter(vehicle=vehicle).exists())


class _DriverFixture(TestCase):
    """Shared setup: a school with a route/vehicle and a linked driver."""

    def setUp(self):
        # The rate limiter is module-level state — isolate it per test.
        from . import views as transport_views
        transport_views._driver_ping_hits.clear()

        self.school = School.objects.create(name="Fleet Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={
                "plan_type": "trial",
                "start_date": date.today(),
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="Umoja Loop",
            start_location="Gate", end_location="Gate",
        )
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KDR 771X",
            make="Toyota", model="Coaster", assigned_route=self.route,
        )
        RouteStop.objects.create(
            route=self.route, stop_name="Corner", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
        )
        self.other_vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KDR 772X",
            make="Isuzu", model="Bus",
        )

        self.driver_user = User.objects.create_user(
            username="driver_one", email="driver@t.test", password="x", role="staff"
        )
        self.driver_user.school = self.school
        self.driver_user.save()
        self.driver = Driver.objects.create(
            school=self.school, user=self.driver_user, name="Mike Otieno",
            license_number="DL-1", license_expiry=date.today() + timedelta(days=300),
            contact="0700000001", assigned_vehicle=self.vehicle, status="active",
        )

        self.staff_user = User.objects.create_user(
            username="plain_staff", email="staff@t.test", password="x", role="staff"
        )
        self.staff_user.school = self.school
        self.staff_user.save()

        self.admin_user = User.objects.create_user(
            username="fleet_admin", email="admin@t.test", password="x", role="admin"
        )
        self.admin_user.school = self.school
        self.admin_user.save()

        self.page_url = reverse("module_transport:driver_tracking")
        self.ping_url = reverse("module_transport:api_driver_location")

    def _ping(self, payload, client=None):
        client = client or self.client
        return client.post(
            self.ping_url, json.dumps(payload), content_type="application/json"
        )

    def _start_trip(self, vehicle=None, client=None):
        client = client or self.client
        vehicle = vehicle or self.vehicle
        return client.post(
            reverse("module_transport:api_trip_start", kwargs={"pk": vehicle.id})
        )


class DriverTrackingAccessTests(_DriverFixture):
    """Driver Tracking Mode is reachable only by linked, active drivers."""

    def test_active_driver_can_open_page(self):
        self.client.force_login(self.driver_user)
        resp = self.client.get(self.page_url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("KDR 771X", body)
        self.assertIn("Mike Otieno", body)
        self.assertIn("Umoja Loop", body)
        self.assertIn("Start Trip", body)

    def test_unauthorized_user_cannot_open_page(self):
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(self.page_url).status_code, 403)

    def test_admin_without_driver_profile_cannot_open_page(self):
        # No admin bypass: the page reports real positions, so it stays
        # limited to accounts with an assigned Driver record.
        self.client.force_login(self.admin_user)
        self.assertEqual(self.client.get(self.page_url).status_code, 403)

    def test_anonymous_redirected_to_login(self):
        self.assertEqual(self.client.get(self.page_url).status_code, 302)

    def test_inactive_driver_profile_is_denied(self):
        self.driver.status = "inactive"
        self.driver.save()
        self.client.force_login(self.driver_user)
        self.assertEqual(self.client.get(self.page_url).status_code, 403)

    def test_dashboard_shows_driver_entry_point(self):
        self.client.force_login(self.driver_user)
        # The dashboard itself stays permission-gated; the driver entry
        # point is exposed through the portal sidebar instead.
        from results.portal import portal_nav
        labels = [i["label"] for i in portal_nav("staff", self.driver_user) if i]
        self.assertIn("Track My Bus", labels)

    def test_staff_without_driver_profile_has_no_entry_point(self):
        from results.portal import portal_nav
        labels = [i["label"] for i in portal_nav("staff", self.staff_user) if i]
        self.assertNotIn("Track My Bus", labels)

    def test_driver_can_complete_pre_trip_checklist(self):
        # Reuses the existing SafetyChecklist workflow, then returns to the
        # driver's own page instead of the admin dashboard.
        self.client.force_login(self.driver_user)
        resp = self.client.post(reverse("module_transport:safety_add"), {
            "vehicle_id": self.vehicle.id,
            "driver_id": self.driver.id,
            "tires_ok": "on", "brakes_ok": "on", "lights_ok": "on",
            "horn_ok": "on", "mirrors_ok": "on", "fuel_level_ok": "on",
            "fire_extinguisher_ok": "on", "first_aid_ok": "on",
            "next": self.page_url,
        })
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, self.page_url)
        body = self.client.get(self.page_url).content.decode()
        self.assertIn("8/8 checks", body)
        self.assertIn("Pre-trip check", body)

    def test_checklist_next_must_be_a_local_path(self):
        self.client.force_login(self.driver_user)
        resp = self.client.post(reverse("module_transport:safety_add"), {
            "vehicle_id": self.vehicle.id,
            "tires_ok": "on",
            "next": "https://evil.example/steal",
        })
        self.assertEqual(resp.url, reverse("module_transport:dashboard"))


class DriverLocationEndpointTests(_DriverFixture):
    """The driver ping endpoint: driver-authenticated, vehicle-locked,
    validated, rate-limited and trip-gated."""

    def test_non_driver_cannot_post(self):
        self.client.force_login(self.staff_user)
        resp = self._ping({"lat": -1.2925, "lng": 36.8219})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(VehiclePosition.objects.count(), 0)

    def test_requires_active_trip(self):
        self.client.force_login(self.driver_user)
        resp = self._ping({"lat": -1.2925, "lng": 36.8219})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(VehiclePosition.objects.count(), 0)

    def test_driver_ping_updates_position_and_history(self):
        self.client.force_login(self.driver_user)
        self.assertEqual(self._start_trip().status_code, 200)
        resp = self._ping({
            "lat": -1.292500, "lng": 36.821900,
            "speed_kmh": 28.5, "heading": 180.0,
            "timestamp": timezone.now().isoformat(),
        })
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["duplicate"])
        self.assertEqual(VehiclePosition.objects.filter(vehicle=self.vehicle).count(), 1)
        loc = VehicleLocation.objects.get(vehicle=self.vehicle)
        self.assertAlmostEqual(float(loc.latitude), -1.2925, places=5)
        # Live feed picks the accepted position up for authorized users
        self.client.force_login(self.admin_user)
        feed = self.client.get(reverse("module_transport:api_tracking_feed")).json()
        mine = [v for v in feed["vehicles"] if v["id"] == self.vehicle.id][0]
        self.assertTrue(mine["has_location"])
        self.assertEqual(mine["gps_status"], "fresh")
        self.assertEqual(mine["driver"], "Mike Otieno")

    def test_client_cannot_choose_another_vehicle(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        resp = self._ping({"vehicle_id": self.other_vehicle.id,
                           "lat": -1.2925, "lng": 36.8219})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(VehicleLocation.objects.filter(vehicle=self.other_vehicle).exists())

    def test_driver_cannot_track_another_schools_vehicle(self):
        other_school = School.objects.create(name="Rival Academy")
        rival = Vehicle.objects.create(
            school=other_school, registration_number="KZZ 999Z",
            make="X", model="Y",
        )
        self.client.force_login(self.driver_user)
        resp = self._ping({"vehicle_id": rival.id, "lat": -1.0, "lng": 36.0})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(VehicleLocation.objects.filter(vehicle=rival).exists())

    def test_missing_coordinates_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        self.assertEqual(self._ping({}).status_code, 400)

    def test_invalid_latitude_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        resp = self._ping({"lat": 123.0, "lng": 36.0})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(VehiclePosition.objects.count(), 0)

    def test_implausible_null_island_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        self.assertEqual(self._ping({"lat": 0, "lng": 0}).status_code, 400)

    def test_invalid_speed_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        self.assertEqual(
            self._ping({"lat": -1.29, "lng": 36.82, "speed_kmh": -5}).status_code,
            400,
        )
        self.assertEqual(
            self._ping({"lat": -1.29, "lng": 36.82, "speed_kmh": 999}).status_code,
            400,
        )

    def test_future_timestamp_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        resp = self._ping({
            "lat": -1.29, "lng": 36.82,
            "timestamp": (timezone.now() + timedelta(hours=3)).isoformat(),
        })
        self.assertEqual(resp.status_code, 400)

    def test_garbage_timestamp_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        resp = self._ping({"lat": -1.29, "lng": 36.82,
                           "timestamp": "not-a-date"})
        self.assertEqual(resp.status_code, 400)

    def test_duplicate_ping_is_not_stored_twice(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        payload = {"lat": -1.292500, "lng": 36.821900}
        first = self._ping(payload)
        second = self._ping(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(first.json()["duplicate"])
        self.assertTrue(second.json()["duplicate"])
        self.assertEqual(VehiclePosition.objects.count(), 1)

    def test_repeated_requests_are_rate_limited(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        codes = []
        for _ in range(26):
            codes.append(self._ping({"lat": -1.2925, "lng": 36.8219}).status_code)
        self.assertIn(429, codes)
        self.assertEqual(codes.count(429), 2)  # 24 allowed, 2 blocked

    def test_csrf_is_required(self):
        # Same payload as a normal ping: without the CSRF token the request
        # never reaches the view (403 CSRF failure). If the endpoint were
        # csrf_exempt like the device one, this would instead be 409.
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.driver_user)
        resp = csrf_client.post(
            self.ping_url, json.dumps({"lat": -1.2925, "lng": 36.8219}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(VehiclePosition.objects.count(), 0)

    def test_trip_controls_are_vehicle_scoped_for_drivers(self):
        self.client.force_login(self.driver_user)
        own = self._start_trip()
        self.assertEqual(own.status_code, 200)
        other = self._start_trip(vehicle=self.other_vehicle)
        self.assertEqual(other.status_code, 403)
        end_other = self.client.post(
            reverse("module_transport:api_trip_end", kwargs={"pk": self.other_vehicle.id})
        )
        self.assertEqual(end_other.status_code, 403)
        # Ending their own trip works and closes the session
        end_own = self.client.post(
            reverse("module_transport:api_trip_end", kwargs={"pk": self.vehicle.id})
        )
        self.assertEqual(end_own.status_code, 200)
        self.assertTrue(end_own.json()["ended"])
        self.assertFalse(TripSession.objects.filter(vehicle=self.vehicle, is_active=True).exists())

    def test_pings_after_trip_end_are_rejected(self):
        self.client.force_login(self.driver_user)
        self._start_trip()
        self.client.post(
            reverse("module_transport:api_trip_end", kwargs={"pk": self.vehicle.id})
        )
        resp = self._ping({"lat": -1.2925, "lng": 36.8219})
        self.assertEqual(resp.status_code, 409)


class TrackingFreshnessTests(TestCase):
    """GPS freshness labelling + feed rows for vehicles with no position."""

    def setUp(self):
        self.school = School.objects.create(name="Fresh Academy")
        self.user = User.objects.create_user(
            username="fresh_admin", email="f2@s.test", password="x", role="admin"
        )
        self.user.school = self.school
        self.user.save()
        self.client.force_login(self.user)
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KFR 111A",
            make="Toyota", model="Coaster",
        )
        self.ghost = Vehicle.objects.create(
            school=self.school, registration_number="KGH 222B",
            make="Isuzu", model="Bus",
        )
        self.feed_url = reverse("module_transport:api_tracking_feed")

    def _set_age(self, seconds):
        VehicleLocation.objects.update_or_create(
            vehicle=self.vehicle,
            defaults={"latitude": -1.29, "longitude": 36.82,
                      "timestamp": timezone.now() - timedelta(seconds=seconds)},
        )

    def _status(self):
        data = self.client.get(self.feed_url).json()
        return [v for v in data["vehicles"] if v["id"] == self.vehicle.id][0]["gps_status"]

    def test_fresh_within_threshold(self):
        self._set_age(5)
        self.assertEqual(self._status(), "fresh")

    def test_stale_past_fresh_window(self):
        self._set_age(60)
        self.assertEqual(self._status(), "stale")

    def test_offline_after_minutes(self):
        self._set_age(900)
        self.assertEqual(self._status(), "offline")

    def test_vehicle_without_position_still_reported(self):
        data = self.client.get(self.feed_url).json()
        ghost = [v for v in data["vehicles"] if v["id"] == self.ghost.id][0]
        self.assertFalse(ghost["has_location"])
        self.assertIsNone(ghost["lat"])
        self.assertIsNone(ghost["lng"])
        self.assertEqual(ghost["gps_status"], "no_signal")

    def test_stale_position_has_no_eta(self):
        route = TransportRoute.objects.create(
            school=self.school, route_name="Late Loop",
            start_location="A", end_location="B",
        )
        self.vehicle.assigned_route = route
        self.vehicle.save()
        RouteStop.objects.create(
            route=route, stop_name="Corner", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
        )
        self._set_age(600)
        data = self.client.get(self.feed_url).json()
        mine = [v for v in data["vehicles"] if v["id"] == self.vehicle.id][0]
        self.assertEqual(mine["gps_status"], "offline")
        self.assertIsNone(mine["eta_min"])
        self.assertIsNone(mine["stops"][0]["eta_min"])


class ParentTrackingTests(TestCase):
    """Parents get a dedicated read-only page, scoped to their own children."""

    def setUp(self):
        self.school = School.objects.create(name="Parent Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={
                "plan_type": "trial",
                "start_date": date.today(),
                "end_date": date.today() + timedelta(days=30),
                "is_active": True,
            },
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="Home Loop",
            start_location="Home", end_location="School",
        )
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KPA 333C",
            make="Toyota", model="Coaster", assigned_route=self.route,
        )
        self.stop = RouteStop.objects.create(
            route=self.route, stop_name="Stage", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
        )
        self.child = Student.objects.create(
            school=self.school, student_id="P001", name="Amina Wasike",
            gender="F", parent_phone="+254700111333",
        )
        StudentBusAssignment.objects.create(
            school=self.school, student=self.child, vehicle=self.vehicle,
            route=self.route, stop=self.stop,
        )

        from results.portal import provision_parent_account
        self.parent = provision_parent_account(self.child)
        self.parent.must_change_password = False
        self.parent.save()

        self.url = reverse("module_transport:parent_tracking")
        self.feed_url = reverse("module_transport:api_tracking_feed")

    def test_parent_can_see_child_transport(self):
        self.client.force_login(self.parent)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("KPA 333C", body)
        self.assertIn("Amina Wasike", body)
        self.assertIn("Home Loop", body)
        self.assertIn("Stage", body)

    def test_parent_map_uses_keyless_tiles(self):
        # The parent map must load OpenFreeMap (no API key) and never CARTO's
        # key-gated CDN, which now serves watermark tiles to anonymous clients.
        self.client.force_login(self.parent)
        body = self.client.get(self.url).content.decode()
        self.assertIn("unpkg.com/leaflet", body)
        self.assertIn("tiles.openfreemap.org/styles/", body)
        self.assertNotIn("basemaps.cartocdn.com", body)
        self.assertNotIn(".tile.openstreetmap.org/{z}", body)

    def test_parent_feed_is_scoped_to_their_child(self):
        other_school = School.objects.create(name="Elsewhere Academy")
        other_vehicle = Vehicle.objects.create(
            school=other_school, registration_number="KOZ 444D",
            make="X", model="Y",
        )
        VehicleLocation.objects.create(
            vehicle=other_vehicle, latitude=-1.0, longitude=36.0
        )
        VehicleLocation.objects.create(
            vehicle=self.vehicle, latitude=-1.2925, longitude=36.8219
        )
        self.client.force_login(self.parent)
        regs = [v["reg"] for v in self.client.get(self.feed_url).json()["vehicles"]]
        self.assertEqual(regs, ["KPA 333C"])

    def test_anonymous_cannot_access_tracking(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.get(self.feed_url).status_code, 302)

    def test_parent_cannot_reach_admin_dashboard(self):
        # The read-only page must not hand out administrative access.
        self.client.force_login(self.parent)
        resp = self.client.get(reverse("module_transport:dashboard"))
        self.assertNotEqual(resp.status_code, 200)

    def test_non_parent_is_redirected_away(self):
        admin = User.objects.create_user(
            username="padmin", email="pa@s.test", password="x", role="admin"
        )
        admin.school = self.school
        admin.save()
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_unlinked_parent_sees_empty_state(self):
        stranger = User.objects.create_user(
            username="lonely_parent", email="lp@s.test",
            password="x", role="parent",
        )
        stranger.school = self.school
        stranger.save()
        self.client.force_login(stranger)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("KPA 333C", resp.content.decode())


class VehicleRouteAssignmentTests(TestCase):
    """Assigning a route from the vehicle form is what makes live tracking work."""

    def setUp(self):
        self.school = School.objects.create(name="Route Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "trial", "start_date": date.today(),
                      "end_date": date.today() + timedelta(days=30),
                      "is_active": True},
        )
        self.admin = User.objects.create_user(
            username="route_admin", email="route@s.test", password="x",
            role="admin", school=self.school,
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="West Route",
            start_location="School", end_location="Westlands",
        )
        self.client.force_login(self.admin)

    def test_add_vehicle_can_assign_route(self):
        response = self.client.post(reverse("module_transport:vehicle_add"), {
            "registration_number": "KRT 111A", "make": "Toyota",
            "model": "Coaster", "capacity": "30", "status": "active",
            "assigned_route": str(self.route.id),
        })
        self.assertEqual(response.status_code, 302)
        vehicle = Vehicle.objects.get(registration_number="KRT 111A")
        self.assertEqual(vehicle.assigned_route, self.route)

    def test_edit_vehicle_can_change_or_clear_route(self):
        vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KRT 222B",
            make="Toyota", model="Coaster", assigned_route=self.route,
        )
        self.client.post(reverse("module_transport:vehicle_edit", args=[vehicle.id]), {
            "registration_number": vehicle.registration_number,
            "make": vehicle.make, "model": vehicle.model,
            "capacity": "30", "assigned_route": "",
        })
        vehicle.refresh_from_db()
        self.assertIsNone(vehicle.assigned_route)


class ApproximateTrackingTests(TestCase):
    """Schedule-based tracking works without any GPS device."""

    def setUp(self):
        self.school = School.objects.create(name="Schedule Academy")
        SchoolSubscription.objects.update_or_create(
            school=self.school,
            defaults={"plan_type": "trial", "start_date": date.today(),
                      "end_date": date.today() + timedelta(days=30),
                      "is_active": True},
        )
        self.route = TransportRoute.objects.create(
            school=self.school, route_name="Morning Loop",
            start_location="School", end_location="Home",
            distance_km="8.0", estimated_time_minutes=40,
        )
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KSC 101A",
            make="Toyota", model="Coaster", assigned_route=self.route,
        )
        self.first = RouteStop.objects.create(
            route=self.route, stop_name="First Stop", stop_order=1,
            latitude=-1.292100, longitude=36.821900,
            morning_pickup="07:00", evening_dropoff="16:30",
        )
        self.second = RouteStop.objects.create(
            route=self.route, stop_name="Second Stop", stop_order=2,
            latitude=-1.300000, longitude=36.830000,
            morning_pickup="07:20", evening_dropoff="16:50",
        )

    def test_snapshot_interpolates_position_and_eta_without_gps(self):
        from datetime import datetime

        from .tracking import approximate_route_snapshot

        now = timezone.make_aware(datetime(2026, 11, 13, 7, 10))
        snapshot = approximate_route_snapshot(self.route, vehicle=self.vehicle, now=now)
        self.assertTrue(snapshot["approximate"])
        self.assertEqual(snapshot["state"], "en_route")
        self.assertEqual(snapshot["next_stop"]["name"], "Second Stop")
        self.assertEqual(snapshot["eta_min"], 10)
        self.assertEqual(snapshot["eta_time"], "07:20")
        self.assertIsNotNone(snapshot["marker"])
        self.assertGreater(snapshot["progress_pct"], 0)

    def test_snapshot_before_first_stop_shows_scheduled(self):
        from datetime import datetime

        from .tracking import approximate_route_snapshot

        now = timezone.make_aware(datetime(2026, 11, 13, 6, 40))
        snapshot = approximate_route_snapshot(self.route, vehicle=self.vehicle, now=now)
        self.assertEqual(snapshot["state"], "scheduled")
        self.assertEqual(snapshot["next_stop"]["name"], "First Stop")
        self.assertEqual(snapshot["eta_min"], 20)

    def test_parent_and_student_see_schedule_tracker(self):
        student = Student.objects.create(
            school=self.school, student_id="S001", name="Schedule Learner",
            gender="F", parent_phone="+254700111444",
        )
        StudentBusAssignment.objects.create(
            school=self.school, student=student, vehicle=self.vehicle,
            route=self.route, stop=self.second,
        )

        from results.portal import provision_parent_account
        parent = provision_parent_account(student)
        parent.must_change_password = False
        parent.save()
        self.client.force_login(parent)
        response = self.client.get(reverse("module_transport:approximate_tracking"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Approximate Bus Tracker", body)
        self.assertIn("Morning Loop", body)
        self.assertIn("Schedule Learner", body)

        student_user = User.objects.create_user(
            username="schedule_student", email="student@s.test", password="x",
            role="student", school=self.school,
        )
        student.user = student_user
        student.save(update_fields=["user"])
        self.client.force_login(student_user)
        response = self.client.get(reverse("module_transport:approximate_tracking"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Morning Loop", response.content.decode())

    def test_teacher_sees_school_routes(self):
        teacher = User.objects.create_user(
            username="schedule_teacher", email="teacher@s.test", password="x",
            role="teacher", school=self.school,
        )
        self.client.force_login(teacher)
        response = self.client.get(reverse("module_transport:approximate_tracking"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("Morning Loop", response.content.decode())


class PositionRetentionTests(TestCase):
    """The documented retention command prunes only old GPS history."""

    def setUp(self):
        self.school = School.objects.create(name="Archive Academy")
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="KAR 555E",
            make="Toyota", model="Coaster",
        )
        self.old = VehiclePosition.objects.create(
            vehicle=self.vehicle, latitude=-1.2, longitude=36.2
        )
        self.recent = VehiclePosition.objects.create(
            vehicle=self.vehicle, latitude=-1.3, longitude=36.3
        )
        VehiclePosition.objects.filter(pk=self.old.pk).update(
            timestamp=timezone.now() - timedelta(days=120)
        )

    def test_prune_removes_only_expired_rows(self):
        call_command("prune_vehicle_positions", "--days", "90")
        self.assertFalse(VehiclePosition.objects.filter(pk=self.old.pk).exists())
        self.assertTrue(VehiclePosition.objects.filter(pk=self.recent.pk).exists())

    def test_dry_run_deletes_nothing(self):
        call_command("prune_vehicle_positions", "--days", "90", "--dry-run")
        self.assertEqual(VehiclePosition.objects.count(), 2)


class DriverLoginLinkTests(_DriverFixture):
    """Driver Tracking Mode authenticates through ``Driver.user``: with no
    linked login the driver page 403s and no GPS ever arrives, so every
    vehicle stays at "No signal". The transport dashboard must expose the
    link and the server must guard it (school isolation, one login per
    driver)."""

    def _payload(self, **extra):
        data = {
            "name": "Jane Wanjiku",
            "license_number": "DL-9",
            "license_expiry": str(date.today() + timedelta(days=200)),
            "contact": "0700000009",
            "emergency_contact": "",
            "assigned_vehicle": "",
            "status": "active",
            "notes": "",
            "user": "",
        }
        data.update(extra)
        return data

    def test_dashboard_offers_login_link(self):
        pupil = User.objects.create_user(username="kid_pupil", password="x", role="student")
        pupil.school = self.school
        pupil.save()
        guardian = User.objects.create_user(username="kid_parent", password="x", role="parent")
        guardian.school = self.school
        guardian.save()
        self.client.force_login(self.admin_user)
        resp = self.client.get(reverse("module_transport:dashboard"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("<th>Login</th>", body)            # new table column
        self.assertIn('name="user"', body)              # login select in the forms
        self.assertIn("driver_one", body)               # the linked account is shown
        self.assertIn("Without a linked login", body)   # explains the consequence
        # Portal accounts must never be offered as a bus GPS source.
        self.assertNotIn("kid_pupil", body)
        self.assertNotIn("kid_parent", body)

    def test_add_driver_links_login(self):
        self.client.force_login(self.admin_user)
        url = reverse("module_transport:driver_add")
        resp = self.client.post(url, self._payload(user=str(self.staff_user.id)))
        self.assertEqual(resp.status_code, 302)
        driver = Driver.objects.get(name="Jane Wanjiku")
        self.assertEqual(driver.user_id, self.staff_user.id)
        # A second driver may not steal the same login.
        resp = self.client.post(
            url, self._payload(name="John Doe", user=str(self.staff_user.id))
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIsNone(Driver.objects.get(name="John Doe").user_id)

    def test_add_driver_rejects_foreign_school_login(self):
        foreign_school = School.objects.create(name="Rival Academy")
        stranger = User.objects.create_user(
            username="foreign_driver", password="x", role="staff"
        )
        stranger.school = foreign_school
        stranger.save()
        self.client.force_login(self.admin_user)
        self.client.post(
            reverse("module_transport:driver_add"),
            self._payload(user=str(stranger.id)),
        )
        driver = Driver.objects.get(name="Jane Wanjiku")
        self.assertIsNone(driver.user_id)  # never linked across schools

    def test_student_account_cannot_be_linked(self):
        pupil = User.objects.create_user(username="kid_pupil", password="x", role="student")
        pupil.school = self.school
        pupil.save()
        self.client.force_login(self.admin_user)
        self.client.post(
            reverse("module_transport:driver_add"),
            self._payload(user=str(pupil.id)),
        )
        self.assertIsNone(Driver.objects.get(name="Jane Wanjiku").user_id)

    def test_driver_without_login_cannot_send_gps(self):
        self.driver.user = None
        self.driver.save()
        self.client.force_login(self.driver_user)
        resp = self._ping({"vehicle_id": self.vehicle.id, "lat": -1.29, "lng": 36.82})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(VehiclePosition.objects.filter(vehicle=self.vehicle).exists())


class TransportTenantMutationTests(TestCase):
    """Guessed ids from another school must not read or mutate transport rows."""

    def setUp(self):
        self.school = School.objects.create(name="Scope Academy")
        self.other = School.objects.create(name="Foreign Fleet School")
        self.user = User.objects.create_user(
            username="scope_admin", email="scope@s.test", password="x", role="admin")
        self.user.school = self.school
        self.user.save()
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

        self.student = Student.objects.create(
            school=self.school, name="Own Child", student_id="TRN-001")
        self.foreign_student = Student.objects.create(
            school=self.other, name="Foreign Child", student_id="TRN-999")
        self.vehicle = Vehicle.objects.create(
            school=self.school, registration_number="OWN 001A",
            make="Toyota", model="Hiace")
        self.foreign_vehicle = Vehicle.objects.create(
            school=self.other, registration_number="OTH 999Z",
            make="Isuzu", model="Bus")
        self.route = TransportRoute.objects.create(
            school=self.other, route_name="Foreign Route",
            start_location="A", end_location="B")
        self.stop = RouteStop.objects.create(
            route=self.route, stop_name="Foreign Stop", stop_order=1)
        self.assignment = StudentBusAssignment.objects.create(
            school=self.other, student=self.foreign_student,
            vehicle=self.foreign_vehicle, route=self.route, stop=self.stop)
        self.maintenance = MaintenanceRecord.objects.create(
            vehicle=self.foreign_vehicle, maintenance_type="service",
            date=date.today(), cost=100)
        self.incident = IncidentReport.objects.create(
            vehicle=self.foreign_vehicle, date=date.today(),
            incident_type="accident", description="Foreign incident")

    def test_foreign_object_actions_return_404(self):
        cases = [
            ("stop_delete", self.stop.pk),
            ("assignment_delete", self.assignment.pk),
            ("assignment_qr", self.assignment.pk),
            ("maintenance_complete", self.maintenance.pk),
            ("incident_resolve", self.incident.pk),
        ]
        for name, pk in cases:
            resp = self.client.post(reverse(f"module_transport:{name}", args=[pk]))
            self.assertEqual(resp.status_code, 404, name)

        self.assertTrue(RouteStop.objects.filter(pk=self.stop.pk).exists())
        self.assertTrue(
            StudentBusAssignment.objects.get(pk=self.assignment.pk).is_active)
        self.assertEqual(
            MaintenanceRecord.objects.get(pk=self.maintenance.pk).status,
            "scheduled")
        self.assertEqual(
            IncidentReport.objects.get(pk=self.incident.pk).status, "open")

    def test_foreign_ids_cannot_create_records(self):
        self.client.post(
            reverse("module_transport:assignment_add"),
            {"student_id": self.foreign_student.pk,
             "vehicle_id": self.foreign_vehicle.pk})
        self.assertEqual(StudentBusAssignment.objects.count(), 1)

        self.client.post(
            reverse("module_transport:boarding_add"),
            {"student_id": self.foreign_student.pk,
             "vehicle_id": self.foreign_vehicle.pk})
        self.assertFalse(BoardingRecord.objects.exists())

        self.client.post(
            reverse("module_transport:maintenance_add"),
            {"vehicle_id": self.foreign_vehicle.pk,
             "maintenance_type": "service", "date": date.today().isoformat()})
        self.assertEqual(MaintenanceRecord.objects.count(), 1)

        self.client.post(
            reverse("module_transport:fuel_add"),
            {"vehicle_id": self.foreign_vehicle.pk,
             "amount_liters": "10", "cost_per_liter": "100"})
        self.assertFalse(FuelRecord.objects.exists())

        self.client.post(
            reverse("module_transport:safety_add"),
            {"vehicle_id": self.foreign_vehicle.pk})
        self.assertFalse(SafetyChecklist.objects.exists())

        self.client.post(
            reverse("module_transport:incident_add"),
            {"vehicle_id": self.foreign_vehicle.pk,
             "incident_type": "accident", "description": "Injected"})
        self.assertEqual(IncidentReport.objects.count(), 1)
