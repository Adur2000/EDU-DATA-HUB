"""Find rows whose FK to a parent row is missing (orphans).

SQLite does not enforce FK constraints by default, so the live DB can hold
rows that reference deleted parents. PostgreSQL + loaddata reject these, so
they must be cleaned (or repaired) before migration. Read-only diagnostic.

Usage:
    python scripts/find_orphans.py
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
    total_orphans = 0
    for model in apps.get_models():
        for fk in model._meta.concrete_fields:
            if not fk.is_relation or fk.many_to_many or fk.null:
                continue
            rel_model = fk.related_model
            if rel_model._meta.proxy or rel_model._meta.swapped:
                continue
            ids = set(
                model.objects.exclude(**{f"{fk.name}__isnull": True})
                .values_list(fk.attname, flat=True)
                .iterator(chunk_size=2000)
            )
            if not ids:
                continue
            existing = set(
                rel_model._default_manager.filter(pk__in=ids)
                .values_list("pk", flat=True)
                .iterator(chunk_size=2000)
            )
            missing = ids - existing
            if missing:
                total_orphans += len(missing)
                rows = list(
                    model.objects.filter(**{f"{fk.attname}__in": missing})
                    .values_list("pk", flat=True)[:5]
                )
                print(
                    f"{model._meta.app_label}.{model.__name__}.{fk.name}: "
                    f"{len(missing)} missing parent(s) "
                    f"(parent pk sample {sorted(missing)[:5]}); "
                    f"orphan rows e.g. {rows}"
                )
    print(f"\ntotal orphaned FK references: {total_orphans}")
    return 1 if total_orphans else 0


if __name__ == "__main__":
    sys.exit(main())
