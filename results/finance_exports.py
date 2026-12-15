"""Branded, report-only exports for the accountant dashboard.

Every download produced here is a standalone document: the client's logo and
name, the report title, the term/scope, the generation time and the report
table. Dashboard chrome (KPI cards, tabs, quick actions) is never part of an
export.

One registry drives both the Reports tab and the export buttons on each tab,
so a new report only needs a collector here.
"""

import datetime

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse
from django.utils import timezone

from .models import (
    BankAccount,
    Budget,
    CashbookEntry,
    Expense,
    Fee,
    FeeStructure,
    Invoice,
    PayrollRecord,
    Student,
)
from .report_exports import _excel_response, _pdf_response
from .utils.school import get_school


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _money(value):
    """Thousands-separated money for the rendered report (PDF + Excel)."""
    try:
        return f"{float(value or 0):,.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _date(value):
    return value.strftime("%d %b %Y") if value else "—"


def _scope(request):
    """Term + optional year filters, matching the dashboard's filter bar."""
    term = (request.GET.get("term") or "").strip()
    try:
        year = int(request.GET.get("year") or 0)
    except (TypeError, ValueError):
        year = 0
    return term, year


def _subtitle(term, *bits):
    parts = [term] if term else []
    parts.extend(str(b) for b in bits if b)
    return " · ".join(parts)


def _positions(school, term=""):
    """Per-student billed / paid / balance for the caller's school.

    Billed comes from invoices; paid is the invoice's own paid_amount plus
    every direct receipt (Fee rows not linked to an invoice), exactly as the
    dashboard's Defaulters tab computes it.
    """
    invoices = Invoice.objects.filter(school=school)
    direct = Fee.objects.filter(student__school=school, invoice__isnull=True)
    if term:
        invoices = invoices.filter(term=term)
        direct = direct.filter(term=term)

    due, paid = {}, {}
    for row in invoices.values("student_id").annotate(
            due=Sum("grand_total"), paid=Sum("paid_amount")):
        if row["student_id"]:
            due[row["student_id"]] = float(row["due"] or 0)
            paid[row["student_id"]] = float(row["paid"] or 0)
    for sid, amount in (direct.values("student_id")
                        .annotate(t=Sum("amount"))
                        .values_list("student_id", "t")):
        if sid:
            paid[sid] = paid.get(sid, 0.0) + float(amount or 0)
    return due, paid


def _can_export(user):
    if user.is_superuser or getattr(user, "role", "") in ("ceo", "admin"):
        return True
    from .utils.permissions import has_access
    from .views import _sidebar_perms

    perms = _sidebar_perms(user)
    if (perms.get("accountant") or perms.get("fees")
            or perms.get("accounting") or perms.get("export_results")):
        return True
    return any(
        has_access(user, module, "export")
        for module in ("finance", "fees", "accounting", "payments", "invoices")
    )


# ---------------------------------------------------------------------------
# Collectors — each returns (title, headers, rows, subtitle)
# ---------------------------------------------------------------------------
def _collect_collections(school, term, year, student_id=None, class_name=None):
    # A transfer credit is not money collected at this campus.
    qs = (Fee.objects.cash().filter(student__school=school)
          .select_related("student", "student__student_class")
          .order_by("-date_paid", "-id"))
    if term:
        qs = qs.filter(term=term)
    if year:
        qs = qs.filter(date_paid__year=year)
    if student_id:
        qs = qs.filter(student_id=student_id)
    if class_name:
        qs = qs.filter(student__student_class__name=class_name)

    rows, total = [], 0.0
    for fee in qs:
        amount = float(fee.amount or 0)
        total += amount
        rows.append([
            _date(fee.date_paid),
            fee.student.name if fee.student else "—",
            fee.student.student_class.name if fee.student and fee.student.student_class else "—",
            fee.term or "—",
            fee.category or "Fee",
            fee.payment_method or "—",
            _money(amount),
        ])
    return (
        "Fee Collections Report",
        ["Date", "Student", "Class", "Term", "Category", "Method", "Amount (KES)"],
        rows,
        _subtitle(term, year or "", f"{len(rows)} receipts", f"Total KES {_money(total)}"),
    )


