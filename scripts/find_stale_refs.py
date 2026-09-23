"""Find stale FK references, including on nullable foreign keys.

The first orphan scan skipped nullable FKs; SQLite happily stores a stale id
in a nullable FK column, but loaddata resolves every non-null reference and
raises Model.DoesNotExist. Read-only diagnostic.

Usage:
    python scripts/find_stale_refs.py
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
    total = 0
    for model in apps.get_models():
        for fk in model._meta.concrete_fields:
            if not fk.is_relation or fk.many_to_many:
                continue
            rel = fk.related_model
            if rel._meta.proxy or rel._meta.swapped:
                continue
            if rel._meta.app_label == "contenttypes":
                continue
            vals = set(
                model.objects.exclude(**{f"{fk.attname}__isnull": True})
                .values_list(fk.attname, flat=True)
                .iterator(chunk_size=2000)
            )
            if not vals:
                continue
            existing = set(
                rel._default_manager.filter(pk__in=vals)
                .values_list("pk", flat=True)
                .iterator(chunk_size=2000)
            )
            missing = vals - existing
            if missing:
                total += len(missing)
                sample = list(
                    model.objects.filter(**{f"{fk.attname}__in": missing})
                    .values_list("pk", flat=True)[:5]
                )
                print(
                    f"{model.__name__}.{fk.name}: {len(missing)} stale ref(s) "
                    f"(parent pks {sorted(missing)[:8]}); orphan rows {sample}"
                )
    print(f"\nTOTAL stale FK references (incl. nullable): {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
