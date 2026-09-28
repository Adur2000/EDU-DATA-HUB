"""Render the student list page and dump the Actions column HTML to a file.

Run from the project root: .venv/bin/python results/scripts/check_actions_column.py
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PROJECT_ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402
django.setup()

from django.test import Client  # noqa: E402
from results.models import Student, User  # noqa: E402

# Use the admin user if present, otherwise any user.
user = User.objects.filter(is_superuser=True).first() or User.objects.first()
client = Client()
if user is not None:
    client.force_login(user)

body = client.get("/school-admin/students/").content.decode()

# Isolate the table actions column region.
idx = body.find('class="adm-actions"')
if idx == -1:
    idx = body.find('adm-actions')
print("=== Rendered student list Actions column ===")
print(body[idx:idx + 1200] if idx != -1 else "NO adm-actions found")
print("\n=== brief stats ===")
print("student count in DB:", Student.objects.count())
print("user:", user.username if user else None, "role:", user.role if user else None, "is_superuser:", user.is_superuser if user else None)
print("html has adm-act:", "adm-act" in body)
print("html has edit_student link:", "edit_student" in body)
print("html has delete_student link:", "delete_student" in body)