def _collect_invoices(school, term, year):
    qs = (Invoice.objects.filter(school=school)
          .select_related("student", "student__student_class")
          .order_by("-id"))
    if term:
        qs = qs.filter(term=term)

    rows, billed, paid, balance = [], 0.0, 0.0, 0.0
    for inv in qs:
        grand = float(inv.grand_total or 0)
        recd = float(inv.paid_amount or 0)
        bal = float(inv.balance or 0)
        billed += grand
        paid += recd
        balance += bal
        rows.append([
            inv.invoice_number or str(inv.pk),
            inv.student.name if inv.student else "—",
            inv.student.student_class.name if inv.student and inv.student.student_class else "—",
            inv.term or "—",
            _money(grand),
            _money(recd),
            _money(bal),
            inv.status or "—",
        ])
    return (
        "Invoices Register",
        ["Invoice No.", "Student", "Class", "Term", "Billed", "Paid", "Balance", "Status"],
        rows,
        _subtitle(term, f"{len(rows)} invoices", f"Billed KES {_money(billed)}",
                  f"Outstanding KES {_money(balance)}"),
    )


def _collect_defaulters(school, term, year):
    due, paid = _positions(school, term)
    students = (Student.objects.filter(school=school)
                .select_related("student_class")
                .order_by("student_class__name", "name"))
    rows, outstanding = [], 0.0
    for student in students:
        billed = due.get(student.pk, 0.0)
        recd = paid.get(student.pk, 0.0)
        bal = billed - recd
        # No invoice and no payments is not a defaulter.
        if billed == 0 and recd == 0:
            continue
        if bal <= 0.01:
            continue
        outstanding += bal
        rows.append([
            student.student_id or "—",
            student.name,
            student.student_class.name if student.student_class else "—",
            _money(billed),
            _money(recd),
            _money(bal),
        ])
    return (
        "Fee Defaulters Report",
        ["Admission No.", "Student", "Class", "Billed", "Paid", "Balance"],
        rows,
        _subtitle(term, f"{len(rows)} students", f"Outstanding KES {_money(outstanding)}"),
    )


def _collect_class_summary(school, term, year):
    due, paid = _positions(school, term)
    students = (Student.objects.filter(school=school)
                .select_related("student_class"))
    buckets = {}
    for student in students:
        name = student.student_class.name if student.student_class else "Unassigned"
        row = buckets.setdefault(name, {"students": 0, "due": 0.0, "paid": 0.0})
        row["students"] += 1
        row["due"] += due.get(student.pk, 0.0)
        row["paid"] += paid.get(student.pk, 0.0)

    rows, total_due, total_paid = [], 0.0, 0.0
    for name in sorted(buckets):
        data = buckets[name]
        bal = max(data["due"] - data["paid"], 0.0)
        total_due += data["due"]
        total_paid += data["paid"]
        rows.append([
            name,
            data["students"],
            _money(data["due"]),
            _money(data["paid"]),
            _money(bal),
        ])
    return (
        "Class Fee Summary",
        ["Class", "Students", "Billed", "Paid", "Balance"],
        rows,
        _subtitle(term, f"Billed KES {_money(total_due)}",
                  f"Collected KES {_money(total_paid)}"),
    )


def _collect_student_balances(school, term, year):
    due, paid = _positions(school, term)
    students = (Student.objects.filter(school=school)
                .select_related("student_class")
                .order_by("student_class__name", "name"))
    rows = []
    for student in students:
        billed = due.get(student.pk, 0.0)
        recd = paid.get(student.pk, 0.0)
        # A transfer credit can exceed the bills here; never show a negative
        # balance, so a covered term reads as cleared.
        bal = max(billed - recd, 0.0)
        if billed == 0 and recd == 0:
            status = "No Invoice"
        elif bal <= 0.01:
            status = "Cleared"
        elif recd > 0:
            status = "Partial"
        else:
            status = "Pending"
        rows.append([
            student.student_id or "—",
            student.name,
            student.gender or "—",
            student.student_class.name if student.student_class else "—",
            _money(billed),
            _money(recd),
            _money(bal),
            status,
        ])
    return (
        "Student Fee Balances",
        ["Admission No.", "Student", "Gender", "Class", "Billed", "Paid", "Balance", "Status"],
        rows,
        _subtitle(term, f"{len(rows)} students"),
    )


def _collect_fee_structure(school, term, year):
    qs = (FeeStructure.objects.filter(school=school)
          .select_related("student_class")
          .order_by("student_class__name", "academic_year"))
    if term:
        qs = qs.filter(term=term)
    rows = []
    for fs in qs:
        rows.append([
            fs.student_class.name if fs.student_class else "—",
            fs.term or "—",
            fs.academic_year or "—",
            _money(fs.tuition_day_scholar),
            _money(fs.tuition_boarding),
            _money(fs.tuition_weekly_boarding),
            _money(fs.other_fees_total()),
            _money(fs.other_charges_total()),
            "Active" if fs.is_active else "Inactive",
        ])
    return (
        "Fee Structure",
        ["Class", "Term", "Year", "Day Scholar", "Boarding", "Weekly", "Other Fees", "Charges", "Status"],
        rows,
        _subtitle(term, f"{len(rows)} fee structures"),
    )


