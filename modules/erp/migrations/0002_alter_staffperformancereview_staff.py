import django.db.models.deletion
from django.db import migrations, models


def link_reviews_to_staff_records(apps, schema_editor):
    """Move legacy review targets onto HR's canonical StaffRecord rows.

    The old review form pointed at ``results.Staff``, a table that is no longer
    populated. Existing reviews (if any) are matched to the staff registry by
    user or email before the old column is removed, so no appraisal is lost.
    """
    Review = apps.get_model("module_erp", "StaffPerformanceReview")
    LegacyStaff = apps.get_model("results", "Staff")
    StaffRecord = apps.get_model("results", "StaffRecord")

    valid_roles = {
        value for value, _label in StaffRecord._meta.get_field("role").choices
    }
    for review in Review.objects.all().iterator():
        legacy = LegacyStaff.objects.filter(pk=review.staff_id).first()
        if legacy is None:
            continue
        user = legacy.user
        record = StaffRecord.objects.filter(user_id=user.pk).first()
        if record is None and user.email:
            record = StaffRecord.objects.filter(
                school_id=review.school_id, email__iexact=user.email,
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
                school_id=review.school_id,
                user_id=user.pk,
                name=name,
                role=role,
                email=user.email or "",
            )
        review.staff_record_id = record.pk
        review.save(update_fields=["staff_record"])


class Migration(migrations.Migration):

    dependencies = [
        ("module_erp", "0001_initial"),
        ("results", "0098_result_upload_history"),
    ]

    operations = [
        migrations.AddField(
            model_name="staffperformancereview",
            name="staff_record",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="performance_reviews_new",
                to="results.staffrecord",
            ),
        ),
        migrations.RunPython(
            link_reviews_to_staff_records,
            migrations.RunPython.noop,
        ),
        # The old staff column participates in unique_together; clear that
        # constraint before SQLite remakes the table around the new column.
        migrations.AlterUniqueTogether(
            name="staffperformancereview",
            unique_together=set(),
        ),
        migrations.RemoveField(
            model_name="staffperformancereview",
            name="staff",
        ),
        migrations.RenameField(
            model_name="staffperformancereview",
            old_name="staff_record",
            new_name="staff",
        ),
        migrations.AlterField(
            model_name="staffperformancereview",
            name="staff",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="performance_reviews",
                to="results.staffrecord",
            ),
        ),
        migrations.AlterUniqueTogether(
            name="staffperformancereview",
            unique_together={("staff", "review_period")},
        ),
    ]
