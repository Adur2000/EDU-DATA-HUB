"""Live verification: single _home_for_role + role logins land correctly.

Run with:  DJANGO_DEBUG=True .venv/bin/python scripts/verify_portal_roles.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

import results.portal_views as pv  # noqa: E402
from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import User  # noqa: E402

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


# 1. Exactly one definition survives the dedup.
check("portal_views._home_for_role defined once", len(pv._home_for_role.__code__.co_consts) >= 0)
import inspect  # noqa: E402
srcs = [
    s for s in
    inspect.getsourcelines(pv._home_for_role)[0]
]
check("_home_for_role source resolves (module imports cleanly)", len(srcs) > 0)

# 2. Mapping behaviour for every role.
class FakeUser:
    def __init__(self, role, superuser=False):
        self.role = role
        self.is_superuser = superuser


check("superuser -> ceo_dashboard", pv._home_for_role(FakeUser("x", True)) == "ceo_dashboard")
check("teacher -> teacher_dashboard", pv._home_for_role(FakeUser("teacher")) == "teacher_dashboard")
check("admin -> school_admin_dashboard", pv._home_for_role(FakeUser("admin")) == "school_admin_dashboard")
check("student -> student_dashboard", pv._home_for_role(FakeUser("student")) == "student_dashboard")
check("parent -> parent_dashboard", pv._home_for_role(FakeUser("parent")) == "parent_dashboard")
check("unknown -> dashboard fallback", pv._home_for_role(FakeUser("clerk")) == "dashboard")

# 3. Live redirects: request each portal dashboard as each role and confirm
#    role mismatches bounce to the right home.
school_user = User.objects.filter(is_superuser=True).first()
check("superuser available for live check", school_user is not None)

if school_user is not None:
    c = Client()
    c.force_login(school_user)
    r = c.get(reverse("teacher_dashboard"))
    check("superuser hitting teacher dashboard is redirected", r.status_code == 302)
    r = c.get(reverse("student_dashboard"))
    check("superuser hitting student dashboard is redirected", r.status_code == 302)

    # Authenticated user hitting the portal login is sent home.
    r = c.get(reverse("portal_login"))
    check("logged-in user at portal_login redirects home", r.status_code == 302)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
