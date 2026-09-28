"""Verify the school-admin Calendar page renders without the sports tab bar.

Run: .venv/bin/python scripts/verify_calendar_standalone.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402

from results.models import User  # noqa: E402


def main() -> int:
    admin = User.objects.filter(is_superuser=True).first()
    if admin is None:
        print("No superuser in DB — skipping verification")
        return 0

    c = Client()
    c.force_login(admin)
    failures = 0

    # 1) Calendar page: no module tab bar, calendar + Add event still present
    r = c.get("/modules/sports/events/")
    body = r.content.decode()
    checks = [
        ("events page 200", r.status_code == 200),
        ("Add event button present", "Add event" in body),
        ("calendar card present", "School events calendar" in body),
        ("sports tab bar hidden on calendar", "<nav class=\"sport-nav\">" not in body),
    ]

    # 2) Other sports pages keep the tab bar
    r2 = c.get("/modules/sports/")
    body2 = r2.content.decode()
    checks += [
        ("sports dashboard 200", r2.status_code == 200),
        ("tab bar still on sports dashboard", "<nav class=\"sport-nav\">" in body2),
    ]

    for label, ok in checks:
        print(("PASS  " if ok else "FAIL  ") + label)
        failures += 0 if ok else 1
    return failures


if __name__ in ("__main__", "__script__"):
    sys.exit(main())
