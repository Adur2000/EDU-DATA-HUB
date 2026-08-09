"""
Module 3: School Transport & Fleet Management — Tests
"""
import os
from datetime import date, timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from results.models import School, SchoolSubscription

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
