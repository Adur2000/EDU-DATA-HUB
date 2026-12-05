"""Nightly KPI snapshots for group reporting (spec §7).

Group pages read ``SchoolKpiSnapshot`` rows written by the
``snapshot_school_kpis`` management command; they never run a live aggregate
across every school. The live query exists in exactly one place —
:func:`compute_school_metrics` — so a drill-down can reconcile one school and
prove the stored numbers.

Metrics are deliberately simple, auditable and additive: every group total is
the sum of the per-school values (asserted by ``tests_group_r2``). Money is
stored as a decimal string so JSON never loses cents.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Avg, Sum
from django.utils import timezone

from .models import (
    Attendance,
    Invoice,
    PayrollRecord,
    Result,
    SchoolKpiSnapshot,
    StaffRecord,
    Student,
    Teacher,
)

SOURCE_VERSION = "v3"

#: The one definition table. docs/group-metrics.md mirrors it.
METRIC_DEFINITIONS = (
    {
        "key": "students",
        "label": "Learners on roll",
        "unit": "count",
        "period": "as at snapshot date",
        "source": "results.Student (school)",
        "formula": "COUNT(Student where school = school)",
    },
    {
        "key": "teachers",
        "label": "Teachers",
        "unit": "count",
        "period": "as at snapshot date",
        "source": "results.Teacher (school)",
        "formula": "COUNT(Teacher where school = school)",
    },
    {
        "key": "staff",
        "label": "Staff records",
        "unit": "count",
        "period": "as at snapshot date",
        "source": "results.StaffRecord (school)",
        "formula": "COUNT(StaffRecord where school = school)",
    },
    {
        "key": "fees_billed",
        "label": "Fees billed",
        "unit": "currency",
        "period": "all invoices on record",
        "source": "results.Invoice.grand_total",
        "formula": "SUM(Invoice.grand_total where school = school)",
    },
    {
        "key": "fees_collected",
        "label": "Fees collected",
        "unit": "currency",
        "period": "all invoices on record",
        "source": "results.Invoice.paid_amount",
        "formula": "SUM(Invoice.paid_amount where school = school)",
    },
    {
        "key": "fees_outstanding",
        "label": "Outstanding fees",
        "unit": "currency",
        "period": "all invoices on record",
        "source": "results.Invoice.balance",
        "formula": "SUM(Invoice.balance where school = school)",
    },
    {
        "key": "payroll_net",
        "label": "Payroll (latest month, net)",
        "unit": "currency",
        "period": "most recent month with payslips",
        "source": "results.PayrollRecord.net_salary",
        "formula": "SUM(net_salary for the latest year/month having records)",
    },
    {
        "key": "payroll_paid",
        "label": "Payslips marked paid (latest month)",
        "unit": "count",
        "period": "most recent month with payslips",
        "source": "results.PayrollRecord.is_paid",
        "formula": "COUNT(PayrollRecord where is_paid and latest year/month)",
    },
    {
        "key": "attendance_rate",
        "label": "Attendance rate (30 days)",
        "unit": "percent",
        "period": "last 30 days of registers",
        "source": "results.Attendance",
        "formula": "(Present + Late) ÷ all registers × 100",
    },
    {
        "key": "mean_score",
        "label": "Mean recorded score",
        "unit": "marks",
        "period": "all results on record",
        "source": "results.Result.marks",
        "formula": "AVG(Result.marks where student.school = school)",
    },
    {
        "key": "catering_budget",
        "label": "Kitchen budget (latest term)",
        "unit": "currency",
        "period": "latest academic year / term with a budget",
        "source": "modules.erp.KitchenBudget.amount",
        "formula": "latest KitchenBudget.amount for the school",
    },
)

METRIC_KEYS = tuple(item["key"] for item in METRIC_DEFINITIONS)
MONEY_KEYS = frozenset({"fees_billed", "fees_collected", "fees_outstanding",
                        "payroll_net", "catering_budget"})
#: Rates and averages: a group figure is the mean of the schools that have a
#: value, never their sum (a sum of percentages means nothing).
NON_ADDITIVE_KEYS = frozenset({"attendance_rate", "mean_score"})

ZERO = Decimal("0")


def _money(value):
    return str((value or ZERO).quantize(Decimal("0.01")))


def compute_school_metrics(school, on_date=None):
    """Live values for one school. The only place these aggregations exist."""
    on_date = on_date or timezone.localdate()

    invoices = Invoice.objects.filter(school=school).aggregate(
        billed=Sum("grand_total"),
        collected=Sum("paid_amount"),
        outstanding=Sum("balance"),
    )

    # Attendance: a 30-day window, present + late count as attended.
    window_start = on_date - timedelta(days=30)
    registers = Attendance.objects.filter(
        student__school=school, date__gte=window_start, date__lte=on_date)
    register_total = registers.count()
    attended = registers.filter(status__in=("Present", "Late")).count()
    attendance_rate = (
        round(attended / register_total * 100, 1) if register_total else None)

    scores = Result.objects.filter(student__school=school).aggregate(
        v=Avg("marks"))["v"]
    mean_score = round(float(scores), 1) if scores is not None else None

    from modules.erp.models import KitchenBudget

    budget = (
        KitchenBudget.objects.filter(school=school)
        .order_by("-academic_year", "-term").first()
    )

    latest = (
        PayrollRecord.objects.filter(school=school)
        .order_by("-year", "-month")
        .values_list("year", "month")
        .first()
    )
    payroll_net = ZERO
    payroll_paid = 0
    if latest is not None:
        month_qs = PayrollRecord.objects.filter(
            school=school, year=latest[0], month=latest[1])
        payroll_net = month_qs.aggregate(v=Sum("net_salary"))["v"] or ZERO
        payroll_paid = month_qs.filter(is_paid=True).count()

    return {
        "students": Student.objects.filter(school=school).count(),
        "teachers": Teacher.objects.filter(school=school).count(),
        "staff": StaffRecord.objects.filter(school=school).count(),
        "fees_billed": _money(invoices["billed"]),
        "fees_collected": _money(invoices["collected"]),
        "fees_outstanding": _money(invoices["outstanding"]),
        "payroll_net": _money(payroll_net),
        "payroll_paid": payroll_paid,
        "attendance_rate": attendance_rate,
        "mean_score": mean_score,
        "catering_budget": _money(budget.amount if budget else ZERO),
        "snapshot_date": on_date.isoformat(),
        "source_version": SOURCE_VERSION,
    }


def write_snapshots(day=None, schools=None):
    """Compute and upsert one snapshot per school. Returns (written, errors)."""
    day = day or timezone.localdate()
    if schools is None:
        from .models import School

        schools = School.objects.all()

    written, errors = 0, []
    for school in schools:
        try:
            metrics = compute_school_metrics(school, day)
            SchoolKpiSnapshot.objects.update_or_create(
                school=school, date=day,
                defaults={"metrics": metrics, "source_version": SOURCE_VERSION},
            )
            written += 1
        except Exception as exc:  # one bad school must not stop the night's run
            errors.append((school.pk, str(exc)))
    return written, errors


def latest_snapshots(schools, on_date=None):
    """Newest snapshot at/before ``on_date`` per school, in one query."""
    ids = [school.pk for school in schools]
    if not ids:
        return {}
    qs = SchoolKpiSnapshot.objects.filter(school_id__in=ids)
    if on_date is not None:
        qs = qs.filter(date__lte=on_date)
    rows = qs.order_by("school_id", "-date")
    found = {}
    for row in rows:
        found.setdefault(row.school_id, row)  # first per school == newest
    return found


def snapshot_rows(schools, on_date=None):
    """Rows for group pages: stored values only, with their snapshot date."""
    snapshots = latest_snapshots(schools, on_date)
    rows = []
    for school in schools:
        snap = snapshots.get(school.pk)
        metrics = dict(snap.metrics) if snap else {}
        values = {key: metrics.get(key) for key in METRIC_KEYS}
        row = {
            "school": school,
            "snapshot": snap,
            "as_of": snap.date if snap else None,
            "metrics": values,
            "has_snapshot": snap is not None,
            "live": compute_school_metrics(school) if snap is None else None,
        }
        # Flatten for templates that predate snapshots (row.students, ...).
        row.update(values)
        rows.append(row)
    return rows


def totals_for(rows):
    """Group total = sum of the schools (the reconciliation invariant).

    Money and counts add up; rates and averages are the mean of the schools
    that actually reported a value, so a school with no registers or results
    never drags a group percentage to zero.
    """
    totals = {key: 0 for key in METRIC_KEYS
              if key not in MONEY_KEYS and key not in NON_ADDITIVE_KEYS}
    totals.update({key: ZERO for key in MONEY_KEYS})
    samples = {key: [] for key in NON_ADDITIVE_KEYS}
    for row in rows:
        source = row["metrics"] if row["has_snapshot"] else (row["live"] or {})
        for key in METRIC_KEYS:
            value = source.get(key)
            if value in (None, ""):
                continue
            if key in NON_ADDITIVE_KEYS:
                try:
                    samples[key].append(float(value))
                except (TypeError, ValueError):
                    pass
            elif key in MONEY_KEYS:
                try:
                    totals[key] += Decimal(str(value))
                except (InvalidOperation, TypeError):
                    pass
            else:
                totals[key] += int(value)
    for key in MONEY_KEYS:
        totals[key] = totals[key].quantize(Decimal("0.01"))
    for key in NON_ADDITIVE_KEYS:
        values = samples[key]
        totals[key] = round(sum(values) / len(values), 1) if values else None
    return totals


def oldest_snapshot_date(schools):
    ids = [school.pk for school in schools]
    if not ids:
        return None
    return (
        SchoolKpiSnapshot.objects.filter(school_id__in=ids)
        .order_by("date").values_list("date", flat=True).first()
    )


def next_run_hint():
    """When the nightly job should next run (for the empty-state message)."""
    now = timezone.localtime()
    tomorrow = (now + timedelta(days=1)).replace(hour=2, minute=0, second=0,
                                                microsecond=0)
    return tomorrow
