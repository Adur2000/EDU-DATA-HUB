"""Store each school's Analytics personalisation.

The new "Modify Analytics" tab lets a school hide whole sections, hide table
columns and switch on extra statistical modules. Those choices are kept on the
existing per-school feature-access row so every tenant keeps its own board.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0089_backfill_school_codes"),
    ]

    operations = [
        migrations.AddField(
            model_name="schoolfeatureaccess",
            name="analytics_hidden_sections",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="schoolfeatureaccess",
            name="analytics_hidden_columns",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="schoolfeatureaccess",
            name="analytics_extra_modules",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
