"""Automated library reminders (email + in-app).

Usage: python manage.py library_reminders

Checks all active loans and:
  - due in 3 days  -> "due soon" reminder
  - due today      -> "due today" reminder
  - overdue        -> "overdue" reminder

Email delivery:
  - Staff loans   -> emailed to the borrowing user directly.
  - Student loans -> emailed to the school's LibrarySettings.reminder_email
                     (set it on the Library Settings page) plus an in-app
                     notification for the school.
Real delivery is enabled by a RESEND_API_KEY (see srms/settings.py); without
one, emails print to the console. SMS can be added later.

Schedule this daily (e.g. a cron/systemd timer or the platform's job runner).
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from results.models import Notification
from modules.library.models import BookLoan, LibrarySettings


class Command(BaseCommand):
    help = "Send due-soon / due-today / overdue reminders for library loans."

    def handle(self, *args, **options):
        today = timezone.localdate()
        due_soon = today + timedelta(days=3)
        sent = {"soon": 0, "today": 0, "overdue": 0}

        active = BookLoan.objects.filter(status="borrowed").select_related(
            "copy__book", "student", "borrower_user", "school"
        )

        for loan in active:
            if not loan.due_date:
                continue
            if loan.due_date < today:
                kind = "overdue"
            elif loan.due_date == today:
                kind = "today"
            elif loan.due_date == due_soon:
                kind = "soon"
            else:
                continue
            sent[kind] += 1

            settings = LibrarySettings.for_school(loan.school)
            recipient = settings.email_recipient_for(loan)
            if recipient:
                try:
                    from django.core.mail import send_mail
                    send_mail(
                        "Library reminder — EduData Hub",
                        self._message(loan, kind),
                        None,
                        [recipient],
                        fail_silently=True,
                    )
                except Exception:
                    pass
            try:
                Notification.objects.create(
                    actor=None,
                    school=loan.school,
                    message=self._message(loan, kind),
                )
            except Exception:
                pass

        self.stdout.write(self.style.SUCCESS(
            f"Reminders sent — due soon: {sent['soon']}, due today: {sent['today']}, overdue: {sent['overdue']}"
        ))

    def _message(self, loan, kind):
        title = loan.copy.book.title
        due = loan.due_date
        if kind == "overdue":
            return (f"⚠️ Library: '{title}' ({loan.copy.barcode}) borrowed by "
                    f"{loan.borrower_display()} is {loan.days_overdue} day(s) overdue (was due {due}).")
        if kind == "today":
            return (f"📚 Library: '{title}' ({loan.copy.barcode}) borrowed by "
                    f"{loan.borrower_display()} is due TODAY ({due}).")
        return (f"📚 Library: '{title}' ({loan.copy.barcode}) borrowed by "
                f"{loan.borrower_display()} is due in 3 days ({due}).")
