"""The single-page HR & Payroll workspace.

One persistent shell (``results/hr/workspace.html``) hosts twelve independent
workspaces. Every sidebar entry is a real URL, so a bookmark, a browser refresh
or a direct visit renders the shell with that workspace already in place; the
loader only swaps the central panel for in-app navigation.

All data below is school-scoped and read through the existing models — the
workspace never invents numbers and never duplicates the payroll engine.
"""

from __future__ import annotations

import calendar
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import render
from django.utils import timezone

from .models import (
    Contract,
    LeaveEntitlement,
    LeaveRequest,
    PayrollRecord,
    PayrollRun,
    SalaryAdvance,
    StaffDepartment,
    StaffRecord,
    StatutoryRule,
    SuggestionFeedback,
    contracts_without_completed_exit,
    staff_without_completed_exit,
)
from .views import get_school, require_perm

ZERO = Decimal("0.00")

NAV = [
    {"slug": "payroll-centre", "label": "Payroll Centre", "group": "Payroll", "icon": "wallet"},
    {"slug": "payroll-reports", "label": "Payroll Reports", "group": "Payroll", "icon": "chart"},
    {"slug": "earnings-deductions", "label": "Earnings & Deductions", "group": "Payroll", "icon": "coins"},
    {"slug": "benefits", "label": "Benefits", "group": "Payroll", "icon": "shield"},
    {"slug": "statutory-deductions", "label": "Statutory Deductions", "group": "Payroll", "icon": "landmark"},
    {"slug": "hr-dashboard", "label": "HR Dashboard", "group": "HR & Staff", "icon": "grid"},
    {"slug": "employees", "label": "Employees", "group": "HR & Staff", "icon": "users"},
    {"slug": "performance-reviews", "label": "Performance Reviews", "group": "HR & Staff", "icon": "target"},
    {"slug": "departments", "label": "Departments", "group": "HR & Staff", "icon": "building"},
    {"slug": "leave-management", "label": "Leave Management", "group": "HR & Staff", "icon": "calendar"},
    # Exit requests used to live in ERP & Operations > People. They are a people
    # process, so they belong beside leave, contracts and payroll.
    {"slug": "exits", "label": "Exit Requests", "group": "HR & Staff", "icon": "logout"},
    {"slug": "salary-advances", "label": "Salary Advances", "group": "HR & Staff", "icon": "cash"},
    {"slug": "suggestions-feedback", "label": "Suggestions & Feedback", "group": "HR & Staff", "icon": "chat"},
]

NAV_BY_SLUG = {item["slug"]: item for item in NAV}
DEFAULT_SLUG = "payroll-centre"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _money(value) -> Decimal:
    return value if value is not None else ZERO


def _existing_photo(person):
    """The record's photo field when its file exists, else ``None``."""
    from .avatars import _existing_image

    return _existing_image(getattr(person, "photo", None))


def _contracts(school):
    """Active contracts for the school, keyed by user id."""
    rows = contracts_without_completed_exit(school).select_related("user")
    return {row.user_id: row for row in rows}


def _kpi(label, value, note="", tone="", link=""):
    return {"label": label, "value": value, "note": note, "tone": tone, "link": link}


def _month_totals(school, year, month):
    totals = PayrollRecord.objects.filter(
        school=school, year=year, month=month,
    ).aggregate(
        gross=Sum("gross_salary"),
        deductions=Sum("total_deductions"),
        net=Sum("net_salary"),
    )
    return {key: _money(value) for key, value in totals.items()}


def _staff_rows(school, contracts, limit=30):
    """One row per active employee with their current contract facts."""
    rows = []
    staff = staff_without_completed_exit(school).order_by("name")[:limit]
    for member in staff:
        contract = contracts.get(member.user_id)
        rows.append({
            "staff_id": member.pk,
            "name": member.name,
            "payroll_number": member.payroll_number or "—",
            "payroll_number_raw": member.payroll_number or "",
            "role": member.get_role_display() if hasattr(member, "get_role_display") else member.role,
            "department": (getattr(contract, "department", "") or "Unassigned"),
            "job_title": (getattr(contract, "job_title", "") or ""),
            "status": "Active" if contract else "No active contract",
            "active": bool(contract),
            "photo": _existing_photo(member),
        })
    return rows


