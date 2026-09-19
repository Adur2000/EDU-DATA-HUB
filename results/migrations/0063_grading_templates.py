"""Create the built-in grading templates from the pre-engine hardcoded rules.

Templates are GradingSystem rows with school=NULL; every school's first
activation copies one of them, so no existing result is touched. Legacy
fallback in results.grading keeps un-migrated schools grading identically.
"""
from django.db import migrations


def create_templates(apps, schema_editor):
    from results.grading import ensure_builtin_templates

    ensure_builtin_templates()


def remove_templates(apps, schema_editor):
    GradingSystem = apps.get_model("results", "GradingSystem")
    GradingSystem.objects.filter(school__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0062_grading_engine"),
    ]

    operations = [
        migrations.RunPython(create_templates, remove_templates),
    ]
