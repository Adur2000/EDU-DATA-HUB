from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0076_staffrecord_payroll_number"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffrecord",
            name="photo",
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to="staff_photos/",
                verbose_name="Profile Picture",
            ),
        ),
    ]