def _payroll_rows(school, year, month, contracts, limit=30):
    rows = []
    records = (
        PayrollRecord.objects.filter(school=school, year=year, month=month)
        .select_related("user", "payroll_run")
        .order_by("-net_salary")[:limit]
    )
    # The payroll number is owned by the staff record (one per employee), so
    # reading it there keeps the HR tables and the teacher profile in step.
    staff_by_user = {
        member.user_id: member
        for member in StaffRecord.objects.filter(
            school=school, user__isnull=False,
        ).only("id", "user_id", "payroll_number", "name")
    }
    for record in records:
        contract = contracts.get(record.user_id)
        member = staff_by_user.get(record.user_id)
        rows.append({
            "id": record.pk,
            "staff_id": member.pk if member else None,
            "employee": record.user.get_full_name() or record.user.username,
            "payroll_number": (member.payroll_number if member else "") or "—",
            "payroll_number_raw": (member.payroll_number if member else "") or "",
            "department": getattr(contract, "department", "") or "Unassigned",
            "basic": record.basic_salary,
            "gross": record.gross_salary,
            "deductions": record.total_deductions,
            "advance": record.sacco_loan,
            "net": record.net_salary,
            "paid": record.is_paid,
            "finalised": record.finalised_at,
            "has_pdf": bool(record.payslip_pdf),
        })
    return rows


# ---------------------------------------------------------------------------
# Workspaces
# ---------------------------------------------------------------------------

def _payroll_centre(school):
    now = timezone.now()
    contracts = _contracts(school)
    records = PayrollRecord.objects.filter(school=school, year=now.year, month=now.month)
    totals = _month_totals(school, now.year, now.month)
    total = records.count()
    paid = records.filter(is_paid=True).count()
    run = PayrollRun.objects.filter(school=school).order_by("-start_date", "-id").first()

    advances = SalaryAdvance.objects.filter(school=school, status="approved")
    advance_monthly = ZERO
    for advance in advances:
        if advance.installments:
            advance_monthly += advance.amount / Decimal(advance.installments)

    ready = sum(
        1 for contract in contracts.values()
        if contract.basic_salary and contract.basic_salary > 0
    )
    unready = max(len(contracts) - ready, 0)

    return {
        "title": "Payroll Centre",
        "subtitle": f"Run for {calendar.month_name[now.month]} {now.year}",
        "cards": [
            _kpi("Payroll period", f"{calendar.month_name[now.month]} {now.year}", f"{total} payslips in scope"),
            _kpi("Eligible employees", ready, f"{unready} contract(s) need salary details", "warn" if unready else ""),
            _kpi("Processed", paid, f"{max(total - paid, 0)} pending payment", "ok" if total == paid else ""),
            _kpi("Gross payroll", f"KES {totals['gross']:,.0f}", "This period"),
            _kpi("Deductions", f"KES {totals['deductions']:,.0f}", "Statutory + other"),
            _kpi("Net payroll", f"KES {totals['net']:,.0f}", f"Advance recovery KES {advance_monthly:,.0f}/month", "brand"),
        ],
        "run": run,
        "rule": StatutoryRule.for_period(school, timezone.localdate()),
        "rows": _payroll_rows(school, now.year, now.month, contracts),
        # Payroll numbers are issued here; the same figures feed the
        # Teachers & Staff directory and every teacher profile.
        "staff_numbers": _staff_rows(school, contracts, limit=200),
        "missing_payroll": staff_without_completed_exit(school).filter(
            Q(payroll_number="") | Q(payroll_number__isnull=True),
        ).count(),
        "readiness": {
            "ready": ready, "unready": unready,
            "advance_employees": advances.count(),
            "advance_monthly": advance_monthly,
        },
        "period": {"year": now.year, "month": now.month},
    }


