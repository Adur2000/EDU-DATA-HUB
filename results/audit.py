"""
Unified audit helpers (Control Tower / per-school audit trail).

Everything that is worth auditing writes ONE AuditLog row:
  * the request middleware (page views / who-did-what, all users incl.
    parents & students, mapped to a sidebar module)
  * explicit calls from views for the high-value events the operator asked
    for (document upload/download, report-card generation, portal activity)

Keep-forever retention, per the operator's decision.
"""
from django.urls import resolve, Resolver404

# ── Sidebar module map (the 26 school-admin sidebar entries) ────────────────
# key -> label shown in the audit UI. Kept in one place so the middleware,
# the Control Tower report and the school-admin log all agree.
MODULE_LABELS = {
    "starter": "Starter",
    "staff": "Teachers and Staff",
    "admissions": "Admissions",
    "library": "Library Management",
    "timetable": "Timetable Dashboard",
    "academic_hub": "Academic Hub",
    "curriculum": "Curriculum & Planning",
    "calendar": "Calendar",
    "alumni": "Alumni & Fundraising",
    "attendance": "Attendance Overview",
    "accounts": "Account Management",
    "documents": "Upload Documents",
    "tuition": "Tuition Management",
    "assets": "ERP & Operations: Assets",
    "help": "Help & Documentation",
    "hr": "Payroll & HR",
    "accountant": "Accountant Dashboard",
    "transport": "Transport & Fleet",
    "accommodation": "Accommodation",
    "discipline": "Discipline & Behavior",
    "health": "Health & Medical",
    "communication": "Communication & Alerts",
    "boardroom": "Boardroom & Meetings",
    "erp": "ERP & Operations",
    "sports": "Sports & Clubs",
    "settings": "Settings",
    # extra buckets used internally
    "portal": "Parent/Student Portal",
    "teacher_portal": "Teacher Portal",
    "control_tower": "Control Tower",
    "core": "Core",
}

