"""Per-model data snapshot for the SQLite -> PostgreSQL migration.

Run the SAME script against SQLite (now) and PostgreSQL (after migration),
then diff the two JSON files. Counts, PK bounds, and content checksums must
match exactly for zero-data-loss verification.

Usage:
    python manage.py shell < scripts/migration_snapshot.py   # (not recommended)
    python scripts/migration_snapshot.py --json snapshots/pre-migration.json

The script respects DJANGO_SETTINGS_MODULE (set by manage.py / the shell).
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402
import os  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.apps import apps  # noqa: E402


def model_row(model):
    qs = model.objects.all()
    pk_field = model._meta.pk
    row = {
        "app": model._meta.app_label,
        "model": model._meta.object_name,
        "table": str(model._meta.db_table),
        "count": qs.count(),
    }
    if pk_field.is_relation:
        return row
    try:
        row["pk_min"] = qs.order_by("pk").values_list("pk", flat=True).first()
        row["pk_max"] = qs.order_by("-pk").values_list("pk", flat=True).first()
    except Exception:
        row["pk_min"] = row["pk_max"] = None
    # Stable content fingerprint of PKs + every field, ordered by PK.
    # JSONFields are canonicalized (sorted keys) so jsonb key re-ordering on
    # PostgreSQL does not create false mismatches.
    try:
        cols = [f.name for f in model._meta.concrete_fields]
        json_idx = [
            i for i, f in enumerate(model._meta.concrete_fields)
            if f.get_internal_type() == "JSONField"
        ]
        h = hashlib.sha256()
        for values in qs.order_by("pk").values_list(*cols).iterator(chunk_size=2000):
            if json_idx:
                values = list(values)
                for i in json_idx:
                    v = values[i]
                    if isinstance(v, (dict, list)):
                        values[i] = json.dumps(v, sort_keys=True, separators=(",", ":"))
            h.update(repr(tuple(values)).encode("utf-8", "surrogatepass"))
        row["content_sha256"] = h.hexdigest()
    except Exception as exc:
        row["content_sha256"] = f"ERROR: {exc}"
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", dest="json_out", default="",
                        help="Write the snapshot to this JSON file.")
    args = parser.parse_args()

    snapshot = {"models": [], "totals": {}}
    for model in apps.get_models():
        snapshot["models"].append(model_row(model))

    snapshot["totals"] = {
        "models": len(snapshot["models"]),
        "rows": sum(m["count"] for m in snapshot["models"]),
    }

    for m in snapshot["models"]:
        print(f'{m["app"]:>14}  {m["model"]:<28} {m["count"]:>8}  {m.get("content_sha256", "")[:12]}')
    print(f'\nTOTAL: {snapshot["totals"]["rows"]:,} rows across {snapshot["totals"]["models"]} models')

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(snapshot, indent=2, default=str))
        print(f"Snapshot written: {out}")


if __name__ == "__main__":
    main()