def _payroll_reports(school):
    now = timezone.now()
    monthly = list(
        PayrollRecord.objects.filter(school=school)
        .values("year", "month")
        .annotate(gross=Sum("gross_salary"), deductions=Sum("total_deductions"), net=Sum("net_salary"), count=Count("id"))
        .order_by("-year", "-month")[:12]
    )
    for row in monthly:
        row["label"] = f"{calendar.month_name[row['month']]} {row['year']}"
    contracts = _contracts(school)
    dept = {}
    for record in PayrollRecord.objects.filter(school=school, year=now.year, month=now.month).only("user_id", "net_salary"):
        name = getattr(contracts.get(record.user_id), "department", "") or "Unassigned"
        bucket = dept.setdefault(name, {"label": name, "net": ZERO, "count": 0})
        bucket["net"] += record.net_salary
        bucket["count"] += 1
    ytd = _month_totals(school, now.year, now.month)
    return {
        "title": "Payroll Reports",
        "subtitle": "Expenditure, departmental cost and statutory position",
        "cards": [
            _kpi("Gross this period", f"KES {ytd['gross']:,.0f}", "All processed payslips"),
            _kpi("Net this period", f"KES {ytd['net']:,.0f}", "After deductions", "brand"),
            _kpi("Statutory liability", f"KES {ytd['deductions']:,.0f}", "PAYE + NSSF + SHIF"),
            _kpi("Departments", len(dept), "With payroll this period"),
        ],
        "monthly": monthly,
        "departments": sorted(dept.values(), key=lambda row: row["net"], reverse=True),
        "exports": [
            {"label": "Payroll report (print / PDF)", "url": "payroll_reports"},
            {"label": "Payroll runs", "url": "payroll_runs"},
        ],
    }


def _earnings_deductions(school):
    now = timezone.now()
    fields = [
        ("Basic salary", "basic_salary", "earning"),
        ("House allowance", "house_allowance", "earning"),
        ("Transport allowance", "transport_allow", "earning"),
        ("Medical allowance", "medical_allowance", "earning"),
        ("Other allowances", "other_allowances", "earning"),
        ("PAYE", "paye", "deduction"),
        ("NSSF", "nssf", "deduction"),
        ("SHIF / NHIF", "nhif", "deduction"),
        ("SACCO / loan", "sacco_loan", "deduction"),
        ("Other deductions", "other_deductions", "deduction"),
    ]
    records = PayrollRecord.objects.filter(school=school, year=now.year, month=now.month)
    components = []
    for label, field, kind in fields:
        amount = records.aggregate(total=Sum(field))["total"] or ZERO
        count = records.filter(**{f"{field}__gt": 0}).count()
        components.append({"label": label, "amount": amount, "count": count, "kind": kind})
    earnings = sum((row["amount"] for row in components if row["kind"] == "earning"), ZERO)
    deductions = sum((row["amount"] for row in components if row["kind"] == "deduction"), ZERO)
    return {
        "title": "Earnings & Deductions",
        "subtitle": "Every component that builds a payslip",
        "cards": [
            _kpi("Earnings components", sum(1 for row in components if row["kind"] == "earning"), "In this period"),
            _kpi("Deduction components", sum(1 for row in components if row["kind"] == "deduction"), "In this period"),
            _kpi("Total earnings", f"KES {earnings:,.0f}", "Before deductions", "brand"),
            _kpi("Total deductions", f"KES {deductions:,.0f}", "Statutory + other"),
        ],
        "components": components,
    }


def _benefits(school):
    now = timezone.now()
    records = PayrollRecord.objects.filter(school=school, year=now.year, month=now.month)
    lines = [
        ("Medical cover", "medical_allowance"),
        ("Housing support", "house_allowance"),
        ("Transport support", "transport_allow"),
        ("Other benefits", "other_allowances"),
    ]
    rows = []
    total = ZERO
    for label, field in lines:
        amount = records.aggregate(total=Sum(field))["total"] or ZERO
        total += amount
        rows.append({
            "label": label,
            "amount": amount,
            "employees": records.filter(**{f"{field}__gt": 0}).count(),
        })
    gross = records.aggregate(total=Sum("gross_salary"))["total"] or ZERO
    pct = round(total / gross * 100, 1) if gross else 0
    return {
        "title": "Benefits",
        "subtitle": "Employer and employee contributions in this payroll period",
        "cards": [
            _kpi("Benefit cost", f"KES {total:,.0f}", "This period", "brand"),
            _kpi("Employees covered", records.filter(Q(medical_allowance__gt=0) | Q(house_allowance__gt=0) | Q(transport_allow__gt=0) | Q(other_allowances__gt=0)).count(), f"of {records.count()} payslips"),
            _kpi("Share of payroll", f"{pct}%", "Benefits vs gross"),
            _kpi("Benefit lines", len(lines), "Configured as allowances"),
        ],
        "rows": rows,
    }