# URL-name (or prefix) -> module key. Resolved via request.resolver_match.
_URL_NAME_MODULES = {
    # core / starter
    "dashboard": "starter", "admin_dashboard": "starter",
    "school_admin_dashboard": "starter",
    # teachers & staff
    "teachers_and_staff": "staff", "staff_management": "staff",
    "admin_staff_permissions": "staff", "edit_staff": "staff",
    "update_teacher_permissions": "staff",
    "bulk_update_teacher_permissions": "staff",
    "bulk_update_staff_permissions": "staff", "staff_permissions": "staff",
    "admin_teacher_workload": "staff", "teacher_workload": "staff",
    "teacher_self_attendance": "staff", "off_duty": "staff",
    # admissions
    "student_add": "admissions", "school_admin_students": "admissions",
    "student_edit": "admissions", "student_detail": "admissions",
    "students_pdf": "admissions", "download_students_pdf": "admissions",
    # library
    "module_library:": "library",
    # timetable
    "timetable_grid": "timetable", "timetable_add": "timetable",
    "edit_timetable_breaks": "timetable",
    "timetable_move": "timetable", "timetable_auto": "timetable",
    "timetable_list": "timetable", "timetable_edit": "timetable",
    "download_master_timetable": "timetable",
    "download_teacher_timetable": "timetable",
    "master_timetable": "timetable", "teacher_timetable": "timetable",
    # academic hub
    "academic_hub": "academic_hub", "exams": "academic_hub",
    "school_admin_exams": "academic_hub", "subjects": "academic_hub",
    "classes": "academic_hub", "streams": "academic_hub",
    "school_admin_results": "academic_hub", "upload_marks": "academic_hub",
    "download_marks_template": "academic_hub", "upload_summary": "academic_hub",
    "grading": "academic_hub",
    "report_cards_bulk_students": "academic_hub",
    "report_cards_bulk_print": "academic_hub",
    "report_cards_bulk_pdf": "academic_hub",
    "report_cards_export_pdf": "academic_hub",
    "report_cards_export_xlsx": "academic_hub",
    # curriculum
    "module_curriculum:": "curriculum",
    # calendar
    "calendar": "calendar", "calendar_events": "calendar",
    "calendar_add": "calendar", "calendar_edit": "calendar",
    "calendar_delete": "calendar",
    # alumni
    "module_alumni:": "alumni",
    # attendance
    "attendance": "attendance", "attendance_overview": "attendance",
    "weekly_attendance": "attendance", "admin_attendance_report": "attendance",
    "attendance_list": "attendance", "attendance_report": "attendance",
    "teacher_attendance": "attendance", "teacher_attendance_tabs": "attendance",
    "teacher_student_attendance": "attendance",
    "download_weekly_overview": "attendance",
    # accounts / accounting
    "accounts": "accounts", "accounting": "accounts",
    "accountant_dashboard": "accountant", "accountant": "accountant",
    "module_payments:": "accountant", "finance": "control_tower",
    # documents
    "upload_material": "documents", "teacher_materials": "documents",
    "teacher_material_download": "documents", "documents_home": "documents",
    "document_download": "documents",
    # tuition
    "tuition_dashboard": "tuition", "tuition_admin_room": "tuition",
    "module_tuition:": "tuition",
    "tuition_parent_admin": "tuition", "tuition_student_admin": "tuition",
    "tuition_import": "tuition", "tuition_notifications_log": "tuition",
    "tuition_sso_entry": "tuition", "tuition_sso_launch": "tuition",
    # assets (now the Assets section of ERP & Operations; both areas log)
    "assets": "assets", "asset_dashboard": "assets", "asset_list": "assets",
    "asset_add": "assets", "add_asset": "assets", "edit_asset": "assets",
    "delete_asset": "assets", "assign_asset": "assets", "return_asset": "assets",
    "add_maintenance": "assets", "complete_maintenance": "assets",
    # help
    "module_documentation:": "help", "help_center": "help",
    # hr / payroll
    "payroll": "hr", "payroll_runs": "hr", "generate_payroll": "hr",
    "payslip_view": "hr", "hr_dashboard": "hr",
    # transport / health / communication / boardroom / erp / sports /
    # accommodation / discipline
    "module_transport:": "transport", "module_health:": "health",
    "module_communication:": "communication",
    "module_boardroom:": "boardroom", "module_erp:": "erp",
    "module_sports:": "sports", "edusport:": "sports",
    "module_accommodation:": "accommodation",
    "module_discipline:": "discipline", "module_sms:": "communication",
    "module_email:": "communication",
    # settings
    "settings": "settings", "system_settings": "settings",
    "school_settings": "settings", "subscription": "settings",
    "saas_control": "settings",
    # control tower
    "ceo_dashboard": "control_tower", "ceo_school_control": "control_tower",
    "schools": "control_tower", "activity_log": "control_tower",
    "activity_log_live": "control_tower",
    "audit_overview": "control_tower", "audit_school_detail": "control_tower",
    "audit_school_csv": "control_tower", "audit_user_timeline": "control_tower",
    "ceo_users": "control_tower", "add_user": "control_tower",
    "ceo_pdf_report": "control_tower",
    # parent/student portals
    "parent_dashboard": "portal", "parent_fee_statement": "portal",
    "student_dashboard": "portal", "portal_login": "portal",
    "portal_password_reset": "portal",
    "tuition_parent_portal": "portal", "tuition_student_portal": "portal",
    # teacher portal
    "teacher_dashboard": "teacher_portal", "teacher_marks_entry": "teacher_portal",
    "teacher_marks_results": "teacher_portal", "teacher_profile": "teacher_portal",
    "teacher_settings": "teacher_portal", "teacher_analytics": "teacher_portal",
    "teacher_report_cards": "teacher_portal", "teacher_report_card_pdf": "teacher_portal",
    "teacher_report_card_zip": "teacher_portal",
    "teacher_report_card_print": "teacher_portal",
    "teacher_report_cards_export_pdf": "teacher_portal",
    "teacher_report_cards_export_xlsx": "teacher_portal",
}

# URL-path prefixes -> module key (checked before name resolution; covers the
# included module apps and anything without a stable url_name).
_PATH_PREFIX_MODULES = [
    ("/modules/library/", "library"),
    ("/modules/curriculum/", "curriculum"),
    ("/modules/alumni/", "alumni"),
    ("/modules/transport/", "transport"),
    ("/modules/health/", "health"),
    ("/modules/communication/", "communication"),
    ("/modules/boardroom/", "boardroom"),
    ("/modules/erp/", "erp"),
    ("/modules/sports/", "sports"),
    ("/modules/accommodation/", "accommodation"),
    ("/modules/discipline/", "discipline"),
    ("/modules/payments/", "accountant"),
    ("/modules/billing/", "settings"),
    ("/modules/sms/", "communication"),
    ("/modules/email/", "communication"),
    ("/documentation/", "help"),
    ("/tuition/", "tuition"),
    ("/parent/", "portal"),
    ("/student/", "portal"),
    ("/portal/", "portal"),
    ("/school-admin/", "starter"),
    ("/academic-hub/", "academic_hub"),
    ("/timetable/", "timetable"),
    ("/calendar/", "calendar"),
    ("/attendance/", "attendance"),
    ("/assets/", "assets"),
    ("/accounting/", "accounts"),
    ("/hr/", "hr"),
    ("/teacher/", "teacher_portal"),
]

