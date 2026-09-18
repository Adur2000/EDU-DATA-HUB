from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0055_student_father_email_student_mother_email"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="photo",
            field=models.ImageField(
                upload_to="student_photos/",
                blank=True,
                null=True,
                verbose_name="Student photo",
            ),
        ),
    ]
