"""Analyze the dumpdata fixture for FK references that can never resolve.

Pure JSON analysis (no DB access): walks objects in fixture order, collects
every primary key that will exist per model, and reports references to
models/pks that are absent from the fixture entirely — the loaddata failure
mode "X matching query does not exist".

Usage:
    python scripts/analyze_fixture.py /tmp/fixture.json
"""
import json
import sys
from collections import defaultdict


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "/tmp/fixture.json"
    with open(path) as fh:
        data = json.load(fh)

    pks = defaultdict(set)
    refs = []  # (index, model, field, ref_model, ref_pk, natural)
    for i, obj in enumerate(data):
        model = obj["model"]
        pks[model].add(obj["pk"])
        for field, value in obj["fields"].items():
            if isinstance(value, list):  # M2M: [pks] or [[natural_key_args]]
                if value and isinstance(value[0], list):
                    refs.append((i, model, field, "NATURAL-M2M", value))
                continue
            if value is None:
                continue
            # FK fields serialize as "<app>.<model>" style base names; detect
            # by field-name convention (ends with the referenced model's pk
            # attr) — resolved properly below via the reference table.
            refs.append((i, model, field, None, value))

    # Infer FK targets: field name -> candidate model by matching known pk
    # values, then verify against pk sets.
    missing = []
    for i, model, field, tag, value in refs:
        if tag == "NATURAL-M2M":
            missing.append(f"{model}.{field}: natural-key M2M (verify manually)")
            continue
        if not isinstance(value, int):
            continue
        # Candidate target models: any model whose pk set contains the value
        # is irrelevant — the correct test is per-field, so use Django's
        # naming convention instead: '<model>_id'-style FK fields serialize
        # with the bare field name. Try to resolve by name suffix.
        candidates = [
            m for m in pks
            if field.endswith(m.split(".")[1].lower()) or field.endswith("school")
            and m.endswith("school")
        ]
        # Heuristic only; the definitive check is done against the live DB.
        if not candidates:
            continue

    # Definitive: use Django to resolve every FK field properly.
    import os

    sys.path.insert(0, ".")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
    import django

    django.setup()
    from django.apps import apps as dj_apps

    by_label = {}
    for obj in data:
        by_label.setdefault(obj["model"], set()).add(obj["pk"])

    problems = []
    for obj in data:
        app_label, model_name = obj["model"].split(".")
        model = dj_apps.get_model(app_label, model_name)
        for field in model._meta.concrete_fields:
            if not field.is_relation or field.many_to_many or not field.concrete:
                continue
            value = obj["fields"].get(field.name)
            if value is None:
                continue
            target = f"{field.related_model._meta.app_label}.{field.related_model.__name__}"
            if target not in by_label:
                problems.append(
                    f'{obj["model"]} pk={obj["pk"]} field={field.name}: '
                    f"references {target} pk={value} — model entirely absent from fixture"
                )
            elif value not in by_label[target]:
                problems.append(
                    f'{obj["model"]} pk={obj["pk"]} field={field.name}: '
                    f"references {target} pk={value} — pk absent from fixture"
                )
    print(f"objects in fixture: {len(data)}")
    print(f"unresolvable references: {len(problems)}")
    seen = set()
    for p in problems[:30]:
        key = p.split(" field=")[0]
        if key in seen:
            continue
        seen.add(key)
        print(" ", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