def _collect_expenses(school, term, year):
    qs = (Expense.objects.filter(school=school)
          .order_by("-date", "-id"))
    if year:
        qs = qs.filter(date__year=year)
    rows, total = [], 0.0
    for expense in qs:
        amount = float(expense.amount or 0)
        total += amount
        rows.append([
            _date(expense.date),
            expense.get_category_display(),
            (expense.description or "—")[:70],
            expense.vendor or "—",
            expense.get_payment_method_display(),
            _money(amount),
        ])
    return (
        "Expenditure Report",
        ["Date", "Category", "Description", "Vendor", "Payment", "Amount (KES)"],
        rows,
        _subtitle(year or "", f"{len(rows)} entries", f"Total KES {_money(total)}"),
    )


def _collect_cashbook(school, term, year):
    qs = (CashbookEntry.objects.filter(school=school)
          .order_by("-date", "-id"))
    if year:
        qs = qs.filter(date__year=year)
    rows, income, expense_total = [], 0.0, 0.0
    for entry in qs:
        amount = float(entry.amount or 0)
        if entry.entry_type == "income":
            income += amount
        else:
            expense_total += amount
        rows.append([
            _date(entry.date),
            entry.get_entry_type_display(),
            entry.category or "—",
            (entry.description or "—")[:70],
            entry.payment_method or "—",
            _money(amount),
        ])
    return (
        "Cashbook Report",
        ["Date", "Type", "Category", "Description", "Method", "Amount (KES)"],
        rows,
        _subtitle(year or "", f"Income KES {_money(income)}",
                  f"Expenses KES {_money(expense_total)}",
                  f"Balance KES {_money(income - expense_total)}"),
    )


def _collect_budgets(school, term, year):
    qs = Budget.objects.filter(school=school).order_by("-fiscal_year", "title")
    if year:
        qs = qs.filter(fiscal_year=year)
    rows = []
    for budget in qs:
        rows.append([
            budget.title,
            budget.fiscal_year,
            _money(budget.total_income_budget),
            _money(budget.total_expense_budget),
            _money(budget.net_budget()),
            budget.get_status_display(),
        ])
    return (
        "Budget Report",
        ["Budget", "Year", "Income Budget", "Expense Budget", "Net", "Status"],
        rows,
        _subtitle(year or "", f"{len(rows)} budgets"),
    )


def _collect_payroll(school, term, year):
    qs = (PayrollRecord.objects.filter(school=school)
          .select_related("user")
          .order_by("-year", "-month"))
    if year:
        qs = qs.filter(year=year)
    rows, gross, net = [], 0.0, 0.0
    for record in qs:
        gross += float(record.gross_salary or 0)
        net += float(record.net_salary or 0)
        rows.append([
            record.user.get_full_name() or record.user.username,
            f"{record.month:02d}/{record.year}",
            _money(record.gross_salary),
            _money(record.total_deductions),
            _money(record.net_salary),
            "Paid" if record.is_paid else "Pending",
        ])
    return (
        "Payroll Report",
        ["Staff", "Period", "Gross", "Deductions", "Net Pay", "Status"],
        rows,
        _subtitle(year or "", f"{len(rows)} payslips", f"Net KES {_money(net)}"),
    )


def _collect_methods(school, term, year):
    qs = Fee.objects.cash().filter(student__school=school)
    if term:
        qs = qs.filter(term=term)
    if year:
        qs = qs.filter(date_paid__year=year)
    rows, total = [], 0.0
    for row in (qs.values("payment_method")
                .annotate(total=Sum("amount"), count=Count("id"))
                .order_by("-total")):
        amount = float(row["total"] or 0)
        total += amount
        rows.append([row["payment_method"] or "Unknown", row["count"], _money(amount)])
    return (
        "Payment Methods Report",
        ["Method", "Transactions", "Total (KES)"],
        rows,
        _subtitle(term, year or "", f"Total KES {_money(total)}"),
    )


def _collect_income(school, term, year):
    year = year or timezone.now().year
    income = [0.0] * 12
    expenses = [0.0] * 12
    for paid, amount in (Fee.objects.filter(student__school=school,
                                             date_paid__year=year)
                         .values_list("date_paid", "amount")):
        income[paid.month - 1] += float(amount or 0)
    for date, amount in (Expense.objects.filter(school=school, date__year=year)
                         .values_list("date", "amount")):
        expenses[date.month - 1] += float(amount or 0)

    rows = []
    for index in range(12):
        rows.append([
            datetime.date(year, index + 1, 1).strftime("%b %Y"),
            _money(income[index]),
            _money(expenses[index]),
            _money(income[index] - expenses[index]),
        ])
    return (
        "Income vs Expenditure",
        ["Month", "Income", "Expenses", "Net"],
        rows,
        _subtitle(str(year), f"Income KES {_money(sum(income))}",
                  f"Expenses KES {_money(sum(expenses))}"),
    )


