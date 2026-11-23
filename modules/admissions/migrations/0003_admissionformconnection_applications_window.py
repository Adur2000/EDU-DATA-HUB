from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("module_admissions", "0002_admissionformconnection_question_titles"),
    ]

    operations = [
        migrations.AddField(
            model_name="admissionformconnection",
            name="applications_open",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="admissionformconnection",
            name="applications_window_changed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
