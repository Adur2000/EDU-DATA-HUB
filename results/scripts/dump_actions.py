"""Render the student list Actions column and print it.

Run from project root: .venv/bin/python results/scripts/dump_actions.py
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

user = User.objects.filter(is_superuser=True).first() or User.objects.first()
client = Client()
if user is not None:
    client.force_login(user)

body = client.get("/school-admin/students/").content.decode()

i = body.find('<div class="adm-actions">')
if i != -1:
    print(body[i:i + 400])
else:
    i = body.find("adm-actions")
    print("no adm-actions found; locating:", i)
    print(body[i:i + 300] if i != -1 else "adm-actions not found")
