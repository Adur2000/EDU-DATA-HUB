from django.db import migrations


def end_contracts_for_completed_exits(apps, schema_editor):
    """End active contracts for staff whose exit request is already completed.

    New exits end the active contract when they are completed. This backfill
    gives the same result for old completed exits, using the exit date.
    """
    ExitRequest = apps.get_model("module_erp", "ExitRequest")
    StaffRecord = apps.get_model("results", "StaffRecord")
    Contract = apps.get_model("results", "Contract")

    completed = (
        ExitRequest.objects.filter(status="completed")
        .only("id", "school_id", "staff_id", "requested_exit_date")
        .order_by("staff_id", "requested_exit_date", "pk")
    )
    for exit_req in completed.iterator():
        staff = StaffRecord.objects.filter(pk=exit_req.staff_id).only("user_id").first()
        user_id = staff.user_id if staff else None
        if not user_id or not exit_req.school_id:
            continue
        exit_date = exit_req.requested_exit_date
        contracts = Contract.objects.filter(
            school_id=exit_req.school_id, user_id=user_id, is_active=True
        )
        for contract in contracts:
            contract.is_active = False
            if exit_date and (
                contract.end_date is None or contract.end_date > exit_date
            ):
                contract.end_date = exit_date
            contract.save(update_fields=["is_active", "end_date"])


class Migration(migrations.Migration):

    dependencies = [
        ("module_erp", "0005_alter_exitrequest_staff"),
        ("results", "0110_user_gender"),
    ]

    operations = [
        migrations.RunPython(
            end_contracts_for_completed_exits,
            migrations.RunPython.noop,
        ),
    ]
