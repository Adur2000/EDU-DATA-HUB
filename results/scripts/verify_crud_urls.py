"""Smoke-check student CRUD URLs + templates.

Run with: .venv/bin/python results/scripts/verify_crud_urls.py
"""
import os
import sys

# Project root (parent of results/ and srms/).
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PROJECT_ROOT)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402
from results.models import Student, User  # noqa: E402

admin = User.objects.filter(is_superuser=True).first() or User.objects.first()
client = Client()
client.force_login(admin)

from django.urls import reverse

names = ["student_list", "student_detail", "edit_student", "delete_student", "add_student"]
print("URL resolution:")
for name in names:
    try:
        url = reverse(name)
        print(f"  ok   {name:16s} -> {url}")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL {name:16s} -> {exc}")

print("\nRendering pages:")
page_urls = {
    "student_list": "/school-admin/students/",
    "add_student": "/school-admin/students/add/",
}
for label, url in page_urls.items():
    resp = client.get(url)
    body = resp.content.decode()
    print(f"  {label}: status={resp.status_code}")

# Inspect the student list Actions column markup
body = client.get("/school-admin/students/").content.decode()
print("\nStudent list Actions column:")
print("  View link present:", 'student_detail' in body)
print("  Edit -> edit_student link present:", "edit_student\" student.id" in body)
print("  Delete -> delete_student link present:", "delete_student\" student.id" in body)
print("  Old in-page modal selectors removed:", "js-edit" not in body and "js-del" not in body)

detail = client.get("/school-admin/students/1/")
print("\nstudent_detail page status:", detail.status_code)
