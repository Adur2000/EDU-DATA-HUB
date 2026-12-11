from results.models import ModulePermission

#: Modules that belong to the finance desk. The school's Accountant owns the
#: whole ledger by role, so these never wait for a per-user grant. The store
#: desk is deliberately absent: stock is a separate job.
FINANCE_MODULES = {
    "statement", "fee_statement", "fees", "fee_structure", "invoices",
    "payments", "income", "ledger", "daily", "methods", "summary", "trend",
    "students", "defaulters", "cashbook", "expenses", "budgets", "exports",
    "accountant", "accounting", "finance",
}


def _is_finance_accountant(user):
    try:
        from results.portal import is_accountant
        return is_accountant(user)
    except Exception:
        return False


def has_access(user, module, action="view"):
    # CEO ALWAYS HAS ACCESS
    if user.role == "ceo":
        return True

    # ADMIN ALWAYS HAS ACCESS
    if user.role == "admin":
        return True

    # A GROUP HEAD (Group Admin) has the school admin's rights on every campus
    # of its own group; the middleware pins the request to a campus. The role
    # alone is not enough — the login must belong to a group.
    from results.group_access import is_group_head

    if is_group_head(user):
        return True

    # THE SCHOOL ACCOUNTANT OWNS EVERY ACCOUNT SCREEN
    if module in FINANCE_MODULES and _is_finance_accountant(user):
        return True

    # GET USER PERMISSION
    perm = ModulePermission.objects.filter(
        user=user,
        module=module
    ).first()

    # NO PERMISSION FOUND
    if not perm:
        return False

    # VIEW ACCESS
    if action == "view":
        return perm.can_view

    # EDIT ACCESS
    if action == "edit":
        return perm.can_edit

    return False
