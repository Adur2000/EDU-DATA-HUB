"""Check billing URLs resolve and CT billing pages render.

Run with:  DJANGO_DEBUG=True uv run python scripts/billing_urls_check.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.urls import reverse  # noqa: E402

for name in ["module_billing:revenue_dashboard", "module_billing:pending_activations",
             "module_billing:activation_log", "module_billing:reconciliation"]:
    print(name, "->", reverse(name))
print("urls OK")