def _statutory(school):
    now = timezone.now()
    records = PayrollRecord.objects.filter(school=school)
    month = records.filter(year=now.year, month=now.month)
    lines = []
    for label, field in (("PAYE", "paye"), ("NSSF", "nssf"), ("SHIF / NHIF", "nhif")):
        lines.append({
            "label": label,
            "amount": month.aggregate(total=Sum(field))["total"] or ZERO,
            "employees": month.filter(**{f"{field}__gt": 0}).count(),
            "ytd": records.filter(year=now.year).aggregate(total=Sum(field))["total"] or ZERO,
        })
    trend = list(
        records.values("year", "month")
        .annotate(paye=Sum("paye"), nssf=Sum("nssf"), nhif=Sum("nhif"))
        .order_by("-year", "-month")[:6]
    )
    for row in trend:
        row["label"] = f"{calendar.month_name[row['month']]} {row['year']}"
        row["total"] = (row["paye"] or ZERO) + (row["nssf"] or ZERO) + (row["nhif"] or ZERO)
    return {
        "title": "Statutory Deductions",
        "subtitle": "PAYE, NSSF and SHIF as recorded on this period's payslips",
        "cards": [
            _kpi("PAYE this period", f"KES {lines[0]['amount']:,.0f}", lines[0]["employees"] and f"{lines[0]['employees']} employees"),
            _kpi("NSSF this period", f"KES {lines[1]['amount']:,.0f}", f"{lines[1]['employees']} employees"),
            _kpi("SHIF / NHIF this period", f"KES {lines[2]['amount']:,.0f}", f"{lines[2]['employees']} employees"),
            _kpi("Remitted YTD", f"KES {sum((row['ytd'] for row in lines), ZERO):,.0f}", f"Tax year {now.year}", "brand"),
        ],
        "lines": lines,
        "trend": trend,
        "rule": StatutoryRule.for_period(school, timezone.localdate()),
        "rules": list(
            StatutoryRule.objects.filter(school=school)
            .order_by("-effective_from", "-id")
        ),
        "note": "Amounts come from the payslips already calculated for each period. Change the statutory tables only by adding a new effective-dated rule set.",
    }


def _hr_dashboard(school):
    today = timezone.localdate()
    contracts = _contracts(school)
    on_leave = LeaveRequest.objects.filter(
        school=school, status="approved", start_date__lte=today, end_date__gte=today,
    ).select_related("user")
    expiring = Contract.objects.filter(
        school=school, is_active=True, end_date__isnull=False,
        end_date__gte=today, end_date__lte=today + timedelta(days=60),
    )
    now = timezone.now()
    pending_payroll = PayrollRecord.objects.filter(
        school=school, year=now.year, month=now.month, is_paid=False,
    ).count()
    dept = {}
    for contract in contracts.values():
        name = contract.department or "Unassigned"
        dept[name] = dept.get(name, 0) + 1
    return {
        "title": "HR Dashboard",
        "subtitle": "Workforce, availability and approvals at a glance",
        "cards": [
            _kpi("Active employees", len(contracts), "With an active contract"),
            _kpi("On leave today", on_leave.count(), "Approved leave covering today", "warn"),
            _kpi("Pending leave", LeaveRequest.objects.filter(school=school, status="pending").count(), "Awaiting approval"),
            _kpi("Pending advances", SalaryAdvance.objects.filter(school=school, status="pending").count(), "Awaiting decision"),
            _kpi("Payroll pending", pending_payroll, "Payslips not marked paid", "warn"),
            _kpi("Contracts expiring", expiring.count(), "Within 60 days", "warn"),
        ],
        "on_leave": on_leave[:12],
        "departments": sorted(
            ({"label": name, "count": count} for name, count in dept.items()),
            key=lambda row: row["count"], reverse=True,
        ),
        "recent_staff": StaffRecord.objects.filter(school=school).order_by("-created_at")[:8],
    }


