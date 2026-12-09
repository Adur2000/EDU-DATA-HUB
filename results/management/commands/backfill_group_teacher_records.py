"""Create the missing Teacher record for existing teacher logins.

Group members added with the Teacher role get a Teacher record when they are
created. Older logins can lack it, so the teacher portal cannot find them.
This command finds those logins and creates the missing record — which also
creates the staff record and the permission row through the model signals —
and reports what it did.

Dry run by default; it only reports. Pass --apply to write:

    manage.py backfill_group_teacher_records
    manage.py backfill_group_teacher_records --apply
    manage.py backfill_group_teacher_records --group "Group Of School" --apply

Safe to run again: a login that already has a Teacher record is skipped, and
each login is saved in its own transaction, so one failure never stops the
rest.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction


class Command(BaseCommand):
    help = ("Report (and with --apply, create) Teacher records missing for "
            "existing teacher logins.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Create the missing Teacher records (default: dry run).",
        )
        parser.add_argument(
            "--group", default="",
            help="Limit to logins in groups whose name contains this text.",
        )

    def handle(self, *args, **options):
        from results.models import Teacher

        User = get_user_model()
        apply = options["apply"]
        needle = (options["group"] or "").strip().lower()

        # One query finds the gap: a teacher login with no Teacher record. Any
        # record already linked to the login is skipped by the join.
        missing = (
            User.objects.filter(role="teacher", school__isnull=False,
                                teacher__isnull=True)
            .select_related("school", "school_group")
            .order_by("school__name", "username")
        )
        if needle:
            missing = missing.filter(
                school_group__name__icontains=needle)
        missing = list(missing)

        if not missing:
            self.stdout.write("No teacher logins are missing a Teacher record.")
            return

        fixed = 0
        failed = 0
        for user in missing:
            school = user.school
            group = (f"group {user.school_group.name!r} / "
                     if user.school_group_id else "no group / ")
            label = (f"{group}{school.name}: pk={user.pk} "
                     f"{user.username!r}")
            if not apply:
                self.stdout.write(f"would create: {label}")
                continue

            email = (user.email or "").strip()
            email_taken = bool(email) and Teacher.objects.filter(
                email__iexact=email).exists()
            try:
                with transaction.atomic():
                    Teacher.objects.create(
                        school=school, user=user,
                        full_name=user.get_full_name() or user.username,
                        email=None if email_taken else (email or None),
                    )
            except Exception as exc:  # keep going; report the one failure
                failed += 1
                self.stderr.write(self.style.ERROR(
                    f"failed: {label} — {exc}"))
                continue
            fixed += 1
            self.stdout.write(self.style.SUCCESS(f"created: {label}"))

        if not apply:
            self.stdout.write(self.style.WARNING(
                f"{len(missing)} teacher login(s) missing a record. Nothing "
                "was written; run again with --apply to create them."))
            return

        summary = f"Created {fixed} Teacher record(s)."
        if failed:
            summary += f" {failed} failed — see the errors above."
        style = self.style.ERROR if failed else self.style.SUCCESS
        self.stdout.write(style(summary))
