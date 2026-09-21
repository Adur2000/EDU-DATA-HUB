"""Live verification: render every page touched by this change and assert the
new elements (Help Reachout form, help tabs, back buttons) are present, and
that removed ones (dashboard report-card filter) are gone.

Run with:  uv run python scripts/verify_help_ui.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import School, User  # noqa: E402

school = School.objects.first()

ceo = User.objects.filter(is_superuser=True).first()
if ceo is None:
    ceo = User.objects.create_superuser(username="verify_ceo", email="v@x.test", password="x")

admin = User.objects.filter(role="admin", school=school).first()
if admin is None:
    admin = User.objects.create_user(username="verify_admin", password="x", role="admin")
    admin.school = school
    admin.save()

cc = Client()
cc.force_login(ceo)
ca = Client()
ca.force_login(admin)

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


# ---- Control Tower: Help Reachout section in System Settings ---------------
body = cc.get(reverse("settings")).content.decode()
check("settings: Help Reachout section", "Help Reachout Settings" in body)
check("settings: save endpoint", reverse("save_help_reachout") in body)
check("settings: three groups", all(w in body for w in ("Company Info", "Contact Channels", "Social Media")))
check("settings: back button", "← Back" in body)

# ---- Control Tower pages: back buttons present, dashboard exempt -----------
for name in ("ceo_school_control", "schools", "finance", "reports", "activity_log"):
    body = cc.get(reverse(name)).content.decode()
    check(f"{name}: back button", "← Back" in body)
body = cc.get(reverse("ceo_dashboard")).content.decode()
check("ceo_dashboard: no back button (exempt)", "edu-back" not in body)

# ---- School side: two-tab Help & Documentation -----------------------------
body = ca.get(reverse("module_documentation:help_home")).content.decode()
check("help_home: Help tab", 'id="tab-btn-help"' in body)
check("help_home: Documentation tab", 'id="tab-btn-docs"' in body)
check("help_home: localStorage persistence", "localStorage" in body)
check("help_home: back + home", "← Back" in body and "🏠 Home" in body)

# ---- School Admin dashboard: report-card filter strip removed --------------
body = ca.get(reverse("school_admin_dashboard")).content.decode()
check("dashboard: no analytics_class_id filter", "analytics_class_id" not in body)
check("dashboard: no Report Cards link", "tab=reportcards" not in body)
check("dashboard: charts still present", "subjectChart" in body)

# ---- Base-shell pages: back next to Home ----------------------------------
body = ca.get(reverse("help_support")).content.decode()
check("help_support: back next to Home", "← Back" in body and "🏠 Home" in body)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
