import django.db.models.deletion
from django.db import migrations, models


def link_exits_to_staff_records(apps, schema_editor):
    """Move exit requests onto HR's canonical StaffRecord rows.

    The old exit form pointed at ``results.Staff``, a table that is no longer
    populated. That is why the Employee dropdown listed nobody. Existing exit
    requests (if any) are matched to the staff registry by user or email
    before the old column is removed, so no request is lost.
    """
    ExitRequest = apps.get_model("module_erp", "ExitRequest")
    LegacyStaff = apps.get_model("results", "Staff")
    StaffRecord = apps.get_model("results", "StaffRecord")

    valid_roles = {
        value for value, _label in StaffRecord._meta.get_field("role").choices
    }
    for exit_req in ExitRequest.objects.all().iterator():
        legacy = LegacyStaff.objects.filter(pk=exit_req.staff_id).first()
        if legacy is None:
            continue
        user = legacy.user
        record = StaffRecord.objects.filter(user_id=user.pk).first()
        if record is None and user.email:
            record = StaffRecord.objects.filter(
                school_id=exit_req.school_id, email__iexact=user.email,
            ).first()
        if record is None:
            name = " ".join(
                part for part in (user.first_name, user.last_name) if part
            ).strip() or user.username
            role = legacy.role if legacy.role in valid_roles else (
                "Teacher" if getattr(user, "role", "") == "teacher"
                else "Support Staff"
            )
            record = StaffRecord.objects.create(
                school_id=exit_req.school_id,
                user_id=user.pk,
                name=name,
                role=role,
                email=user.email or "",
            )
        exit_req.staff_record_id = record.pk
        exit_req.save(update_fields=["staff_record"])


class Migration(migrations.Migration):

    dependencies = [
        ("module_erp", "0004_kitchenapprovalsetting"),
        ("results", "0110_user_gender"),
    ]

    operations = [
        migrations.AddField(
            model_name="exitrequest",
            name="staff_record",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="exit_requests_new",
                to="results.staffrecord",
            ),
        ),
        migrations.RunPython(
            link_exits_to_staff_records,
            migrations.RunPython.noop,
        ),
        migrations.RemoveField(
            model_name="exitrequest",
            name="staff",
        ),
        migrations.RenameField(
            model_name="exitrequest",
            old_name="staff_record",
            new_name="staff",
        ),
        migrations.AlterField(
            model_name="exitrequest",
            name="staff",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="exit_requests",
                to="results.staffrecord",
            ),
        ),
    ]
