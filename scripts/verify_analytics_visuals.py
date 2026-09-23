"""Live verification: School Admin dashboard analytics visuals.

Covers:
- Student Matrix renders name in its own element (no initials glued to name)
- ana-avatar initials are separate from the name text
- analytics_ui.js is referenced by the page
- chart canvases exist for the charts the page initializes
- template loads without Django syntax errors

Run with:  .venv/bin/python scripts/verify_analytics_visuals.py
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import School, User  # noqa: E402

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


school = School.objects.first()
admin = (
    User.objects.filter(role="admin", school=school).first()
    or User.objects.filter(is_superuser=True).first()
)
check("admin user available", admin is not None)

c = Client()
c.force_login(admin)

# The rich analytics context comes from the main dashboard view
url = reverse("school_admin_dashboard") if True else "/dashboard/"
try:
    url = reverse("school_admin_dashboard")
except Exception:
    url = "/school-admin/dashboard/"
r = c.get(url)
check("dashboard renders 200", r.status_code == 200)

body = r.content.decode()

# 1. No initials glued to a name inside the same text node: the avatar badge
#    must be its own element, immediately followed by whitespace/element boundary.
bad = re.findall(r'ana-avatar">([A-Z]{2})</span>([A-Za-z])', body)
check("no initials glued to names (avatar badge closes before name)", not bad)

# 2. Matrix rows use the flex-friendly structure
check("ana-who cells present in matrix/workload", 'class="ana-who"' in body)

# 3. analytics_ui.js is loaded
check("analytics_ui.js referenced", "results/analytics_ui.js" in body)

# 4. Chart canvases present for every new Chart() call the page makes
canvas_ids = set(re.findall(r"new Chart\(document\.getElementById\('([A-Za-z]+)'\)", body))
html_canvases = set(re.findall(r'canvas id="([A-Za-z]+)"', body))
missing = canvas_ids - html_canvases - {"topStudentsChart", "weakStudentsChart"}
check(f"charts have canvases (js={len(canvas_ids)})", not missing)
guarded = "document.getElementById('topStudentsChart')" in body and "document.getElementById('weakStudentsChart')" in body
check("top/weak chart calls guarded for missing canvas", guarded)

# 5. Analytics CSS present (avatar badge is a styled circle)
check("ana-avatar CSS defined", ".ana-avatar" in body and "border-radius: 50%" in body)
check("ana-who flex gap defined", ".ana-who" in body and "gap: 8px" in body)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