def _employees(school, request):
    contracts = _contracts(school)
    query = (request.GET.get("q") or "").strip()
    staff = StaffRecord.objects.filter(school=school).order_by("name")
    if query:
        staff = staff.filter(
            Q(name__icontains=query) | Q(payroll_number__icontains=query)
            | Q(email__icontains=query)
        )
    page = Paginator(staff, 20).get_page(request.GET.get("page"))
    rows = []
    for member in page.object_list:
        contract = contracts.get(member.user_id)
        rows.append({
            "staff_id": member.pk,
            "name": member.name,
            "user": member.user,
            "payroll_number": member.payroll_number or "—",
            "payroll_number_raw": member.payroll_number or "",
            "department": getattr(contract, "department", "") or "Unassigned",
            "job_title": getattr(contract, "job_title", "") or "—",
            "status": "Active" if contract else "No active contract",
            "active": bool(contract),
            # Only a photo whose file really exists, so a row never shows a
            # broken image after an upload was deleted from the disk.
            "photo": _existing_photo(member),
            "started": getattr(contract, "start_date", None),
        })
    return {
        "title": "Employees",
        "subtitle": f"{StaffRecord.objects.filter(school=school).count()} staff records",
        "cards": [
            _kpi("Staff records", StaffRecord.objects.filter(school=school).count(), "Directory size"),
            _kpi("Active contracts", len(contracts), "Currently employed", "brand"),
            _kpi("Without contract", max(StaffRecord.objects.filter(school=school).count() - len(contracts), 0), "Need HR follow-up", "warn"),
            _kpi("Showing", len(rows), f"Page {page.number} of {page.paginator.num_pages}"),
        ],
        "rows": rows,
        "page": page,
        "query": query,
    }


def _performance(school):
    from modules.erp.models import StaffPerformanceReview

    reviews = StaffPerformanceReview.objects.filter(school=school).select_related("staff", "reviewed_by")
    latest = list(reviews.order_by("-review_date", "-id")[:20])
    ratings = {}
    for review in latest:
        key = review.get_overall_rating_display() if hasattr(review, "get_overall_rating_display") else (review.overall_rating or "Unrated")
        ratings[key] = ratings.get(key, 0) + 1
    return {
        "title": "Performance Reviews",
        "subtitle": "Appraisal outcomes and open cycles",
        "cards": [
            _kpi("Reviews recorded", reviews.count(), "All periods"),
            _kpi("Acknowledged", reviews.filter(staff_acknowledged=True).count(), "Signed off by staff", "ok"),
            _kpi("Awaiting acknowledgement", reviews.filter(staff_acknowledged=False).count(), "Follow-up needed", "warn"),
            _kpi("Latest period", latest[0].review_period if latest else "—", "Most recent review"),
        ],
        "rows": latest,
        "ratings": sorted(({"label": k, "count": v} for k, v in ratings.items()), key=lambda r: r["count"], reverse=True),
    }


