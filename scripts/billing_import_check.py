"""Import-check every billing module under Django setup.

Run with:  uv run python scripts/billing_import_check.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

import modules.billing.models  # noqa: E402,F401
import modules.billing.tasks  # noqa: E402,F401
import modules.billing.services.emails  # noqa: E402,F401
import modules.billing.services.plan_activator  # noqa: E402,F401
import modules.billing.services.plan_detector  # noqa: E402,F401
import modules.billing.services.payment_orchestrator  # noqa: E402,F401
import modules.billing.services.registry  # noqa: E402,F401
import modules.billing.services.providers.daraja  # noqa: E402,F401
import modules.billing.services.providers.kcb  # noqa: E402,F401
import modules.billing.services.providers.stripe  # noqa: E402,F401

print("billing imports OK")
