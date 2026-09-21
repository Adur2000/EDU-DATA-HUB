"""
Provision portal accounts for an existing school.

Examples
--------
Link every student & parent (credentials = student ID / phone)::

    python manage.py seed_portal_accounts --school GREENWD

Create a teacher login (username/password issued by the school)::

    python manage.py seed_portal_accounts --school GREENWD \
        --teacher-username jdoe --teacher-password s3cret --teacher-email jdoe@school.ac.ke
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from results.models import School, Student, Teacher
from results.portal import (
    normalize_phone,
    provision_parent_account,
    provision_student_account,
    provision_teacher_account,
)


class Command(BaseCommand):
    help = "Create/link portal accounts for students, parents and teachers of a school."

    def add_arguments(self, parser):
        parser.add_argument("--school", required=True, help="School code (e.g. GREENWD)")
        parser.add_argument("--teacher-username", help="Username for a teacher login to create")
        parser.add_argument("--teacher-password", help="Password for the teacher login")
        parser.add_argument("--teacher-email", help="Email of the Teacher record to link")
        parser.add_argument("--dry-run", action="store_true", help="Report without writing")

    def handle(self, *args, **opts):
        school = School.objects.filter(code__iexact=opts["school"]).first()
        if not school:
            raise CommandError(f"No school with code '{opts['school']}'")

        if opts.get("teacher_username"):
            if not (opts.get("teacher_password") and opts.get("teacher_email")):
                raise CommandError("--teacher-password and --teacher-email are required with --teacher-username")
            teacher = Teacher.objects.filter(email__iexact=opts["teacher_email"], school=school).first()
            if not teacher:
                raise CommandError(f"No Teacher with email {opts['teacher_email']} at {school.code}")
            if not opts["dry_run"]:
                provision_teacher_account(teacher, opts["teacher_username"], opts["teacher_password"])
            self.stdout.write(self.style.SUCCESS(f"Teacher account ready: {opts['teacher_username']} → {teacher}"))

        students = Student.objects.filter(school=school).select_related("school")
        created_s = created_p = skipped = 0
        for s in students:
            try:
                if not opts["dry_run"]:
                    provision_student_account(s)
                created_s += 1
            except Exception as exc:  # noqa: BLE001 - report and continue
                skipped += 1
                self.stdout.write(self.style.WARNING(f"  student {s.student_id}: {exc}"))
            phone = normalize_phone(s.parent_phone or "")
            if phone:
                try:
                    if not opts["dry_run"]:
                        provision_parent_account(s, phone=phone)
                    created_p += 1
                except Exception as exc:  # noqa: BLE001
                    self.stdout.write(self.style.WARNING(f"  parent of {s.student_id}: {exc}"))
        self.stdout.write(self.style.SUCCESS(
            f"{school.code}: {created_s} student accounts ready, {created_p} parent links ready, {skipped} skipped."
        ))