def _departments(school):
    contracts = list(
        contracts_without_completed_exit(school)
        .only("department", "basic_salary")
    )
    stats = {}
    for contract in contracts:
        name = contract.department or "Unassigned"
        bucket = stats.setdefault(name, {"headcount": 0, "salary": ZERO})
        bucket["headcount"] += 1
        bucket["salary"] += contract.basic_salary or ZERO
    rows = list(
        StaffDepartment.objects.filter(school=school)
        .select_related("head").order_by("name")
    )
    # Headcount comes from the staff record (the same field the directory
    # edits), not only from payroll contracts, so an assignment is visible
    # here immediately even before payroll is set up.
    staff_counts = dict(
        StaffRecord.objects.filter(school=school, department__isnull=False)
        .values_list("department_id")
        .annotate(count=Count("id"))
    )
    for row in rows:
        bucket = stats.pop(row.name, {"headcount": 0, "salary": ZERO})
        row.headcount = staff_counts.get(row.pk, 0)
        row.monthly_cost = bucket["salary"]
    extra = [{"name": name, "head": None, "headcount": data["headcount"], "monthly_cost": data["salary"]} for name, data in stats.items()]
    total = sum((row.get("monthly_cost") if isinstance(row, dict) else row.monthly_cost for row in rows), ZERO) + sum((row["monthly_cost"] for row in extra), ZERO)
    assigned_staff = sum(row.headcount for row in rows)
    # Heads come from every staff login in the school (contract holders,
    # school admins and staff records with an account), so the picker is
    # never empty on a school that has people but few payroll contracts.
    from .models import User as _User

    staff_choices = list(
        _User.objects.filter(
            Q(contracts__school=school)
            | Q(schooladmin__school=school)
            | Q(staff_record__school=school)
        ).distinct().order_by("first_name", "username")
    )
    return {
        "title": "Departments",
        "subtitle": "Structure, heads and payroll cost",
        "staff_choices": staff_choices,
        "cards": [
            _kpi("Departments", len(rows) + len(extra), "Configured"),
            _kpi("Staff assigned", assigned_staff, "With a department"),
            _kpi("Monthly basic cost", f"KES {total:,.0f}", "Active contracts", "brand"),
            _kpi("Unassigned", stats.get("Unassigned", {}).get("headcount", 0), "Need a department", "warn" if stats.get("Unassigned") else ""),
        ],
        "rows": rows,
        "extra": extra,
    }


def _leave(school, request=None):
    """Leave policy, every staff member's balance, approvals and OffDuty.

    The policy days are the single source the staff portal reads; the staff
    table derives taken days from approved requests and OffDuty days from the
    attendance register, so no number here is stored twice.
    """
    from . import hr_leave

    today = timezone.localdate()
    year = today.year
    if request is not None:
        raw = (request.GET.get("year") or "").strip()
        if raw.isdigit() and 2000 <= int(raw) <= 2100:
            year = int(raw)

    pending = (
        LeaveRequest.objects.filter(school=school, status="pending")
        .select_related("user").order_by("-created_at")
    )
    on_leave = LeaveRequest.objects.filter(
        school=school, status="approved", start_date__lte=today, end_date__gte=today,
    ).select_related("user")
    summary = hr_leave.staff_leave_rows(school, year)
    configured = hr_leave.configured_entitlements(school, year)
    policy = [
        {"key": key, "label": label, "days": days}
        for key, label, days in hr_leave.leave_types(school, year)
    ]
    return {
        "title": "Leave Management",
        "subtitle": "Policy days, staff balances, approvals and OffDuty",
        "cards": [
            _kpi("Pending applications", pending.count(), "Awaiting a decision", "warn"),
            _kpi("On leave today", on_leave.count(), "Approved cover", "brand"),
            _kpi("Days off-duty", summary["offduty_total"], f"Recorded in {year}", "ok"),
            _kpi("Leave types", len(policy), f"Policy for {year}"),
        ],
        "pending": pending[:15],
        "on_leave": on_leave[:15],
        "summary": summary,
        "staff_total": len(summary["rows"]),
        "policy": policy,
        "policy_configured": bool(configured),
        "offduty": hr_leave.offduty_register(school, year),
        "year": year,
    }


@login_required
@require_perm("can_manage_hr")
def hr_leave_policy(request):
    """Save the school's leave days for the year — one row per leave type."""
    from django.contrib import messages
    from django.shortcuts import redirect
    from django.urls import reverse

    workspace = reverse("hr_workspace_slug", args=["leave-management"])
    if request.method != "POST":
        return redirect(workspace)
    school = get_school(request.user)
    if school is None:
        messages.error(request, "Choose a school before setting leave days.")
        return redirect(workspace)

    today = timezone.localdate()
    raw_year = (request.POST.get("year") or "").strip()
    year = int(raw_year) if raw_year.isdigit() and 2000 <= int(raw_year) <= 2100 else today.year

    saved = 0
    for key, _label in LeaveRequest.LEAVE_TYPE_CHOICES:
        raw = request.POST.get(f"days_{key}")
        if raw is None:
            continue
        try:
            days = max(int(raw), 0)
        except (TypeError, ValueError):
            continue
        LeaveEntitlement.objects.update_or_create(
            school=school, leave_type=key, year=year,
            defaults={"days": days},
        )
        saved += 1

    messages.success(
        request,
        f"Leave days saved for {year}: {saved} leave type{'' if saved == 1 else 's'}.",
    )
    return redirect(f"{workspace}?year={year}")


