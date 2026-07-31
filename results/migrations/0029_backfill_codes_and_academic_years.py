"""
Backfill migration:
- Generate unique codes for existing schools (SCH0001, SCH0002, ...).
- Mirror SchoolSubscription plan/expiry onto School.subscription_plan /
  subscription_expiry (SchoolSubscription remains source of truth).
- Create AcademicYear rows for years already referenced in FeeStructure
  data (per school) and the current year for every school.
- Attach existing Terms to the current AcademicYear of their school when
  unambiguous (term has a school and that school has exactly one year);
  otherwise leave the FK null.
"""
from django.db import migrations


def forwards(apps, schema_editor):
    School = apps.get_model("results", "School")
    SchoolSubscription = apps.get_model("results", "SchoolSubscription")
    AcademicYear = apps.get_model("results", "AcademicYear")
    Term = apps.get_model("results", "Term")
    FeeStructure = apps.get_model("results", "FeeStructure")

    from datetime import date
    current_year = date.today().year

    # 1. School codes
    for school in School.objects.order_by("id"):
        if not school.code:
            school.code = f"SCH{school.id:04d}"
            school.save(update_fields=["code"])

    # 2. Mirror subscription info
    for sub in SchoolSubscription.objects.select_related("school"):
        school = sub.school
        school.subscription_plan = sub.plan_type
        school.subscription_expiry = sub.end_date
        school.save(update_fields=["subscription_plan", "subscription_expiry"])

    # 3. Academic years per school
    years_by_school = {}
    for school_id, year in FeeStructure.objects.values_list(
        "school_id", "academic_year"
    ).distinct():
        if school_id and year:
            years_by_school.setdefault(school_id, set()).add(int(year))

    for school in School.objects.all():
        years = years_by_school.get(school.id, set())
        years.add(current_year)
        for year in sorted(years):
            AcademicYear.objects.get_or_create(
                school_id=school.id,
                name=str(year),
                defaults={
                    "start_date": date(year, 1, 1),
                    "end_date": date(year, 12, 31),
                    "is_current": year == current_year,
                },
            )

    # 4. Attach terms where unambiguous
    for term in Term.objects.filter(academic_year__isnull=True, school__isnull=False):
        years = list(AcademicYear.objects.filter(school_id=term.school_id))
        if len(years) == 1:
            term.academic_year = years[0]
            term.save(update_fields=["academic_year"])
        else:
            current = [y for y in years if y.is_current]
            if len(current) == 1:
                term.academic_year = current[0]
                term.save(update_fields=["academic_year"])


def backwards(apps, schema_editor):
    # Additive backfill; nothing to undo destructively.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("results", "0028_school_code_school_subscription_expiry_and_more"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
