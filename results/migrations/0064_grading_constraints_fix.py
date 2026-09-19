from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0063_grading_templates"),
    ]

    operations = [
        # Versions of the same grading system share a name by design.
        migrations.RemoveConstraint(
            model_name="gradingsystem",
            name="uniq_grading_system_name_per_school",
        ),
        migrations.AddConstraint(
            model_name="gradingsystem",
            constraint=models.UniqueConstraint(
                fields=("school", "name", "version"),
                name="uniq_grading_system_name_per_school",
            ),
        ),
        # Duplicate grade codes are a validation error, not a DB error:
        # drafts must be savable while temporarily invalid, and rules are
        # swapped via edits (rename A→A+ before deleting old A).
        migrations.RemoveConstraint(
            model_name="gradingrule",
            name="uniq_grade_code_per_system",
        ),
    ]
