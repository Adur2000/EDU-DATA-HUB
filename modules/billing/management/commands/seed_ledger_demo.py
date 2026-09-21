"""Ledger-focused demo: exercises double-entry posting and immutability.

    DJANGO_DEBUG=True uv run python manage.py seed_ledger_demo
"""
from decimal import Decimal

from django.core.management.base import BaseCommand

from modules.billing.models import LedgerEntry
from results.models import School


class Command(BaseCommand):
    help = "Seed demo ledger entries and verify the double-entry invariants."

    def add_arguments(self, parser):
        parser.add_argument("--school-name", default="Ledger Demo Academy")

    def handle(self, *args, **opts):
        school, _ = School.objects.get_or_create(
            name=opts["school_name"], defaults={"email": "ledger@edudatahub.test"})

        movements = [
            ("cash_mpesa", "revenue", Decimal("12000"), "Term subscription — Growth"),
            ("cash_mpesa", "revenue", Decimal("5000"), "Term subscription — Starter"),
            ("revenue", "refund_expense", Decimal("5000"), "Refund — duplicate payment"),
        ]
        for debit, credit, amount, description in movements:
            d, c = LedgerEntry.create_double_entry(
                school=school, debit_account=debit, credit_account=credit,
                amount=amount, reference_type="subscription", reference_id="demo",
                method="mpesa_stk", transaction_id=f"LEDGER-DEMO-{amount}",
                description=description,
            )
            self.stdout.write(f"✔ {d.account} ←D {amount} | {c.account} C→ {amount}")

        # ---- invariants ---------------------------------------------------
        debit_total = sum(
            LedgerEntry.objects.filter(school=school)
            .values_list("debit_amount", flat=True))
        credit_total = sum(
            LedgerEntry.objects.filter(school=school)
            .values_list("credit_amount", flat=True))
        self.stdout.write(f"debits = {debit_total} · credits = {credit_total} · "
                          f"balanced = {debit_total == credit_total}")

        # Immutability: updating a posted row must raise.
        row = LedgerEntry.objects.filter(school=school).first()
        try:
            row.description = "tampered"
            row.save()
        except Exception as exc:
            self.stdout.write(self.style.SUCCESS(f"✔ immutability enforced: {type(exc).__name__}"))
        else:
            self.stderr.write("✖ LedgerEntry was mutated — this must never happen!")
            return
        # Deletion must also be blocked.
        try:
            row.delete()
        except Exception as exc:
            self.stdout.write(self.style.SUCCESS(f"✔ delete blocked: {type(exc).__name__}"))
        else:
            self.stderr.write("✖ LedgerEntry was deleted — this must never happen!")
            return
        self.stdout.write(self.style.SUCCESS("✔ ledger demo complete"))
