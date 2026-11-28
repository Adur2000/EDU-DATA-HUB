"""Print the store records a school should correct deliberately.

Run it for one school (by code or name) or for every school:

    python manage.py store_stock_report
    python manage.py store_stock_report --school SCH0001

Read-only: nothing is changed. Each row is fixed from the School Store page
with a reasoned Stock adjustment, which is written to the audit log.
"""
from django.core.management.base import BaseCommand
from django.db.models import Q

from results.models import School, format_quantity
from results.store_services import stock_issues


class Command(BaseCommand):
    help = ("List store items with negative stock, and fixed assets that have "
            "consumption entries, without changing any row.")

    def add_arguments(self, parser):
        parser.add_argument(
            "--school",
            help="School code or name. Omit to report every school.",
        )

    def handle(self, *args, **options):
        schools = School.objects.all().order_by("name")
        if options.get("school"):
            term = options["school"]
            schools = schools.filter(Q(code__iexact=term) | Q(name__icontains=term))

        if not schools.exists():
            self.stdout.write("No matching school.")
            return

        grand_total = 0
        for school in schools:
            report = stock_issues(school)
            grand_total += report["total"]
            self.stdout.write("")
            self.stdout.write(f"{school.name} ({school.code or 'no code'})")
            self.stdout.write("-" * len(f"{school.name} ({school.code or 'no code'})"))

            if not report["total"]:
                self.stdout.write("  No stock issues found.")
                continue

            if report["negative"]:
                self.stdout.write("  Negative available stock:")
                for row in report["negative"]:
                    unit = row["item"].unit
                    self.stdout.write(
                        f"    - {row['item'].name}: available "
                        f"{format_quantity(row['available'], unit)} "
                        f"(purchased {format_quantity(row['purchased'], unit)}, "
                        f"consumed {format_quantity(row['consumed'], unit)}, "
                        f"adjusted {format_quantity(row['adjusted'], unit)})"
                    )

            if report["fixed_asset_usage"]:
                self.stdout.write("  Fixed assets with consumption entries:")
                for row in report["fixed_asset_usage"]:
                    unit = row["item"].unit
                    self.stdout.write(
                        f"    - {row['item'].name}: consumed "
                        f"{format_quantity(row['consumed'], unit)}, available "
                        f"{format_quantity(row['available'], unit)}"
                    )

        self.stdout.write("")
        self.stdout.write(f"Total records to correct: {grand_total}")
