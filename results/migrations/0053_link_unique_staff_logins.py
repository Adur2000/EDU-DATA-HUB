from django.db import migrations


def link_explicit_teacher_staff_logins(apps, schema_editor):
    StaffRecord = apps.get_model("results", "StaffRecord")
    records = StaffRecord.objects.filter(
        user__isnull=True,
        teacher__user__isnull=False,
    ).select_related("teacher")
    for staff in records:
        user_id = staff.teacher.user_id
        if not StaffRecord.objects.filter(user_id=user_id).exclude(pk=staff.pk).exists():
            staff.user_id = user_id
            staff.save(update_fields=["user"])


class Migration(migrations.Migration):
    dependencies = [
        ("results", "0052_staffrecord_user"),
    ]

    operations = [
        migrations.RunPython(
            link_explicit_teacher_staff_logins,
            migrations.RunPython.noop,
        ),
    ]