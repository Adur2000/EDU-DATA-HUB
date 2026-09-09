    pr.save()
    messages.success(request, "Payroll record marked as paid.")
    return redirect("hr_dashboard")


# ═══════════════════════════════════════════════════════════════════════
# MODULE 2 — ACCOUNTING & CASHBOOK VIEWS
# ═══════════════════════════════════════════════════════════════════════

@login_required
@require_perm("can_manage_accounting")
def accounting_dashboard(request):
    import json
    from django.db.models import Sum
    from .models import BankAccount, Expense, CashbookEntry, Budget, Fee

    school = get_school(request.user)
    now    = timezone.now()

    # ── Income from fee system ────────────────────────────────────────
    total_fee_income = float(
        Fee.objects.filter(student__school=school)
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    # ── Other income from cashbook ────────────────────────────────────
    other_income = float(
        CashbookEntry.objects.filter(school=school, entry_type="income")
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    gross_income = total_fee_income + other_income

    # ── Total expenses ────────────────────────────────────────────────
    total_expenses = float(
        Expense.objects.filter(school=school)
        .aggregate(t=Sum("amount"))["t"] or 0
    )

    net_surplus = gross_income - total_expenses

    # ── Expense breakdowns ────────────────────────────────────────────
    all_expenses    = Expense.objects.filter(school=school).select_related("bank_account")
    recent_expenses = all_expenses[:10]
    expense_count   = all_expenses.count()

    exp_cat_qs = (
        Expense.objects.filter(school=school)
        .values("category")
        .annotate(t=Sum("amount"))
        .order_by("-t")
    )
    expense_by_category = {
        e["category"].replace("_", " ").title(): float(e["t"] or 0)
        for e in exp_cat_qs
    }
    exp_cats_json    = json.dumps(list(expense_by_category.keys()))
    exp_amounts_json = json.dumps(list(expense_by_category.values()))

    # ── Fee monthly chart data ────────────────────────────────────────
    from collections import defaultdict as _dd
    monthly_map = _dd(float)
    for f in Fee.objects.filter(student__school=school, date_paid__isnull=False):
        if f.date_paid and f.date_paid.year == now.year:
            monthly_map[f.date_paid.strftime("%b")] += float(f.amount or 0)
    import calendar as _cal
    months_ordered = [_cal.month_abbr[i] for i in range(1, now.month + 1)]
    fee_months_json  = json.dumps(months_ordered)
    fee_totals_json  = json.dumps([monthly_map.get(m, 0) for m in months_ordered])

    # ── Cashbook ──────────────────────────────────────────────────────
    cashbook_entries = CashbookEntry.objects.filter(school=school).select_related("bank_account")[:60]
    cashbook_income  = float(
        CashbookEntry.objects.filter(school=school, entry_type="income")
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    cashbook_expense = float(
        CashbookEntry.objects.filter(school=school, entry_type="expense")
        .aggregate(t=Sum("amount"))["t"] or 0
    )
    cashbook_balance = cashbook_income - cashbook_expense

    # ── Bank accounts ─────────────────────────────────────────────────
    bank_accounts = BankAccount.objects.filter(school=school, is_active=True)

    # ── Budgets ───────────────────────────────────────────────────────
    budgets = Budget.objects.filter(school=school).prefetch_related("line_items")

    return render(request, "results/accounting_dashboard.html", {
        "total_fee_income":   total_fee_income,
        "other_income":       other_income,
        "gross_income":       gross_income,
        "total_expenses":     total_expenses,
        "net_surplus":        net_surplus,
        "expense_count":      expense_count,
        "all_expenses":       all_expenses,
        "recent_expenses":    recent_expenses,
        "expense_by_category": expense_by_category,
        "exp_cats_json":      exp_cats_json,
        "exp_amounts_json":   exp_amounts_json,
        "fee_months_json":    fee_months_json,
        "fee_totals_json":    fee_totals_json,
        "cashbook_entries":   cashbook_entries,
        "cashbook_income":    cashbook_income,
        "cashbook_expense":   cashbook_expense,
        "cashbook_balance":   cashbook_balance,
        "bank_accounts":      bank_accounts,
        "budgets":            budgets,
        "current_year":       now.year,
    })


@login_required
def add_expense(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount, Expense
    school = get_school(request.user)

    ba_id = request.POST.get("bank_account_id")
    bank_account = None
    if ba_id:
        try:
            bank_account = BankAccount.objects.get(pk=ba_id, school=school)
        except BankAccount.DoesNotExist:
            pass

    Expense.objects.create(
        school=school,
        category=request.POST.get("category", "other"),
        amount=float(request.POST.get("amount", 0) or 0),
        description=request.POST.get("description", "").strip(),
        vendor=request.POST.get("vendor", "").strip() or None,
        reference=request.POST.get("reference", "").strip() or None,
        receipt_number=request.POST.get("receipt_number", "").strip() or None,
        payment_method=request.POST.get("payment_method", "cash"),
        bank_account=bank_account,
        date=request.POST.get("date"),
        created_by=request.user,
    )
    messages.success(request, "Expense recorded successfully.")
    return redirect("accounting_dashboard")


@login_required
def delete_expense(request, pk):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Expense
    school = get_school(request.user)
    exp = get_object_or_404(Expense, pk=pk, school=school)
    exp.delete()
    messages.success(request, "Expense deleted.")
    return redirect("accounting_dashboard")


@login_required
def add_bank_account(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount
    school = get_school(request.user)

    BankAccount.objects.create(
        school=school,
        name=request.POST.get("name", "").strip(),
        bank_name=request.POST.get("bank_name", "").strip(),
        account_number=request.POST.get("account_number", "").strip() or None,
        branch=request.POST.get("branch", "").strip() or None,
        balance=float(request.POST.get("balance", 0) or 0),
        is_petty_cash=bool(request.POST.get("is_petty_cash")),
    )
    messages.success(request, "Bank account added.")
    return redirect("accounting_dashboard")


@login_required
def add_cashbook_entry(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import BankAccount, CashbookEntry
    school = get_school(request.user)

    ba_id = request.POST.get("bank_account_id")
    bank_account = None
    if ba_id:
        try:
            bank_account = BankAccount.objects.get(pk=ba_id, school=school)
        except BankAccount.DoesNotExist:
            pass

    CashbookEntry.objects.create(
        school=school,
        entry_type=request.POST.get("entry_type", "income"),
        category=request.POST.get("category", "").strip(),
        amount=float(request.POST.get("amount", 0) or 0),
        description=request.POST.get("description", "").strip(),
        bank_account=bank_account,
        payment_method=request.POST.get("payment_method", "cash") or None,
        receipt_number=request.POST.get("receipt_number", "").strip() or None,
        reference=request.POST.get("reference", "").strip() or None,
        date=request.POST.get("date"),
        created_by=request.user,
    )
    messages.success(request, "Cashbook entry added.")
    return redirect("accounting_dashboard")


@login_required
def add_budget(request):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Budget
    school = get_school(request.user)

    Budget.objects.create(
        school=school,
        title=request.POST.get("title", "").strip(),
        fiscal_year=int(request.POST.get("fiscal_year", timezone.now().year)),
        total_income_budget=float(request.POST.get("total_income_budget", 0) or 0),
        total_expense_budget=float(request.POST.get("total_expense_budget", 0) or 0),
        notes=request.POST.get("notes", "").strip() or None,
        created_by=request.user,
    )
    messages.success(request, "Budget created.")
    return redirect("accounting_dashboard")


@login_required
def approve_budget(request, pk):
    if request.method != "POST":
        return redirect("accounting_dashboard")
    from .models import Budget
    school = get_school(request.user)
    budget = get_object_or_404(Budget, pk=pk, school=school)
    budget.status      = "approved"
    budget.approved_by = request.user
    budget.save()
    messages.success(request, f"Budget '{budget.title}' approved.")
    return redirect("accounting_dashboard")


# =========================================================
# STAFF MANAGEMENT
# =========================================================
@login_required
@require_perm("can_manage_staff")
def staff_management(request):
    from .models import StaffRecord, sync_teachers_to_staff

    school = get_school(request.user)

    # Teachers are staff automatically: backfill existing teachers into the
    # staff registry (role "Teacher") so they appear in the table.
    sync_teachers_to_staff(school)

    role_filter = request.GET.get("role", "")

    staff_qs = StaffRecord.objects.filter(school=school)
    if role_filter:
        staff_qs = staff_qs.filter(role=role_filter)

    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        role = request.POST.get("role", "").strip()
        email = request.POST.get("email", "").strip()
        phone = request.POST.get("phone", "").strip()
        national_id = request.POST.get("national_id", "").strip()

        if not name:
            messages.error(request, "Staff name is required.")
        elif role not in dict(StaffRecord.ROLE_CHOICES):
            messages.error(request, "Please select a valid role.")
        else:
            StaffRecord.objects.create(
                school=school,
                name=name,
                role=role,
                email=email or None,
                phone=phone or None,
                national_id=national_id or None,
                police_clearance=request.FILES.get("police_clearance"),
                national_id_file=request.FILES.get("national_id_file"),
            )
            messages.success(request, f"Staff member '{name}' added successfully.")

        return redirect("staff_management")

    staff_list = staff_qs
    docs_on_file = sum(
        1 for s in staff_list
        if s.police_clearance or s.national_id_file
    )
    context = {
        "staff_list": staff_list,
        "roles": StaffRecord.ROLE_CHOICES,
        "role_filter": role_filter,
        "total_staff": staff_list.count(),
        "docs_on_file": docs_on_file,
    }
    return render(request, "results/staff.html", context)


@login_required
def edit_staff(request, pk):
    from .models import StaffRecord

    if request.method != "POST":
        return redirect("staff_management")

    school = get_school(request.user)
    staff = get_object_or_404(StaffRecord, pk=pk, school=school)

    staff.name = request.POST.get("name", "").strip() or staff.name
    staff.role = request.POST.get("role", staff.role)
    staff.email = request.POST.get("email", "").strip() or None
    staff.phone = request.POST.get("phone", "").strip() or None
    staff.national_id = request.POST.get("national_id", "").strip() or None

    if request.FILES.get("police_clearance"):
        staff.police_clearance = request.FILES["police_clearance"]
    if request.FILES.get("national_id_file"):
        staff.national_id_file = request.FILES["national_id_file"]

    staff.save()
    messages.success(request, f"Staff member '{staff.name}' updated successfully.")
    return redirect("staff_management")


@login_required
def delete_staff(request, pk):
    from .models import StaffRecord

    if request.method != "POST":
        return redirect("staff_management")

    school = get_school(request.user)
    staff = get_object_or_404(StaffRecord, pk=pk, school=school)
    name = staff.name
    staff.delete()
    messages.success(request, f"Staff member '{name}' deleted.")
    return redirect("staff_management")


# =========================================================
# ACCOUNTANT DASHBOARD — MERGED FINANCE WORKSPACE
# One page, every tab gated by what the admin granted.
# =========================================================
@login_required
def accountant_dashboard(request):
    from .models import (
        BankAccount, Budget, CashbookEntry, Expense, FeeStructure, PayrollRecord,
    )
    import calendar as _calendar

    # Central finance hub: any money permission grants access; the tabs
    # themselves stay permission-gated below so each user only sees what
    # the school admin allowed (data privacy).
    _sp0 = _sidebar_perms(request.user)
    if not (request.user.is_superuser
            or getattr(request.user, "role", None) in ("ceo", "admin")
            or _sp0.get("accountant") or _sp0.get("fees") or _sp0.get("accounting")):
        messages.error(
            request,
            "You do not have permission to access this page. "
            "Ask your school admin to enable it for you.",
        )
        if getattr(request.user, "role", None) == "teacher":
            return redirect("teacher_dashboard")
        return redirect("login")

    # ---- Resolve school (staff are linked via StaffRecord email) ----
    school = getattr(request.user, "school", None)
    if school is None:
        rec = StaffRecord.objects.filter(email__iexact=request.user.email).first()
        if rec is not None:
            school = rec.school
    if school is None:
        school = get_school(request.user)
    if school is None:
        messages.error(request, "No school is linked to your account.")
        return redirect("login")

    # ---------------- TERM / YEAR FILTERS ----------------
    term_filter = request.GET.get("term", "")
    try:
        year_filter = int(request.GET.get("year", "") or timezone.now().year)
    except (TypeError, ValueError):
        year_filter = timezone.now().year
    active_tab = request.GET.get("tab", "overview")

    # ---------------- PER-TAB PERMISSION FLAGS ----------------
    sp = _sidebar_perms(request.user)

    def _any(*flags):
        return any(flags)

    _fees_ok = sp.get("fees", False)
    _acct_ok = sp.get("accounting", False)
    _is_admin = (request.user.is_superuser
                 or getattr(request.user, "role", None) in ("ceo", "admin"))
    tab_flags = {
        "overview": True,
        "fee_structure": _any(_fees_ok, has_access(request.user, "fee_structure", "view")),
        "invoices": _any(_fees_ok, has_access(request.user, "invoices", "view")),
        "payments": _any(_fees_ok, has_access(request.user, "payments", "view")),
        "students": _any(_fees_ok, has_access(request.user, "students", "view")),
        "statements": _any(_fees_ok, has_access(request.user, "fee_statement", "view")),
        "trends": _any(_fees_ok, has_access(request.user, "trend", "view")),
        "receipt_history": _any(_fees_ok, has_access(request.user, "payments", "view")),
        "income": _any(_fees_ok, has_access(request.user, "summary", "view")),
        "daily": _any(_fees_ok, has_access(request.user, "daily", "view")),
        "methods": _any(_fees_ok, has_access(request.user, "methods", "view")),
        "store": _any(_fees_ok, has_access(request.user, "store", "view")),
        "permissions": _is_admin,
        "defaulters": _any(_fees_ok, has_access(request.user, "summary", "view")),
        "ledger": _any(_acct_ok, has_access(request.user, "ledger", "view")),
        "cashbook": _acct_ok,
        "expenses": _acct_ok,
        "budgets": _acct_ok,
        "payroll": sp.get("hr", False),
        "reports": _any(sp.get("export_results", False), has_access(request.user, "exports", "view")),
    }

    # ---------------- POST HANDLERS (all inline, stay on this page) ----------------
    if request.method == "POST":
        action = request.POST.get("action")

        if action == "payment" and tab_flags["payments"]:
            form = FeeForm(request.POST, user=request.user)
            if form.is_valid():
                fee = form.save(commit=False)
                fee.received_by = request.user
                fee.save()
                messages.success(request, "Fee payment recorded successfully!")
                q = f"tab=payments&saved_fee={fee.id}&term={fee.term}"
                return redirect(f"{reverse('accountant_dashboard')}?{q}")
            messages.error(request, "Payment could not be recorded. Check the details.")

        elif action == "expense" and tab_flags["expenses"]:
            ba_id = request.POST.get("bank_account_id")
            bank_account = None
            if ba_id:
                try:
                    bank_account = BankAccount.objects.get(pk=ba_id, school=school)
                except BankAccount.DoesNotExist:
                    pass
            Expense.objects.create(
                school=school,
                category=request.POST.get("category", "other"),
                amount=float(request.POST.get("amount", 0) or 0),
                description=request.POST.get("description", "").strip(),
                vendor=request.POST.get("vendor", "").strip() or None,
                reference=request.POST.get("reference", "").strip() or None,
                receipt_number=request.POST.get("receipt_number", "").strip() or None,
                payment_method=request.POST.get("payment_method", "cash"),
                bank_account=bank_account,
                date=request.POST.get("date"),
                created_by=request.user,
            )
            messages.success(request, "Expense recorded successfully.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=expenses")

        elif action == "bank" and tab_flags["cashbook"]:
            BankAccount.objects.create(
                school=school,
                name=request.POST.get("name", "").strip(),
                bank_name=request.POST.get("bank_name", "").strip(),
                account_number=request.POST.get("account_number", "").strip() or None,
                branch=request.POST.get("branch", "").strip() or None,
                balance=float(request.POST.get("balance", 0) or 0),
                is_petty_cash=bool(request.POST.get("is_petty_cash")),
            )
            messages.success(request, "Bank account added.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")

        elif action == "cashbook" and tab_flags["cashbook"]:
            ba_id = request.POST.get("bank_account_id")
            bank_account = None
            if ba_id:
                try:
                    bank_account = BankAccount.objects.get(pk=ba_id, school=school)
                except BankAccount.DoesNotExist:
                    pass
            CashbookEntry.objects.create(
                school=school,
                entry_type=request.POST.get("entry_type", "income"),
                category=request.POST.get("category", "").strip(),
                amount=float(request.POST.get("amount", 0) or 0),
                description=request.POST.get("description", "").strip(),
                bank_account=bank_account,
                payment_method=request.POST.get("payment_method", "cash") or None,
                receipt_number=request.POST.get("receipt_number", "").strip() or None,
                reference=request.POST.get("reference", "").strip() or None,
                date=request.POST.get("date"),
                created_by=request.user,
            )
            messages.success(request, "Cashbook entry added.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=cashbook")

        elif action == "budget" and tab_flags["budgets"]:
            Budget.objects.create(
                school=school,
                title=request.POST.get("title", "").strip(),
                fiscal_year=int(request.POST.get("fiscal_year", timezone.now().year)),
                total_income_budget=float(request.POST.get("total_income_budget", 0) or 0),
                total_expense_budget=float(request.POST.get("total_expense_budget", 0) or 0),
                notes=request.POST.get("notes", "").strip() or None,
                created_by=request.user,
            )
            messages.success(request, "Budget created.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=budgets")

        elif action == "approve_budget" and tab_flags["budgets"]:
            from django.shortcuts import get_object_or_404 as _g404
            b = _g404(Budget, pk=request.POST.get("budget_id"), school=school)
            b.status = "approved"
            b.approved_by = request.user
            b.save()
            messages.success(request, f"Budget '{b.title}' approved.")
            return redirect(f"{reverse('accountant_dashboard')}?tab=budgets")

        return redirect(f"{reverse('accountant_dashboard')}?tab={active_tab}")

    # ---------------- PAYMENT FORM ----------------
    form = FeeForm(user=request.user)

    # ---------------- KPIs (bulk queries, no N+1) ----------------
    fee_qs = Fee.objects.filter(student__school=school)
    inv_qs = Invoice.objects.filter(school=school)
    if term_filter:
        fee_qs = fee_qs.filter(term=term_filter)
        inv_qs = inv_qs.filter(term=term_filter)

    collected = float(fee_qs.aggregate(t=Sum("amount"))["t"] or 0)
    invoices_count = inv_qs.count()
    invoices_value = float(inv_qs.aggregate(t=Sum("grand_total"))["t"] or 0)
    receipts_count = fee_qs.count()
    receipts_value = collected
    outstanding = float(inv_qs.aggregate(t=Sum("balance"))["t"] or 0)
    total_expenses = float(Expense.objects.filter(school=school)
                           .aggregate(t=Sum("amount"))["t"] or 0)
    net_position = collected - total_expenses

    # ---------------- RECEIPTS (with student/class filters + PDF) ----------------
    student_filter = request.GET.get("student")
    class_filter = request.GET.get("class")
    receipts_qs = (fee_qs.select_related("student", "student__student_class")
                          .order_by("-date_paid", "-id"))
    if student_filter:
        receipts_qs = receipts_qs.filter(student_id=student_filter)
    if class_filter:
        receipts_qs = receipts_qs.filter(student__student_class__name=class_filter)
    receipts = receipts_qs[:40]

    if request.GET.get("download") and tab_flags["payments"]:
        html_string = render_to_string("results/receipt_history_pdf.html", {
            "school": school,
            "receipts": receipts_qs,
        })
        result = io.BytesIO()
        pisa.CreatePDF(html_string, dest=result)
        response = HttpResponse(result.getvalue(), content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="receipt_history.pdf"'
        return response

    # ---------------- DEFAULTERS (per student, bulk) ----------------
    paid_by_student = dict(
        Ledger.objects.filter(school=school, transaction_type="PAYMENT")
        .exclude(student_id__isnull=True)
        .values("student_id").annotate(t=Sum("amount"))
        .values_list("student_id", "t")
    )
    invoiced_by_student = dict(
        inv_qs.exclude(student_id__isnull=True)
        .values("student_id").annotate(t=Sum("grand_total"))
        .values_list("student_id", "t")
    )
    students_qs = Student.objects.filter(school=school).select_related("student_class")
    defaulters = []
    for s in students_qs:
        due = float(invoiced_by_student.get(s.id, 0) or 0)
        paid = float(paid_by_student.get(s.id, 0) or 0)
        bal = due - paid
        if bal > 0:
            s.due_total = due
            s.paid_total = paid
            s.balance_total = bal
            defaulters.append(s)
    defaulters.sort(key=lambda x: x.balance_total, reverse=True)
    top_defaulters = defaulters[:10]

    # ---------------- CLASS SUMMARY (for defaulters chart) ----------------
    due_by_class = dict(
        inv_qs.exclude(student__isnull=True)
        .values("student__student_class__name").annotate(t=Sum("grand_total"))
        .values_list("student__student_class__name", "t")
    )
    paid_by_class = dict(
        Ledger.objects.filter(school=school, transaction_type="PAYMENT")
        .exclude(student__isnull=True)
        .values("student__student_class__name").annotate(t=Sum("amount"))
        .values_list("student__student_class__name", "t")
    )
    class_fee_stats = []
    for cls_name in Student.objects.filter(school=school).values_list(
            "student_class__name", flat=True).distinct():
        d = float(due_by_class.get(cls_name, 0) or 0)
        p = float(paid_by_class.get(cls_name, 0) or 0)
        class_fee_stats.append({"name": cls_name, "due": d, "paid": p, "pending": d - p})

    # ---------------- CHART DATA ----------------
    monthly_map = {}
    for f in Fee.objects.filter(student__school=school, date_paid__isnull=False):
        if f.date_paid and f.date_paid.year == year_filter:
            monthly_map[f.date_paid.strftime("%b")] = (
                monthly_map.get(f.date_paid.strftime("%b"), 0) + float(f.amount or 0)
            )
    months_ordered = [_calendar.month_abbr[i] for i in range(1, 13)]
    fee_months_json = json.dumps(months_ordered)
    fee_totals_json = json.dumps([monthly_map.get(m, 0) for m in months_ordered])

    exp_month_map = {}
    for e in Expense.objects.filter(school=school):
        if e.date and e.date.year == year_filter:
            m = e.date.strftime("%b") if hasattr(e.date, "strftime") else e.date
            exp_month_map[m] = exp_month_map.get(m, 0) + float(e.amount or 0)
    exp_totals_json = json.dumps([exp_month_map.get(m, 0) for m in months_ordered])

    exp_cat_qs = (Expense.objects.filter(school=school)
                  .values("category").annotate(t=Sum("amount")).order_by("-t"))
    exp_cats_json = json.dumps(
        [e["category"].replace("_", " ").title() for e in exp_cat_qs])
    exp_amounts_json = json.dumps([float(e["t"] or 0) for e in exp_cat_qs])

    def_class_json = json.dumps([c["name"] or "Unassigned" for c in class_fee_stats])
    def_pending_json = json.dumps([c["pending"] for c in class_fee_stats])

    # ---------------- RECENT ACTIVITY FEED ----------------
    activity = []
    for f in Fee.objects.filter(student__school=school).select_related("student")[:8]:
        activity.append({
            "icon": "💳", "title": f"Payment — {f.student.name}",
            "meta": f"{f.term} · {f.category} · {f.payment_method}",
            "amount": float(f.amount or 0), "date": f.date_paid,
            "type": "in", "fee_id": f.id,
        })
    for e in Expense.objects.filter(school=school)[:8]:
        activity.append({
            "icon": "💸", "title": f"Expense — {e.get_category_display()}",
            "meta": (e.description or "")[:60],
            "amount": float(e.amount or 0), "date": e.date,
            "type": "out",
        })
    activity.sort(key=lambda x: x["date"] or timezone.now(), reverse=True)
    activity = activity[:10]

    # ---------------- TAB DATA (only when granted) ----------------
    fee_structures = []
    if tab_flags["fee_structure"]:
        fee_structures = (FeeStructure.objects.filter(school=school)
                          .select_related("student_class").prefetch_related("items")
                          .order_by("-academic_year", "-id")[:30])

    invoices = []
    if tab_flags["invoices"]:
        inv_rows = inv_qs.select_related("student").order_by("-id")[:40]
        for inv in inv_rows:
            invoices.append({
                "inv": inv,
                "paid": float(inv.paid_amount or 0),
                "balance": float(inv.balance or 0),
            })

    ledger = []
    if tab_flags["ledger"]:
        for p in Fee.objects.filter(student__school=school).select_related("student")[:80]:
            ledger.append({"date": p.date_paid, "student": p.student.name,
                           "term": p.term, "type": "PAYMENT",
                           "amount": float(p.amount), "method": p.payment_method,
                           "description": f"Fee payment via {p.payment_method}"})
        for i in inv_qs.select_related("student")[:80]:
            ledger.append({"date": i.created_at, "student": i.student.name,
                           "term": i.term, "type": "INVOICE",
                           "amount": float(i.grand_total or 0), "method": "-",
                           "description": f"Invoice #{i.invoice_number}"})
        ledger.sort(key=lambda x: x["date"] or timezone.now(), reverse=True)
        ledger = ledger[:80]

    cashbook_entries = []
    bank_accounts = []
    if tab_flags["cashbook"]:
        cashbook_entries = (CashbookEntry.objects.filter(school=school)
                            .select_related("bank_account").order_by("-date")[:40])
        bank_accounts = BankAccount.objects.filter(school=school, is_active=True)
        cb_inc = float(CashbookEntry.objects.filter(school=school, entry_type="income")
                       .aggregate(t=Sum("amount"))["t"] or 0)
        cb_exp = float(CashbookEntry.objects.filter(school=school, entry_type="expense")
                       .aggregate(t=Sum("amount"))["t"] or 0)
    else:
        cb_inc = cb_exp = 0.0
    cashbook_balance = cb_inc - cb_exp

    expenses = []
    if tab_flags["expenses"]:
        expenses = (Expense.objects.filter(school=school)
                    .select_related("bank_account").order_by("-date")[:40])

    budgets = []
    if tab_flags["budgets"]:
        budgets = Budget.objects.filter(school=school).prefetch_related("line_items")

    payroll_records = []
    if tab_flags["payroll"]:
        payroll_records = (PayrollRecord.objects.filter(school=school)
                           .select_related("user").order_by("-year", "-month")[:40])

    # ---------------- CONTEXT ----------------
    context = {
        "school": school,
        "term_filter": term_filter,
        "year_filter": year_filter,
        "active_tab": active_tab,
        "tab_flags": tab_flags,

        # KPIs
        "collected": collected,
        "outstanding": outstanding,
        "invoices_count": invoices_count,
        "invoices_value": invoices_value,
        "receipts_count": receipts_count,
        "receipts_value": receipts_value,
        "total_expenses": total_expenses,
        "net_position": net_position,

        # charts
        "fee_months_json": fee_months_json,
        "fee_totals_json": fee_totals_json,
        "exp_totals_json": exp_totals_json,
        "exp_cats_json": exp_cats_json,
        "exp_amounts_json": exp_amounts_json,
        "def_class_json": def_class_json,
        "def_pending_json": def_pending_json,

        # overview
        "activity": activity,
        "top_defaulters": top_defaulters,
        "class_fee_stats": class_fee_stats,

        # forms + lists
        "form": form,
        "students": Student.objects.filter(school=school).order_by("name"),
        "receipts": receipts,
        "saved_fee": None,
        "fee_structures": fee_structures,
        "invoices": invoices,
        "ledger": ledger,
        "cashbook_entries": cashbook_entries,
        "cashbook_balance": cashbook_balance,
        "bank_accounts": bank_accounts,
        "expenses": expenses,
        "budgets": budgets,
        "payroll_records": payroll_records,
        "available_terms": ["Term 1", "Term 2", "Term 3"],
        "available_years": list(range(timezone.now().year, timezone.now().year - 6, -1)),
    }

    # ---------------- STUDENT FINANCE RECORDS (Fees Dashboard) ----------------
    from collections import defaultdict as _dd2
    from django.db.models import Count as _Count
    from django.contrib.auth import get_user_model as _gum

    all_students = []
    for s in Student.objects.filter(school=school).select_related("student_class"):
        due = float(invoiced_by_student.get(s.id, 0) or 0)
        paid = float(paid_by_student.get(s.id, 0) or 0)
        balance = due - paid
        s.fee_due_calc = due
        s.fee_paid_calc = paid
        s.balance_value = balance
        if due == 0:
            s.status_calc = "No Invoice"
        elif balance <= 0:
            s.status_calc = "Cleared"
        elif paid > 0:
            s.status_calc = "Partial"
        else:
            s.status_calc = "Pending"
        all_students.append(s)

    total_students = len(all_students)
    cleared_students = sum(1 for s in all_students if s.status_calc == "Cleared")
    pending_students = sum(1 for s in all_students if s.status_calc == "Pending")
    partial_students = sum(1 for s in all_students if s.status_calc == "Partial")
    total_balance = sum(float(s.balance_value or 0) for s in all_students)
    total_paid_amount = float(
        Ledger.objects.filter(school=school, transaction_type="PAYMENT")
        .aggregate(t=Sum("amount"))["t"] or 0)
    today_total = float(
        Ledger.objects.filter(school=school, transaction_type="PAYMENT",
                              date__date=timezone.now().date())
        .aggregate(t=Sum("amount"))["t"] or 0)

    # Per-class summary table (same shape as the old Fees Dashboard summary)
    summary_class_stats = []
    for cls_name in Student.objects.filter(school=school).values_list(
            "student_class__name", flat=True).distinct():
        d = float(due_by_class.get(cls_name, 0) or 0)
        p = float(paid_by_class.get(cls_name, 0) or 0)
        summary_class_stats.append({
            "student_class__name": cls_name or "Unassigned",
            "total_due": d, "total_paid": p, "pending": d - p,
        })

    # ---------------- INCOME ANALYTICS ----------------
    total_income = float(
        Fee.objects.filter(student__school=school)
        .aggregate(t=Sum("amount"))["t"] or 0)
    income_months, income_totals = [], []
    _mi = _dd2(float)
    for f in Fee.objects.filter(student__school=school, date_paid__isnull=False):
        if f.date_paid:
            _mi[f.date_paid.strftime("%Y-%m")] += float(f.amount or 0)
    income_months = list(_mi.keys())
    income_totals = list(_mi.values())
    income_methods = []
    income_method_totals = []
    for md in (Fee.objects.filter(student__school=school)
               .values("payment_method").annotate(total=Sum("amount"))):
        income_methods.append(md["payment_method"] or "Unknown")
        income_method_totals.append(float(md["total"] or 0))
    income_class_labels = []
    income_class_totals = []
    for cd in (Fee.objects.filter(student__school=school)
               .values("student__student_class__name")
               .annotate(total=Sum("amount")).order_by("-total")):
        income_class_labels.append(cd["student__student_class__name"] or "Unknown")
        income_class_totals.append(float(cd["total"] or 0))
    forecast = (sum(income_totals[-3:]) / 3 if len(income_totals) >= 3
                else total_income)

    # ---------------- DAILY COLLECTIONS ----------------
    _today = timezone.now().date()
    _yesterday = _today - timezone.timedelta(days=1)
    day_qs = Fee.objects.filter(student__school=school, date_paid__date=_today)
    total_today = float(day_qs.aggregate(t=Sum("amount"))["t"] or 0)
    total_yesterday = float(
        Fee.objects.filter(student__school=school, date_paid__date=_yesterday)
        .aggregate(t=Sum("amount"))["t"] or 0)
    cash_total = float(day_qs.filter(payment_method__iexact="cash")
                       .aggregate(t=Sum("amount"))["t"] or 0)
    mpesa_total = float(day_qs.filter(payment_method__iexact="mpesa")
                        .aggregate(t=Sum("amount"))["t"] or 0)
    bank_total = float(day_qs.filter(payment_method__iexact="bank")
                       .aggregate(t=Sum("amount"))["t"] or 0)
    week_data = []
    for i in range(6, -1, -1):
        day = _today - timezone.timedelta(days=i)
        week_data.append({
            "date": day.strftime("%a"),
            "total": float(
                Fee.objects.filter(student__school=school, date_paid__date=day)
                .aggregate(t=Sum("amount"))["t"] or 0),
        })

    # ---------------- PAYMENT METHODS ----------------
    methods_data = (Fee.objects.filter(student__school=school)
                    .values("payment_method")
                    .annotate(total_amount=Sum("amount"),
                              total_transactions=_Count("id")))
    today_methods = (day_qs.values("payment_method")
                     .annotate(total=Sum("amount")))
    method_week_data = []
    for i in range(6, -1, -1):
        day = _today - timezone.timedelta(days=i)
        day_data = (Fee.objects.filter(student__school=school, date_paid__date=day)
                    .values("payment_method").annotate(total=Sum("amount")))
        mc = mm = mb = 0.0
        for x in day_data:
            mth = (x["payment_method"] or "").strip().lower()
            if mth == "cash":
                mc += float(x["total"] or 0)
            elif mth in ("mpesa", "m-pesa"):
                mm += float(x["total"] or 0)
            elif mth == "bank":
                mb += float(x["total"] or 0)
        method_week_data.append({"date": day.strftime("%a"),
                                 "cash": mc, "mpesa": mm, "bank": mb})
    m_cash = sum(float(m["total_amount"] or 0) for m in methods_data
                 if (m["payment_method"] or "").strip().lower() == "cash")
    m_mpesa = sum(float(m["total_amount"] or 0) for m in methods_data
                  if (m["payment_method"] or "").strip().lower() in ("mpesa", "m-pesa"))
    m_bank = sum(float(m["total_amount"] or 0) for m in methods_data
                 if (m["payment_method"] or "").strip().lower() == "bank")
    m_all = m_cash + m_mpesa + m_bank

    # ---------------- PERMISSIONS (admin only) ----------------
    all_users = _gum().objects.filter(school=school)
    module_list = ModulePermission.MODULES
    classes = (Student.objects.filter(school=school)
               .values("student_class__id", "student_class__name").distinct())

    week_labels = json.dumps([w["date"] for w in week_data])
    week_totals = json.dumps([w["total"] for w in week_data])
    method_week_labels = json.dumps([w["date"] for w in method_week_data])
    method_cash = json.dumps([w["cash"] for w in method_week_data])
    method_mpesa = json.dumps([w["mpesa"] for w in method_week_data])
    method_bank = json.dumps([w["bank"] for w in method_week_data])

    context.update({
        "all_students": all_students,
        "today": timezone.now().date(),
        "week_labels": week_labels,
        "week_totals": week_totals,
        "method_week_labels": method_week_labels,
        "method_cash": method_cash,
        "method_mpesa": method_mpesa,
        "method_bank": method_bank,
        "total_students": total_students,
        "cleared_students": cleared_students,
        "pending_students": pending_students,
        "partial_students": partial_students,
        "total_balance": total_balance,
        "total_paid_amount": total_paid_amount,
        "today_total": today_total,
        "summary_class_stats": summary_class_stats,
        "student_filter": student_filter,
        "class_filter": class_filter,
        "classes": classes,
        "total_income": total_income,
        "income_months": income_months,
        "income_totals": income_totals,
        "income_methods": income_methods,
        "income_method_totals": income_method_totals,
        "income_class_labels": income_class_labels,
        "income_class_totals": income_class_totals,
        "forecast": forecast,
        "total_today": total_today,
        "total_yesterday": total_yesterday,
        "cash_total": cash_total,
        "mpesa_total": mpesa_total,
        "bank_total": bank_total,
        "week_data": week_data,
        "methods_data": methods_data,
        "today_methods": today_methods,
        "method_week_data": method_week_data,
        "m_cash": m_cash,
        "m_mpesa": m_mpesa,
        "m_bank": m_bank,
        "m_all": m_all,
        "all_users": all_users,
        "module_list": module_list,
        "is_admin_user": _is_admin,
    })

    saved_fee_id = request.GET.get("saved_fee")
    if saved_fee_id:
        context["saved_fee"] = Fee.objects.filter(
            id=saved_fee_id, student__school=school).first()

    return render(request, "results/accountant_dashboard.html", context)
