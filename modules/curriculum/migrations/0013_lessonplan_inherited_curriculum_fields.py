from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("module_curriculum", "0012_schemeadoption_schemeentry_lesson_sequence_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="lessonplan",
            name="key_inquiry",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="lessonplan",
            name="competencies",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="lessonplan",
            name="values",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="lessonplan",
            name="pcis",
            field=models.TextField(blank=True),
        ),
    ]