def _advances(school):
    advances = list(SalaryAdvance.objects.filter(school=school).select_related("user", "decided_by").order_by("-requested_at"))
    pending = [row for row in advances if row.status == "pending"]
    approved = [row for row in advances if row.status == "approved"]
    outstanding = sum((row.amount for row in approved), ZERO)
    monthly = ZERO
    for row in approved:
        if row.installments:
            monthly += row.amount / Decimal(row.installments)
    rows = []
    for row in advances[:25]:
        inst = row.installments or 1
        rows.append({
            "employee": row.user.get_full_name() or row.user.username,
            "amount": row.amount,
            "installments": inst,
            "monthly": row.amount / Decimal(inst),
            "status": row.get_status_display(),
            "requested": row.requested_at,
        })
    return {
        "title": "Salary Advances",
        "subtitle": "Applications, approvals and monthly recovery",
        "cards": [
            _kpi("Pending applications", len(pending), "Awaiting approval", "warn"),
            _kpi("Approved advances", len(approved), "In recovery", "brand"),
            _kpi("Outstanding value", f"KES {outstanding:,.0f}", "Approved amount"),
            _kpi("Recovery per month", f"KES {monthly:,.0f}", "Scheduled instalments"),
        ],
        "rows": rows,
    }


def _feedback(school):
    rows = SuggestionFeedback.objects.filter(school=school).select_related("submitted_by", "assigned_to")
    by_status = list(rows.values("status").annotate(count=Count("id")).order_by("-count"))
    by_kind = list(rows.values("kind").annotate(count=Count("id")).order_by("-count"))
    return {
        "title": "Suggestions & Feedback",
        "subtitle": "Confidential submissions and their handling",
        "cards": [
            _kpi("Open submissions", rows.exclude(status__in=["resolved", "closed"]).count(), "Need a response", "warn"),
            _kpi("Resolved", rows.filter(status__in=["resolved", "closed"]).count(), "Closed cases", "ok"),
            _kpi("Unassigned", rows.filter(assigned_to__isnull=True).count(), "Awaiting an officer"),
            _kpi("Total", rows.count(), "All time"),
        ],
        "rows": rows.order_by("-created_at")[:20],
        "by_status": by_status,
        "by_kind": by_kind,
    }


def _exit_staff_choices(school):
    """Everyone this school can start an exit request for.

    Reads ``StaffRecord`` (the HR registry), not the legacy ``Staff`` table,
    which is empty — that empty table is why the Employee dropdown showed
    nobody. Records without a login are included too: a staff member can
    leave before ever being given an account.
    """
    if school is None:
        return StaffRecord.objects.none()
    from .models import sync_teachers_to_staff

    sync_teachers_to_staff(school)
    return staff_without_completed_exit(school).select_related(
        "user", "teacher"
    ).order_by("name")


def _exits(school, request):
    """Staff exits: who is leaving, what the exit interview said, clearance.

    The rows are the same ``ExitRequest`` records the ERP People tab used to
    own; submitting, approving and completing keep their own POST endpoints
    (``hr_exit_add`` / ``hr_exit_approve`` / ``hr_exit_complete``).
    """
    from modules.erp.models import ExitRequest

    rows = (ExitRequest.objects.filter(school=school)
            .select_related("staff__user", "approved_by"))
    status = (request.GET.get("status") or "").strip()
    if status in dict(ExitRequest.STATUS_CHOICES):
        rows = rows.filter(status=status)
    live = rows.exclude(status__in=["completed", "rejected"])
    return {
        "title": "Exit Requests",
        "subtitle": "Resignations, contract ends and clearance — one register",
        "cards": [
            _kpi("In progress", live.count(), "Not yet closed", "warn"),
            _kpi("Awaiting approval", rows.filter(status="submitted").count(),
                 "Needs a decision", "warn"),
            _kpi("Clearance pending", rows.filter(status="clearance_pending").count(),
                 "Handover to finish"),
            _kpi("Completed", rows.filter(status="completed").count(), "Closed this year", "ok"),
        ],
        "rows": rows.order_by("-created_at")[:50],
        "status": status,
        "status_choices": ExitRequest.STATUS_CHOICES,
        "exit_types": ExitRequest.EXIT_TYPE_CHOICES,
        # The employee list is the same staff registry the contracts and
        # payroll pages use (StaffRecord). Teachers are synced in first, so a
        # teacher who joined this term is still offered here.
        "staff_choices": _exit_staff_choices(school),
    }


