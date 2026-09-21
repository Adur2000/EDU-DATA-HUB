"""Render-check every template touched by the Help/Back/compact-UI change.

Run with:  uv run python scripts/check_help_ui_templates.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.template.loader import get_template  # noqa: E402

TEMPLATES = [
    "partials/back_button.html",
    "documentation/help_home.html",
    "results/settings.html",
    "results/school_admin_dashboard.html",
    "results/ceo_school_control.html",
    "results/schools.html",
    "results/reports.html",
    "results/activity_log.html",
    "results/add_school.html",
    "results/add_user.html",
    "results/finance.html",
]

for name in TEMPLATES:
    get_template(name)
    print("OK", name)

print("All templates compile.")
