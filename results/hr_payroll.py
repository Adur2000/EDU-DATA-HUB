"""Automated payroll: salary structure, statutory tables, payslips, PDFs.

The HR workspaces promise that payroll runs itself. This module is the engine
behind that promise — it is the only place that turns a contract's basic
salary into a complete payslip:

* **Salary structure** — allowances come from the active ``StatutoryRule``
  (a percentage house allowance plus fixed transport/medical amounts), so no
  one types them per employee.
* **Statutory deductions** — PAYE bands, personal relief, NSSF, SHIF and the
  housing levy are computed from the same effective-dated rule set.
* **Salary advances** — an approved advance is recovered automatically in
  instalments; the recovered amount is reversed before a recalculation so a
  payslip is never charged twice.
* **Finalisation** — closing a run numbers the payment, renders every payslip
  to PDF, stores it on the record and files a notification with the totals.

Everything is school-scoped: a contract, advance or payment record from
another school is never read, and the rule set is chosen per school.
"""

from __future__ import annotations

import base64
import calendar
import os
import uuid
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from io import BytesIO

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Sum
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from xhtml2pdf import pisa

from .models import (
    Contract,
    Notification,
    PayrollRecord,
    SalaryAdvance,
    StaffRecord,
    StatutoryRule,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

EARNING_LABELS = {
    "basic_salary": "Basic Salary",
    "house_allowance": "House Allowance",
    "transport_allow": "Transport Allowance",
    "medical_allowance": "Medical Allowance",
    "other_allowances": "Other Allowances",
}


# ---------------------------------------------------------------------------
# Money helpers
# ---------------------------------------------------------------------------

def _dec(value):
    if value in (None, ""):
        return ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return ZERO


def _q(value):
    return _dec(value).quantize(CENT, rounding=ROUND_HALF_UP)


def amount_in_words(amount) -> str:
    """Spell a shilling amount the way the payslip's net-pay card reads."""
    value = int(_q(amount))
    if value == 0:
        return "Zero Shillings Only"

    ones = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
            "Eight", "Nine", "Ten", "Eleven", "Twelve", "Thirteen",
            "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen",
            "Nineteen")
    tens = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty",
            "Seventy", "Eighty", "Ninety")

    def under_thousand(n):
        words = []
        if n >= 100:
            words.append(f"{ones[n // 100]} Hundred")
            n %= 100
        if n >= 20:
            words.append(tens[n // 10])
            n %= 10
        if n:
            words.append(ones[n])
        return " ".join(words)

    scales = (
        (1_000_000_000, "Billion"),
        (1_000_000, "Million"),
        (1_000, "Thousand"),
    )
    words = []
    remainder = value
    for size, label in scales:
        if remainder >= size:
            chunk, remainder = divmod(remainder, size)
            words.append(f"{under_thousand(chunk)} {label}")
    if remainder:
        words.append(under_thousand(remainder))
    return "Kenya Shillings " + " ".join(words) + " Only"


# ---------------------------------------------------------------------------
# Statutory computation
# ---------------------------------------------------------------------------

def compute_statutory(gross, rule=None) -> dict:
    """PAYE, NSSF, SHIF and housing levy for a gross monthly pay.

    Reads the rule set's effective-dated tables; with no rule set at all the
    platform defaults are used, so a brand-new school still gets a complete
    statutory calculation on its first run.
    """
    gross = _q(gross)
    if gross <= 0:
        return {"paye": ZERO, "nssf": ZERO, "shif": ZERO, "housing_levy": ZERO}

    bands = (rule.effective_paye_bands if rule
             else StatutoryRule.DEFAULT_PAYE_BANDS)
    relief = (rule.personal_relief if rule
              else StatutoryRule.DEFAULT_PERSONAL_RELIEF)
    nssf_rate = rule.nssf_rate if rule else StatutoryRule.DEFAULT_NSSF_RATE
    nssf_ceiling = (rule.nssf_ceiling if rule
                    else StatutoryRule.DEFAULT_NSSF_CEILING)
    shif_rate = rule.shif_rate if rule else StatutoryRule.DEFAULT_SHIF_RATE
    levy_rate = (rule.housing_levy_rate if rule
                 else StatutoryRule.DEFAULT_HOUSING_LEVY_RATE)

    # PAYE: walk the monthly bands slice by slice.
    paye = ZERO
    lower = ZERO
    for band in bands:
        upper = band.get("up_to")
        rate = _dec(band.get("rate")) / Decimal("100")
        top = _dec(upper) if upper not in (None, "") else gross
        if gross > lower:
            slice_amount = min(gross, top) - lower
            if slice_amount > 0:
                paye += slice_amount * rate
        lower = top
        if upper in (None, ""):
            break
    paye = max(paye - _dec(relief), ZERO)

    pensionable = min(gross, _dec(nssf_ceiling)) if _dec(nssf_ceiling) > 0 else gross
    nssf = pensionable * _dec(nssf_rate) / Decimal("100")
    shif = gross * _dec(shif_rate) / Decimal("100")
    levy = gross * _dec(levy_rate) / Decimal("100")

    return {
        "paye": _q(paye),
        "nssf": _q(nssf),
        "shif": _q(shif),
        "housing_levy": _q(levy),
    }


def advance_instalment(advance) -> Decimal:
    """The amount this advance should recover this month."""
    instalments = max(int(advance.installments or 1), 1)
    scheduled = _q(_dec(advance.amount) / Decimal(instalments))
    return min(scheduled, _q(advance.outstanding))


def _reverse_recovered_advances(record):
    """Undo the recoveries a previous calculation wrote on this payslip.

    Recalculating must be idempotent: without this, each recalculation would
    charge the employee another instalment.
    """
    changed = []
    for line in record.deductions_breakdown or []:
        advance_id = line.get("advance_id")
        amount = _dec(line.get("amount"))
        if not advance_id or amount <= 0:
            continue
        advance = SalaryAdvance.objects.filter(pk=advance_id).first()
        if advance is None:
            continue
        advance.repaid_amount = max(
            _dec(advance.repaid_amount) - amount, ZERO)
        if advance.status == "repaid" and advance.repaid_amount < advance.amount:
            advance.status = "approved"
        advance.save(update_fields=["repaid_amount", "status"])
        changed.append(advance)
    return changed


def _recover_advances(record, advances):
    """Deduct this month's instalments and record what was recovered."""
    recovered_lines = []
    total = ZERO
    for advance in advances:
        # A recalculation has just reversed the previous instalment in the
        # database; refresh so the same object is not charged twice.
        advance.refresh_from_db(fields=["repaid_amount", "status"])
        if advance.status != "approved":
            continue
        take = advance_instalment(advance)
        if take <= 0:
            continue
        advance.repaid_amount = _dec(advance.repaid_amount) + take
        if advance.repaid_amount >= advance.amount:
            advance.repaid_amount = advance.amount
            advance.status = "repaid"
        advance.save(update_fields=["repaid_amount", "status"])
        recovered_lines.append({
            "label": "Salary Advance Instalment",
            "amount": str(take),
            "advance_id": advance.pk,
        })
        total += take
    return total, recovered_lines


# ---------------------------------------------------------------------------
# Building a payslip
# ---------------------------------------------------------------------------

def apply_structure(record, contract, rule, advances=None, save=True):
    """Fill every earnings and deduction line from the rule set.

    ``contract`` supplies the basic salary; ``rule`` supplies allowances and
    statutory tables. ``advances`` are the employee's approved advances.
    """
    basic = _dec(contract.basic_salary if contract else record.basic_salary)
    if basic <= 0:
        return record

    house = basic * _dec(rule.house_allowance_rate) / Decimal("100") if rule else ZERO
    transport = _dec(rule.transport_allowance) if rule else ZERO
    medical = _dec(rule.medical_allowance) if rule else ZERO

    record.basic_salary = _q(basic)
    record.house_allowance = _q(house)
    record.transport_allow = _q(transport)
    record.medical_allowance = _q(medical)

    gross = _q(
        record.basic_salary + record.house_allowance
        + record.transport_allow + record.medical_allowance
        + _dec(record.other_allowances)
    )
    record.gross_salary = gross
    statutory = compute_statutory(gross, rule)
    record.nhif = statutory["shif"]
    record.nssf = statutory["nssf"]
    record.paye = statutory["paye"]
    record.other_deductions = statutory["housing_levy"]

    _reverse_recovered_advances(record)
    recovered_total, recovered_lines = _recover_advances(
        record, advances or [])
    record.sacco_loan = _q(recovered_total)

    earnings = []
    for field, label in EARNING_LABELS.items():
        amount = _dec(getattr(record, field))
        if amount > 0:
            earnings.append({"label": label, "amount": str(_q(amount))})

    deductions = []
    if record.paye > 0:
        deductions.append({"label": "PAYE", "amount": str(_q(record.paye))})
    if record.nssf > 0:
        deductions.append({
            "label": "NSSF (Employee)", "amount": str(_q(record.nssf))})
    if record.nhif > 0:
        deductions.append({
            "label": "SHIF (Employee)", "amount": str(_q(record.nhif))})
    if record.other_deductions > 0:
        deductions.append({
            "label": "Housing Levy",
            "amount": str(_q(record.other_deductions))})
    deductions.extend(recovered_lines)

    record.earnings_breakdown = earnings
    record.deductions_breakdown = deductions
    if rule is not None:
        record.statutory_rule = rule
    if save:
        record.calculate_and_save()
    return record


def _active_advances(school, user):
    return list(
        SalaryAdvance.objects.filter(
            school=school, user=user, status="approved",
        ).order_by("requested_at", "id")
    )


def _contract_basic(contract):
    return _dec(contract.basic_salary) if contract else ZERO


def calculate_run(run, user=None, rule=None):
    """Calculate (or recalculate) every payslip in a payroll run.

    Every active contract with a salary gets a payslip; contracts without a
    salary are reported as skipped instead of receiving a zero slip. Payslips
    in a closed run are left untouched. Returns a summary dict for messages.
    """
    school = run.school
    period_end = run.end_date
    rule = rule or StatutoryRule.for_period(school, period_end)
    contracts = (
        Contract.objects.filter(school=school, is_active=True)
        .select_related("user")
        .order_by("id")
    )
    stats = {
        "created": 0, "updated": 0, "locked": 0, "skipped": 0,
        "gross": ZERO, "net": ZERO, "rule": rule,
    }
    with transaction.atomic():
        for contract in contracts:
            if _contract_basic(contract) <= 0:
                stats["skipped"] += 1
                continue
            record, created = PayrollRecord.objects.get_or_create(
                user=contract.user, school=school,
                month=period_end.month, year=period_end.year,
                defaults={
                    "payroll_run": run,
                    "created_by": user,
                    "payment_mode": "Bank Transfer",
                },
            )
            if record.payroll_run_id and record.payroll_run.is_closed:
                stats["locked"] += 1
                continue
            if record.payroll_run_id != run.pk:
                record.payroll_run = run
            advances = _active_advances(school, contract.user)
            apply_structure(record, contract, rule, advances)
            stats["created" if created else "updated"] += 1
            stats["gross"] += record.gross_salary
            stats["net"] += record.net_salary
    return stats


def calculate_period(school, year, month, user=None):
    """Calculate payslips for a month without requiring a run record."""
    rule = StatutoryRule.for_period(school, date(year, month, 1))
    contracts = (
        Contract.objects.filter(school=school, is_active=True)
        .select_related("user").order_by("id")
    )
    stats = {"created": 0, "updated": 0, "locked": 0, "skipped": 0,
             "gross": ZERO, "net": ZERO, "rule": rule}
    with transaction.atomic():
        for contract in contracts:
            if _contract_basic(contract) <= 0:
                stats["skipped"] += 1
                continue
            record, created = PayrollRecord.objects.get_or_create(
                user=contract.user, school=school, month=month, year=year,
                defaults={"created_by": user, "payment_mode": "Bank Transfer"},
            )
            if record.payroll_run_id and record.payroll_run.is_closed:
                stats["locked"] += 1
                continue
            apply_structure(record, contract, rule,
                            _active_advances(school, contract.user))
            stats["created" if created else "updated"] += 1
            stats["gross"] += record.gross_salary
            stats["net"] += record.net_salary
    return stats


# ---------------------------------------------------------------------------
# Payslip presentation
# ---------------------------------------------------------------------------

def stock_lines(record):
    """Line items for a record that predates the breakdown columns."""
    earnings = [
        {"label": label, "amount": str(_q(getattr(record, field)))}
        for field, label in EARNING_LABELS.items()
        if _dec(getattr(record, field)) > 0
    ]
    deductions = []
    for field, label in (("paye", "PAYE"), ("nssf", "NSSF (Employee)"),
                         ("nhif", "SHIF (Employee)"),
                         ("sacco_loan", "Salary Advance Instalment"),
                         ("other_deductions", "Other Deductions")):
        amount = _dec(getattr(record, field))
        if amount > 0:
            deductions.append({"label": label, "amount": str(_q(amount))})
    return earnings, deductions


def payslip_lines(record):
    earnings = record.earnings_breakdown or []
    deductions = record.deductions_breakdown or []
    if not earnings or not deductions:
        stock_earnings, stock_deductions = stock_lines(record)
        earnings = earnings or stock_earnings
        deductions = deductions or stock_deductions
    return earnings, deductions


def _verification_code(record):
    if not record.verification_code:
        record.verification_code = uuid.uuid4().hex[:12].upper()
        record.save(update_fields=["verification_code"])
    return record.verification_code


def verify_url(record, request=None):
    path = reverse("payslip_verify", args=[_verification_code(record)])
    if request is not None:
        return request.build_absolute_uri(path)
    base = (getattr(settings, "SITE_BASE_URL", "") or "").rstrip("/")
    if not base:
        hosts = [h for h in getattr(settings, "ALLOWED_HOSTS", [])
                 if h and h != "*"]
        if hosts:
            base = "https://" + hosts[0].lstrip(".")
    return f"{base}{path}" if base else path


def _qr_src(record, request=None, pdf_mode=False):
    """QR image for the verification link, as a data URI or a PDF file path."""
    import qrcode

    url = verify_url(record, request)
    image = qrcode.make(url)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    payload = buffer.getvalue()
    if pdf_mode:
        directory = os.path.join(settings.MEDIA_ROOT, "payslips")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"qr-{record.verification_code}.png")
        with open(path, "wb") as handle:
            handle.write(payload)
        return path
    return "data:image/png;base64," + base64.b64encode(payload).decode()


def _staff_for(record):
    staff = (
        StaffRecord.objects
        .filter(school=record.school, user=record.user)
        .select_related("teacher")
        .first()
    )
    if staff is None:
        # A manually added staff row may only be linked by email.
        email = getattr(record.user, "email", "") or ""
        if email:
            staff = (
                StaffRecord.objects
                .filter(school=record.school, email__iexact=email)
                .select_related("teacher")
                .first()
            )
    return staff


def _contract_for(record):
    return (
        Contract.objects
        .filter(school=record.school, user=record.user)
        .order_by("-is_active", "-start_date", "-id")
        .first()
    )


HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam"}


def _initial(name):
    """First letter of a real name, ignoring titles such as "Mr."."""
    for word in (name or "").replace(".", " ").split():
        if word.lower() not in HONORIFICS:
            return word[0].upper()
    return "?"


def payslip_context(record, request=None, pdf_mode=False):
    """Everything the payslip template needs, for both screen and PDF."""
    staff = _staff_for(record)
    contract = _contract_for(record)
    earnings, deductions = payslip_lines(record)

    # The payslip belongs to the school, so it carries the school's own logo
    # and contact details — never the platform's control-tower branding.
    school = record.school
    logo_src = ""
    if school.logo:
        try:
            if pdf_mode:
                path = school.logo.path
                if os.path.exists(path):
                    logo_src = path
            elif school.logo.storage.exists(school.logo.name):
                with school.logo.open("rb") as handle:
                    payload = handle.read()
                suffix = os.path.splitext(school.logo.name)[1].lower()
                mime = "image/png" if suffix == ".png" else "image/jpeg"
                logo_src = (
                    f"data:{mime};base64,"
                    + base64.b64encode(payload).decode()
                )
        except (ValueError, OSError):
            logo_src = ""

    photo_src = ""
    if staff is not None and staff.photo:
        try:
            if pdf_mode:
                path = staff.photo.path
                if os.path.exists(path):
                    photo_src = path
            elif staff.photo.storage.exists(staff.photo.name):
                # Inline the file so the slip never shows a broken image when
                # media is served from another host (or not served at all).
                with staff.photo.open("rb") as handle:
                    payload = handle.read()
                suffix = os.path.splitext(staff.photo.name)[1].lower()
                mime = "image/png" if suffix == ".png" else "image/jpeg"
                photo_src = (
                    f"data:{mime};base64,"
                    + base64.b64encode(payload).decode()
                )
        except (ValueError, OSError):
            photo_src = ""

    period_end = date(record.year, record.month,
                      calendar.monthrange(record.year, record.month)[1])
    payment_date = record.paid_at or record.finalised_at
    if record.is_paid:
        status_label, status_tone = "Completed", "ok"
    elif record.finalised_at:
        status_label, status_tone = "Finalised · Awaiting Payment", "info"
    else:
        status_label, status_tone = "Draft", "wait"

    return {
        "record": record,
        "staff": staff,
        "contract": contract,
        "earnings": earnings,
        "deductions": deductions,
        "month_name": calendar.month_name[record.month],
        "period_label": f"{calendar.month_name[record.month]} {record.year}",
        "period_range": (
            f"01 – {period_end.day:02d} "
            f"{calendar.month_abbr[record.month]} {record.year}"),
        "employee_name": (
            (staff.name if staff else "")
            or record.user.get_full_name() or record.user.username),
        "employee_initial": _initial(
            (staff.name if staff else "")
            or record.user.get_full_name() or record.user.username),
        "school_name": school.name,
        "school_address": (school.address or "").strip(),
        "school_phone": (school.phone or "").strip(),
        "school_email": (school.email or "").strip(),
        "job_title": getattr(contract, "job_title", "") or (
            staff.get_role_display() if staff else ""),
        "department": getattr(contract, "department", "") or "—",
        "payroll_number": (staff.payroll_number if staff else "") or "—",
        "employment_status": (
            "Active" if (contract and contract.is_active) else "—"),
        "payment_date": payment_date,
        "payment_mode": record.payment_mode or "Bank Transfer",
        "payment_reference": record.payment_reference or "—",
        "status_label": status_label,
        "status_tone": status_tone,
        "net_in_words": amount_in_words(record.net_salary),
        "logo_src": logo_src,
        "photo_src": photo_src,
        "qr_src": _qr_src(record, request, pdf_mode=pdf_mode),
        "pdf_mode": pdf_mode,
        "generated_on": timezone.localdate(),
    }


def payslip_html(record, request=None, pdf_mode=False):
    return render_to_string(
        "results/payslip.html",
        payslip_context(record, request=request, pdf_mode=pdf_mode),
    )


def payslip_pdf_bytes(record, request=None):
    """Render one payslip to PDF bytes (used for download and finalisation)."""
    html = payslip_html(record, request=request, pdf_mode=True)
    buffer = BytesIO()
    result = pisa.CreatePDF(html, dest=buffer, encoding="utf-8")
    if result.err:
        raise RuntimeError(
            f"Could not render the payslip PDF for record {record.pk}.")
    return buffer.getvalue()


def store_payslip_pdf(record, request=None):
    """Render and attach the payslip PDF to its record."""
    pdf = payslip_pdf_bytes(record, request=request)
    filename = f"payslip-{_verification_code(record)}.pdf"
    record.payslip_pdf.save(filename, ContentFile(pdf), save=True)
    return record.payslip_pdf


# ---------------------------------------------------------------------------
# Finalisation
# ---------------------------------------------------------------------------

def finalise_run(run, user=None):
    """Lock the run, issue numbered payslips and notify the school.

    Safe to call twice: a payslip that already has a PDF and finalisation
    stamp is not regenerated, and closing an already closed run does nothing.
    """
    if run.is_closed and run.finalised_at:
        return {"generated": 0, "already": run.records.count()}

    generated = 0
    already = 0
    with transaction.atomic():
        records = run.records.select_related("user", "school").order_by("id")
        for record in records:
            updates = []
            if not record.payment_reference:
                record.payment_reference = (
                    f"MP{run.end_date:%Y%m%d}{record.pk:06d}")
                updates.append("payment_reference")
            if not record.verification_code:
                record.verification_code = uuid.uuid4().hex[:12].upper()
                updates.append("verification_code")
            if record.finalised_at is None:
                record.finalised_at = timezone.now()
                updates.append("finalised_at")
            if updates:
                record.save(update_fields=updates)
            if not record.payslip_pdf:
                store_payslip_pdf(record)
                generated += 1
            else:
                already += 1
        run.is_closed = True
        run.finalised_at = timezone.now()
        run.finalised_by = user
        run.save(update_fields=["is_closed", "finalised_at", "finalised_by"])

        totals = run.records.aggregate(
            gross=Sum("gross_salary"), net=Sum("net_salary"))
        Notification.objects.create(
            school=run.school,
            actor=user,
            message=(
                f"Payroll \"{run.name}\" finalised — {run.records.count()} "
                f"payslip(s) issued, net pay KES "
                f"{_dec(totals['net']):,.2f}. Payslips are ready to download."
            ),
        )
    return {"generated": generated, "already": already}


def mark_record_paid(record):
    """Stamp payment details on a payslip without touching its money lines."""
    if not record.verification_code:
        record.verification_code = uuid.uuid4().hex[:12].upper()
    if not record.payment_reference:
        record.payment_reference = (
            f"MP{timezone.localdate():%Y%m%d}{record.pk:06d}")
    record.is_paid = True
    record.paid_at = timezone.now()
    record.save(update_fields=[
        "verification_code", "payment_reference", "is_paid", "paid_at"])
    return record


def public_payslip_summary(code):
    """Minimal, non-sensitive facts behind a scanned payslip QR code."""
    record = (
        PayrollRecord.objects
        .filter(verification_code=code)
        .select_related("school", "user")
        .first()
    )
    if record is None:
        return None
    name = record.user.get_full_name() or record.user.username
    parts = name.split()
    masked = " ".join(
        [parts[0]] + [f"{part[0]}." for part in parts[1:]]
    ) if len(parts) > 1 else (parts[0] if parts else "")
    return {
        "record": record,
        "employee": masked,
        "school": record.school,
        "period": f"{calendar.month_name[record.month]} {record.year}",
        "net": record.net_salary,
        "issued": record.finalised_at or record.created_at,
        "paid": record.is_paid,
        "status": "Paid" if record.is_paid else "Issued",
    }


def period_bounds(year, month):
    start = date(year, month, 1)
    end = start + timedelta(days=calendar.monthrange(year, month)[1] - 1)
    return start, end