# Request paths never worth auditing (noise).
_SKIP_PATH_PREFIXES = (
    "/static/", "/media/", "/favicon", "/healthz", "/robots.txt",
    # Presence polling is a heartbeat, not a user action — it must never flood
    # the audit trail (Account Management refreshes it every 12 seconds).
    "/account-management/live/",
)

EVENT_TYPE_VIEW = "view"
EVENT_TYPE_DOWNLOAD = "download"
EVENT_TYPE_UPLOAD = "upload"
EVENT_TYPE_REPORT_CARD = "report_card"
EVENT_TYPE_LOGIN = "login"
EVENT_TYPE_LOGOUT = "logout"
EVENT_TYPE_PERMISSION = "permission"
EVENT_TYPE_CREATE = "create"
EVENT_TYPE_UPDATE = "update"
EVENT_TYPE_DELETE = "delete"


def module_for_request(request):
    """Resolve the sidebar module key for a request (or None)."""
    path = request.path or ""
    for prefix, key in _PATH_PREFIX_MODULES:
        if path.startswith(prefix):
            return key
    match = getattr(request, "resolver_match", None)
    if match is None:
        try:
            match = resolve(path)
        except Resolver404:
            return None
    name = match.url_name or ""
    namespaced = f"{match.namespace}:{name}" if match.namespace else name
    if namespaced in _URL_NAME_MODULES:
        return _URL_NAME_MODULES[namespaced]
    if name in _URL_NAME_MODULES:
        return _URL_NAME_MODULES[name]
    # module views use dotted callback paths (modules.transport.views.x)
    func = getattr(match, "func", None)
    mod = getattr(getattr(func, "__module__", "") or "", "", None)
    if mod and mod.startswith("modules."):
        return mod.split(".")[1]
    return None


def module_label(key):
    return MODULE_LABELS.get(key, key or "Core")


def actor_role(user):
    """Public alias kept for callers; delegates to the internal helper."""
    return _actor_role(user)


def log_event(user, school, action, *, action_type=EVENT_TYPE_VIEW, module="",
              model_name="HTTP", object_id="", details="", ip_address=None,
              request=None, url_name="", actor_role="", before=None, after=None):
    """Write one audit row. Never raises — auditing must not break requests."""
    try:
        from .models import AuditLog
        if request is not None and ip_address is None:
            ip_address = request.META.get("REMOTE_ADDR")
        if not actor_role and user is not None:
            actor_role = _actor_role(user)
        return AuditLog.objects.create(
            user=user if (user is not None and getattr(user, "is_authenticated", False)) else None,
            school=school,
            action=action[:255],
            action_type=action_type,
            module=module or "",
            actor_role=(actor_role or "")[:20],
            url_name=(url_name or "")[:100],
            model_name=model_name or "HTTP",
            object_id=str(object_id) if object_id else "",
            action_details=(details or "")[:255],
            before=before,
            after=after,
            ip_address=ip_address,
        )
    except Exception:
        return None


def _actor_role(user):
    if user.is_superuser:
        return "super_admin"
    return getattr(user, "role", "") or ""


def log_request(request, response):
    """Middleware hook: one AuditLog row per meaningful authenticated request."""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    path = request.path or ""
    if path.startswith(_SKIP_PATH_PREFIXES):
        return None

    module = module_for_request(request) or "core"
    name = getattr(getattr(request, "resolver_match", None), "url_name", "") or path

    method = request.method
    if method == "GET":
        action_type = EVENT_TYPE_DOWNLOAD if _looks_like_download(name) else EVENT_TYPE_VIEW
    else:
        action_type = {
            "POST": EVENT_TYPE_UPDATE,
            "PUT": EVENT_TYPE_UPDATE,
            "PATCH": EVENT_TYPE_UPDATE,
            "DELETE": EVENT_TYPE_DELETE,
        }.get(method, EVENT_TYPE_VIEW)

    school = getattr(user, "school", None)
    return log_event(
        user, school,
        action=name,
        action_type=action_type,
        module=module,
        model_name="HTTP",
        object_id="",
        details=f"{method} {path}",
        ip_address=request.META.get("REMOTE_ADDR"),
        url_name=name,
    )


def _looks_like_download(url_name):
    tokens = ("download", "export", "pdf", "csv", "excel", "zip", "payslip")
    return any(t in url_name for t in tokens)
