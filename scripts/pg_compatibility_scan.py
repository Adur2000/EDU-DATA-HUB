"""Scan the live SQLite data for values PostgreSQL would reject.

PostgreSQL enforces varchar(max_length) and positive-integer constraints on
INSERT/UPDATE; SQLite does not. Rows that violate these constraints would
fail during dumpdata/loaddata. Run BEFORE the migration so data can be
cleaned in place first.

Usage:
    python scripts/pg_compatibility_scan.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.apps import apps  # noqa: E402


def main():
    problems = []
    checked = 0
    for model in apps.get_models():
        str_fields = [
            (f.name, f.max_length)
            for f in model._meta.concrete_fields
            if hasattr(f, "max_length") and f.max_length
        ]
        int_fields = [
            f.name
            for f in model._meta.concrete_fields
            if f.get_internal_type() in (
                "PositiveIntegerField", "PositiveSmallIntegerField",
                "PositiveBigIntegerField",
            )
        ]
        if not str_fields and not int_fields:
            continue
        for obj in model.objects.all().iterator(chunk_size=1000):
            checked += 1
            for fname, maxlen in str_fields:
                v = getattr(obj, fname, None)
                if isinstance(v, str) and len(v) > maxlen:
                    problems.append(
                        (model.__name__, obj.pk, fname,
                         f"over-length {len(v)}>{maxlen}", v[:80])
                    )
            for fname in int_fields:
                v = getattr(obj, fname, None)
                if isinstance(v, int) and v < 0:
                    problems.append((model.__name__, obj.pk, fname, "negative", v))

    print(f"rows scanned: {checked:,}")
    print(f"postgres-strict violations: {len(problems)}")
    seen = set()
    for model_name, pk, fname, kind, sample in problems[:60]:
        key = (model_name, fname, kind)
        if key in seen:
            continue
        seen.add(key)
        print(f"  {model_name}.pk={pk} {fname}: {kind} sample={sample!r}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
