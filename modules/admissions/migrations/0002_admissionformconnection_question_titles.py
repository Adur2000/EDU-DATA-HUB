from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("module_admissions", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="admissionformconnection",
            name="question_titles",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
