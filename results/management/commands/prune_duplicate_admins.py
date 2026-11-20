"""Find and remove empty duplicate school-admin logins.

A school can end up with two admin accounts: the real one (full name, profile
photo) and a bare duplicate created by signing up again — same school, no
name, no picture. The duplicate then greets the user by their raw login
handle and shows a placeholder avatar, which looks like the profile was lost.

Dry run by default; it only reports. Deletion is never implicit: pass the
bare login handle with --username (repeatable) together with --apply. The
account is only removed when another admin in the same school has both a
name and a photo, and when it owns no other records.

    manage.py prune_duplicate_admins --school Rachar --username cynthia --apply
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db.models.deletion import Collector
from django.db import DEFAULT_DB_ALIAS


class Command(BaseCommand):
    help = "Report (and with --apply, delete) empty duplicate school-admin accounts."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually delete the accounts named by --username (default: dry run).",
        )
        parser.add_argument(
            "--username", action="append", default=[],
            help="Login handle of a duplicate admin to delete (repeatable).",
        )
        parser.add_argument(
            "--school", default="",
            help="Limit to schools whose name contains this text.",
        )

    def handle(self, *args, **options):
        User = get_user_model()
        apply = options["apply"]
        needle = (options["school"] or "").strip().lower()

        admins = (
            User.objects.filter(role__in=["admin", "super_admin"], school__isnull=False)
            .select_related("school")
            .order_by("school_id", "pk")
        )
        if needle:
            admins = admins.filter(school__name__icontains=needle)

        by_school = {}
        for user in admins:
            by_school.setdefault(user.school_id, []).append(user)

        requested = {name.strip().lower() for name in options["username"] if name.strip()}
        if apply and not requested:
            self.stderr.write("--apply needs at least one --username; nothing was deleted.")
            return

        found = 0
        for school_id, users in by_school.items():
            real = [
                u for u in users
                if (u.get_full_name() or "").strip() and u.image
            ]
            if not real:
                continue
            empty = [
                u for u in users
                if not (u.get_full_name() or "").strip() and not u.image
                and u.pk not in {r.pk for r in real}
            ]
            for user in empty:
                found += 1
                school = users[0].school
                keeper = real[0]
                wanted = user.username in requested
                self.stdout.write(
                    f"{school.name}: duplicate pk={user.pk} {user.username!r} "
                    f"(no name, no photo) -> keep pk={keeper.pk} "
                    f"{keeper.username!r} ({keeper.get_full_name()})"
                    + ("" if wanted else "   [not named by --username]")
                )
                if not apply or not wanted:
                    continue
                collector = Collector(using=DEFAULT_DB_ALIAS)
                collector.collect([user])
                extra = {
                    model._meta.label: len(objs)
                    for model, objs in collector.data.items()
                    if model is not User
                }
                if extra:
                    self.stdout.write(self.style.WARNING(
                        f"  skipped: it owns other records {extra}"
                    ))
                    continue
                username = user.username
                user.delete()
                self.stdout.write(self.style.SUCCESS(f"  deleted {username!r}"))

        if not found:
            self.stdout.write("No empty duplicate admin accounts found.")
        elif not apply:
            self.stdout.write(self.style.WARNING(
                f"{found} duplicate(s) reported. Nothing was deleted; name the "
                "one to remove with --username <handle> --apply."
            ))
