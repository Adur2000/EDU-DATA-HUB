"""Attach existing Sports & Clubs rows to their school's EduSport tenant.

Additive only: rows keep their ``school`` FK and are updated through a single
``update()`` per model. Schools without a link (none after 0003) are skipped.
"""
from django.db import migrations

MODELS = [
    "SportTeam", "Club", "Match", "Tournament", "Certificate",
    "EquipmentItem", "Facility", "CoCurricularEvent",
]


def backfill(apps, schema_editor):
    Link = apps.get_model("edusport", "SportsOrganisationSchoolLink")
    mapping = dict(Link.objects.values_list("school_id", "organisation_id"))
    for model_name in MODELS:
        Model = apps.get_model("module_sports", model_name)
        for school_id, organisation_id in mapping.items():
            Model.objects.filter(
                school_id=school_id, organisation_id__isnull=True,
            ).update(organisation_id=organisation_id)


def unbackfill(apps, schema_editor):
    for model_name in MODELS:
        Model = apps.get_model("module_sports", model_name)
        Model.objects.update(organisation_id=None)


class Migration(migrations.Migration):

    dependencies = [
        ("module_sports", "0005_certificate_organisation_club_organisation_and_more"),
        ("edusport", "0003_school_organisations"),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
