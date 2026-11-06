"""Give every school without a code a stable, unique one.

EduSport activation (and the Tuition Room import) both key off ``School.code``.
Legacy rows created before the code field existed are backfilled here with the
next free ``SCHnnnn`` value; existing codes are never touched.
"""
import re

from django.db import migrations

PATTERN = re.compile(r"^SCH(\d{4,})$")


def backfill_codes(apps, schema_editor):
    School = apps.get_model("results", "School")

    highest = 0
    for code in School.objects.exclude(code__isnull=True).exclude(code="").values_list("code", flat=True):
        match = PATTERN.match((code or "").strip().upper())
        if match:
            highest = max(highest, int(match.group(1)))

    next_number = highest + 1
    for school in School.objects.filter(code__isnull=True) | School.objects.filter(code=""):
        while School.objects.filter(code=f"SCH{next_number:04d}").exists():
            next_number += 1
        school.code = f"SCH{next_number:04d}"
        school.save(update_fields=["code"])
        next_number += 1


def noop(apps, schema_editor):
    """Codes are harmless if kept: no reverse action."""


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0088_tuitionroomassessment_duration_minutes_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_codes, noop),
    ]
