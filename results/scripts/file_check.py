"""File-based CRUD link check.

Run from project root: .venv/bin/python results/scripts/file_check.py
"""
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, PROJECT_ROOT)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

import django  # noqa: E402
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402
from results.models import Student, User  # noqa: E402

user = User.objects.filter(is_superuser=True).first() or User.objects.first()
client = Client()
if user is not None:
    client.force_login(user)

print("Users/students available:")
print("  user:", user.username if user else None, user.role, "su:", bool(user and user.is_superuser))
print("  students:", Student.objects.count())

print("\nURL resolution (with args):")
for label, name, url in [
    ("student_list", "student_list", None),
    ("student_detail", "student_detail", 1),
    ("edit_student", "edit_student", 1),
    ("delete_student", "delete_student", 1),
    ("add_student", "add_student", None),
]:
    try:
        if url is None:
            u = reverse(name)
        else:
            u = reverse(name, args=[url])
        print(f"  ok   {label:16s} -> {u}")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL {label:16s} -> {exc}")

print("\nRendering student_list page:")
resp = client.get("/school-admin/students/")
body = resp.content.decode()
print("  status:", resp.status_code)
print("  rows rendered (tr in table.adm):", body.count("<tr id=\"row-"))
print("  has <div class=\"adm-actions\">:", '<div class="adm-actions">' in body)
print("  has View link:", 'href="{% url \'student_detail\'' in body)
print("  has Edit link:", "edit_student' student.id" in body)
print("  has Delete link:", "delete_student' student.id" in body)
print("  old modal handlers gone:", "js-edit" not in body and "js-del" not in body)
