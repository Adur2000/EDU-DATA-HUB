from .help_reachout import help_reachout_context as _help_reachout_context
from .utils.permissions import has_access
from .report_exports import REPORTS
from .views import _sidebar_perms

#: Help & Reachout contact directory (Control Tower maintained, school facing).
#: Re-exported so settings.py keeps a single dotted path per context processor.
help_reachout_context = _help_reachout_context


def permission_context(request):

    user = request.user

    if not user.is_authenticated:
        return {}

    sp = _sidebar_perms(user)

    # The CEO's School Governance module matrix gates report generation too:
    # only reports whose module is enabled for this user (school) appear.
    reports_menu = [r for r in REPORTS if sp.get(r.get("module"))]

    return {
        "reports_menu": reports_menu,
        "can_summary": has_access(user, "summary"),
        "can_students": has_access(user, "students"),
        "can_trends": has_access(user, "trends"),
        "can_payments": has_access(user, "payments"),
        "can_fee_structure": has_access(user, "fee_structure"),
        "can_fee_statements": has_access(user, "fee_statements"),
        "can_invoices": has_access(user, "invoices"),
        "can_income": has_access(user, "income"),
        "can_ledger": has_access(user, "ledger"),
        "can_daily": has_access(user, "daily"),
        "can_methods": has_access(user, "methods"),
        "can_exports": has_access(user, "export"),
        "can_permissions": has_access(user, "permissions"),
        "sidebar_perms": sp,
    }