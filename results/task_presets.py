"""Task presets for staff and teacher accounts.

A task is the job a school assigns when adding a staff member. Selecting one
grants the module permissions that job needs, so the person sees the relevant
buttons in their portal immediately instead of the school admin configuring
each checkbox by hand. The presets are deliberately additive: they never turn
off access an admin has already granted.
"""

TASK_PRESETS = {
    "academic": {
        "label": "Academic Teacher",
        "short": "Academic Hub",
        "description": "Marks, exams, results, classes and academic reports.",
        "fields": [
            "can_upload_marks", "can_view_results", "can_manage_exams",
            "can_manage_classes", "can_manage_subjects", "can_manage_streams",
            "can_view_analytics", "can_view_timetable", "can_export_results",
            "can_upload_summary", "can_manage_approvals",
            "can_view_exam_results", "can_view_attendance_records",
        ],
    },
    "sports": {
        "label": "Sports Teacher",
        "short": "Sports & Clubs",
        "description": "Sports and clubs workspace, teams and events.",
        "fields": ["can_access_sports", "can_view_events"],
    },
    "boarding": {
        "label": "Boarding Teacher",
        "short": "Accommodation & Health",
        "description": "Boarding houses, bed allocations and the health desk.",
        "fields": ["can_access_accommodation", "can_access_health"],
    },
    "discipline": {
        "label": "Discipline Teacher",
        "short": "Discipline",
        "description": "Discipline register, incidents and behaviour records.",
        "fields": ["can_access_discipline", "can_view_events"],
    },
    "accounts": {
        "label": "Bursar / Accountant",
        "short": "Accountant Dashboard",
        "description": "Fees, payments, accounting and the accountant dashboard.",
        "fields": [
            "can_manage_accountant", "can_manage_fees",
            "can_add_fee_payment", "can_view_fee_records",
            "can_manage_accounting",
        ],
    },
    "library": {
        "label": "Librarian",
        "short": "Library",
        "description": "Catalog, circulation, digital library and library reports.",
        "fields": ["can_access_library"],
    },
    "hr": {
        "label": "HR & Payroll",
        "short": "HR & Payroll",
        "description": "Staff records, payroll runs and HR services.",
        "fields": [
            "can_manage_hr", "can_manage_staff", "can_manage_teachers",
            "can_view_teacher_records", "can_view_teacher_attendance",
        ],
    },
    "transport": {
        "label": "Transport & Fleet",
        "short": "Transport & Fleet",
        "description": "Routes, vehicles, fleet and transport operations.",
        "fields": ["can_access_transport"],
    },
    "communication": {
        "label": "Communication & Media",
        "short": "Communication & News",
        "description": "Messages, alerts and the school news centre.",
        "fields": ["can_access_communication", "can_view_events"],
    },
    "store": {
        "label": "Store Manager",
        "short": "ERP & Operations",
        "description": "ERP, procurement, inventory, assets and operations.",
        "fields": ["can_access_erp", "can_manage_assets"],
    },
    "class_teacher": {
        "label": "Class Teacher",
        "short": "Class Teacher",
        "description": "Attendance, marks and results for assigned classes.",
        "fields": [
            "can_upload_marks", "can_view_results", "can_mark_attendance",
            "can_view_exam_results", "can_view_attendance_records",
        ],
    },
}

TASK_CHOICES = [
    ("", "No additional task — grant access manually"),
] + [
    (key, f"{preset['label']} — {preset['short']}")
    for key, preset in TASK_PRESETS.items()
]


def task_fields(task):
    """Permission field names granted by ``task`` (empty for unknown/custom)."""
    preset = TASK_PRESETS.get((task or "").strip())
    return list(preset["fields"]) if preset else []


def apply_task_permissions(permission, task):
    """Grant a preset's module permissions on a Teacher/StaffPermission.

    Existing grants are preserved. Returns the list of fields that changed.
    """
    if permission is None:
        return []
    changed = []
    for field in task_fields(task):
        if not getattr(permission, field, False):
            setattr(permission, field, True)
            changed.append(field)
    if changed:
        permission.save(update_fields=changed)
    return changed