BUILDERS = {
    "payroll-centre": lambda school, request: _payroll_centre(school),
    "payroll-reports": lambda school, request: _payroll_reports(school),
    "earnings-deductions": lambda school, request: _earnings_deductions(school),
    "benefits": lambda school, request: _benefits(school),
    "statutory-deductions": lambda school, request: _statutory(school),
    "hr-dashboard": lambda school, request: _hr_dashboard(school),
    "employees": _employees,
    "performance-reviews": lambda school, request: _performance(school),
    "departments": lambda school, request: _departments(school),
    "leave-management": _leave,
    "exits": _exits,
    "salary-advances": lambda school, request: _advances(school),
    "suggestions-feedback": lambda school, request: _feedback(school),
}


def _alerts(school):
    """The action centre: real pending work, each pointing at its workspace."""
    now = timezone.now()
    alerts = []
    leave = LeaveRequest.objects.filter(school=school, status="pending").count()
    if leave:
        alerts.append({"label": f"{leave} leave application(s) awaiting a decision", "slug": "leave-management"})
    advances = SalaryAdvance.objects.filter(school=school, status="pending").count()
    if advances:
        alerts.append({"label": f"{advances} salary advance request(s) pending", "slug": "salary-advances"})
    unpaid = PayrollRecord.objects.filter(
        school=school, year=now.year, month=now.month, is_paid=False,
    ).count()
    if unpaid:
        alerts.append({"label": f"{unpaid} payslip(s) not marked paid this period", "slug": "payroll-centre"})
    open_feedback = SuggestionFeedback.objects.filter(school=school).exclude(status__in=["resolved", "closed"]).count()
    if open_feedback:
        alerts.append({"label": f"{open_feedback} feedback submission(s) open", "slug": "suggestions-feedback"})
    return alerts


def build_workspace(request, slug):
    school = get_school(request.user)
    if school is None:
        raise Http404("HR workspaces are only available inside a school.")
    context = BUILDERS[slug](school, request)
    context.update({
        "slug": slug,
        "nav": NAV,
        "groups": ["Payroll", "HR & Staff"],
        "workspace": NAV_BY_SLUG[slug],
        "school": school,
        "alerts": _alerts(school),
    })
    return context


@login_required
@require_perm("can_manage_hr")
def hr_workspace(request, slug=DEFAULT_SLUG):
    if slug not in NAV_BY_SLUG:
        raise Http404("Unknown HR workspace")
    context = build_workspace(request, slug)
    # A fragment is only ever served to the in-app loader. A URL that merely
    # carries ?panel=1 — a refresh after an in-app fetch, a bookmark, or a
    # redirect that preserved the query string — still gets the full designed
    # shell, otherwise the visitor lands on a bare, unstyled panel.
    is_fetch = (
        request.headers.get("X-HR-Panel") == "1"
        or request.headers.get("X-Requested-With") == "fetch"
    )
    if request.GET.get("panel") == "1" and not is_fetch and request.method == "GET":
        from django.shortcuts import redirect

        query = request.GET.copy()
        query.pop("panel", None)
        target = request.path + (f"?{query.urlencode()}" if query else "")
        return redirect(target)
    partial = request.GET.get("panel") == "1" and is_fetch
    if request.method == "POST":
        # Workspaces never mutate on the shell endpoint; actions keep their own
        # URLs so CSRF, permissions and redirects stay exactly as before.
        from django.http import HttpResponseNotAllowed
        return HttpResponseNotAllowed(["GET"])
    template = "results/hr/workspaces/_panel.html" if partial else "results/hr/workspace.html"
    response = render(request, template, context)
    response["Vary"] = "X-HR-Panel"
    return response
