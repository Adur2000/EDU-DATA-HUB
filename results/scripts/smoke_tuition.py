"""Render all Tuition Room pages as a superuser and assert HTTP 200.

Run: .venv/bin/python results/scripts/smoke_tuition.py
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PROJECT_ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402
from results.models import User  # noqa: E402

PAGES = [
    "/tuition/",            # 1 dashboard
    "/tuition/live/",       # 2 live classes
    "/tuition/subjects/",   # 3 subjects
    "/tuition/teachers/",   # 4 teachers
    "/tuition/students/",   # 5 students
    "/tuition/sessions/",   # 6 sessions
    "/tuition/timetable/",  # 7 timetable
    "/tuition/attendance/", # 8 attendance
    "/tuition/assessment/", # 9 assessment
    "/tuition/finance/",    # 10 finance
    "/tuition/admin-room/", # 11 admin room
    "/tuition/analytics/",  # 12 analytics
    # Phase 1 surfaces
    "/tuition/import/",          # Type A import flow
    "/tuition/notifications/",   # unified notification log
    "/tuition/parents/",         # parent portal admin
    "/tuition/students-portal/", # student portal admin
]

admin = User.objects.filter(is_superuser=True).first()
if not admin:
    print("FAIL no superuser found in dev db")
    sys.exit(1)

c = Client()
c.force_login(admin)
failed = 0
for url in PAGES:
    r = c.get(url)
    ok = r.status_code == 200
    print(("PASS " if ok else "FAIL ") + url + " -> HTTP " + str(r.status_code))
    if not ok:
        failed += 1
print("\n%d/%d passed" % (len(PAGES) - failed, len(PAGES)))
sys.exit(1 if failed else 0)
