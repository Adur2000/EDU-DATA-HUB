from django.db import migrations


def remove_unverified_staff_links(apps, schema_editor):
    StaffRecord = apps.get_model("results", "StaffRecord")
    for staff in StaffRecord.objects.exclude(user__isnull=True).select_related("teacher"):
        verified_user_id = staff.teacher.user_id if staff.teacher_id else None
        if staff.user_id != verified_user_id:
            staff.user_id = None
            staff.save(update_fields=["user"])


class Migration(migrations.Migration):
    dependencies = [
        ("results", "0053_link_unique_staff_logins"),
    ]

    operations = [
        migrations.RunPython(remove_unverified_staff_links, migrations.RunPython.noop),
    ]