def _collect_ledger(school, term, year):
    """Chronological journal of raised invoices and received payments."""
    entries = []
    fees = (Fee.objects.filter(student__school=school)
            .select_related("student"))
    invoices = Invoice.objects.filter(school=school).select_related("student")
    if term:
        fees = fees.filter(term=term)
        invoices = invoices.filter(term=term)

    for fee in fees:
        entries.append((
            fee.date_paid,
            [
                _date(fee.date_paid),
                fee.student.name if fee.student else "—",
                fee.term or "—",
                "Payment",
                fee.payment_method or "—",
                f"Receipt #{fee.pk} · {fee.category or 'Fee'}",
                _money(fee.amount),
            ],
        ))
    for inv in invoices:
        entries.append((
            inv.created_at,
            [
                _date(inv.created_at),
                inv.student.name if inv.student else "—",
                inv.term or "—",
                "Invoice",
                "—",
                f"Invoice {inv.invoice_number or inv.pk}",
                _money(inv.grand_total),
            ],
        ))

    entries.sort(key=lambda item: item[0] or timezone.now(), reverse=True)
    rows = [row for _stamp, row in entries]
    return (
        "Finance Ledger",
        ["Date", "Student", "Term", "Type", "Method", "Description", "Amount"],
        rows,
        _subtitle(term, f"{len(rows)} entries"),
    )


def _collect_bank_accounts(school, term, year):
    rows, total = [], 0.0
    for account in BankAccount.objects.filter(school=school).order_by("name"):
        balance = float(account.balance or 0)
        total += balance
        rows.append([
            account.name,
            account.bank_name or "—",
            account.account_number or "—",
            account.branch or "—",
            _money(balance),
        ])
    return (
        "Bank Accounts Report",
        ["Account", "Bank", "Account No.", "Branch", "Balance"],
        rows,
        f"{len(rows)} accounts · Total KES {_money(total)}",
    )


# Registry: key -> (collector, report label, icon, tab permission key)
REPORTS = {
    "collections": (_collect_collections, "Fee Collections", "💵", "payments"),
    "receipts": (_collect_collections, "Receipt Register", "🧾", "receipt_history"),
    "invoices": (_collect_invoices, "Invoices Register", "🧾", "invoices"),
    "defaulters": (_collect_defaulters, "Fee Defaulters", "⚠️", "defaulters"),
    "class_summary": (_collect_class_summary, "Class Fee Summary", "🏫", "defaulters"),
    "students": (_collect_student_balances, "Student Fee Balances", "👨‍🎓", "students"),
    "fee_structure": (_collect_fee_structure, "Fee Structure", "💰", "fee_structure"),
    "expenses": (_collect_expenses, "Expenditure", "💸", "expenses"),
    "cashbook": (_collect_cashbook, "Cashbook", "📒", "cashbook"),
    "budgets": (_collect_budgets, "Budgets", "📋", "budgets"),
    "payroll": (_collect_payroll, "Payroll", "🧑‍💼", "payroll"),
    "methods": (_collect_methods, "Payment Methods", "💳", "methods"),
    "income": (_collect_income, "Income vs Expenditure", "📈", "income"),
    "ledger": (_collect_ledger, "Finance Ledger", "📒", "ledger"),
    "banks": (_collect_bank_accounts, "Bank Accounts", "🏦", "cashbook"),
}


def build_report_response(request, key, fmt):
    """Render a report-only PDF/Excel download for the accountant dashboard."""
    if not _can_export(request.user):
        return HttpResponse("Unauthorized", status=403)
    if key not in REPORTS or fmt not in ("pdf", "excel"):
        raise Http404("Unknown report")

    school = get_school(request.user) or getattr(request.user, "school", None)
    if school is None:
        return HttpResponse("No school is linked to your account.", status=400)

    collector, label, icon, _tab = REPORTS[key]
    term, year = _scope(request)
    # The receipt register keeps the tab's student/class filters.
    extra = {}
    if key in ("collections", "receipts"):
        extra = {
            "student_id": request.GET.get("student") or None,
            "class_name": request.GET.get("class") or None,
        }
    title, headers, rows, subtitle = collector(school, term, year, **extra)
    filename = f"{key}_report"

    if fmt == "excel":
        return _excel_response(
            title, headers, rows, filename, school=school, subtitle=subtitle)
    return _pdf_response(
        request, title, headers, rows, filename, school=school, subtitle=subtitle)


@login_required
def finance_report_export(request, key, fmt):
    return build_report_response(request, key, fmt)
