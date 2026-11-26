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
        "description": "Marks, exams, results, classes, lesson plans and academic reports.",
        "fields": [
            "can_upload_marks", "can_view_results", "can_manage_exams",
            "can_manage_classes", "can_manage_subjects", "can_manage_streams",
            "can_view_analytics", "can_view_timetable", "can_export_results",
            "can_upload_summary", "can_manage_approvals",
            "can_view_exam_results", "can_view_attendance_records",
            "can_access_curriculum",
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
            "can_access_curriculum",
        ],
    },
    "curriculum": {
        "label": "Lesson Plans & Schemes",
        "short": "Curriculum",
        "description": "Curriculum planning, schemes of work and lesson plans.",
        "fields": ["can_access_curriculum"],
    },
}

TASK_CHOICES = [
    ("", "No additional task — grant access manually"),
] + [
    (key, f"{preset['label']} — {preset['short']}")
    for key, preset in TASK_PRESETS.items()
]


def normalize_tasks(value):
    """Normalise a task selection to an ordered list of known preset keys.

    Accepts a single key (older callers and API clients), a list of keys, or a
    ``request.POST.getlist("task")`` result, so one person can be given several
    modules at once. Unknown and blank values are dropped.
    """
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    else:
        values = list(value)
    keys = []
    for raw in values:
        key = str(raw or "").strip()
        if key and key in TASK_PRESETS and key not in keys:
            keys.append(key)
    return keys


def task_labels(tasks):
    """Preset labels for a selection, for messages and summaries."""
    return [TASK_PRESETS[key]["label"] for key in normalize_tasks(tasks)]


def task_options(selected=None):
    """Template-ready rows for the multi-module picker.

    ``selected`` may be any selection this module accepts; it is used to tick
    the presets a person already has when an edit form opens.
    """
    chosen = set(normalize_tasks(selected))
    return [
        {
            "key": key,
            "label": preset["label"],
            "short": preset["short"],
            "description": preset["description"],
            "checked": key in chosen,
        }
        for key, preset in TASK_PRESETS.items()
    ]


def task_fields(task):
    """Permission field names granted by ``task`` (empty for unknown/custom)."""
    preset = TASK_PRESETS.get((task or "").strip())
    return list(preset["fields"]) if preset else []


def apply_task_permissions(permission, task):
    """Grant one preset's module permissions on a Teacher/StaffPermission."""
    return apply_tasks(permission, [task])


def apply_tasks(permission, tasks):
    """Grant several presets at once on one permission row.

    The union of every selected preset's fields is written in a single save, so
    granting three modules costs one UPDATE instead of three. Existing grants
    are preserved and nothing is ever turned off. Returns the changed fields.
    """
    if permission is None:
        return []
    wanted = []
    for key in normalize_tasks(tasks):
        for field in TASK_PRESETS[key]["fields"]:
            if field not in wanted:
                wanted.append(field)
    changed = [f for f in wanted if not getattr(permission, f, False)]
    if changed:
        for field in changed:
            setattr(permission, field, True)
        permission.save(update_fields=changed)
    return changed


def apply_task_to_teacher(teacher, tasks):
    """Apply task presets to a teacher's and their staff-record permissions.

    A teacher is also a staff member, and the two portals resolve different
    permission rows. Granting only one of them left the task missing from
    the other workspace, so both are kept in step. ``tasks`` may be one key or
    several.
    """
    from results.models import StaffPermission, TeacherPermission

    keys = normalize_tasks(tasks)
    if not keys:
        return []
    changed = []
    perm, _ = TeacherPermission.objects.get_or_create(teacher=teacher)
    changed += apply_tasks(perm, keys)
    staff = getattr(teacher, "staff_record", None)
    if staff is not None:
        staff_perm, _ = StaffPermission.objects.get_or_create(staff=staff)
        changed += apply_tasks(staff_perm, keys)
    return changed


def apply_task_to_staff(staff, tasks):
    """Apply task presets to a staff record and, when linked, their teacher row."""
    from results.models import StaffPermission, TeacherPermission

    keys = normalize_tasks(tasks)
    if not keys:
        return []
    changed = []
    staff_perm, _ = StaffPermission.objects.get_or_create(staff=staff)
    changed += apply_tasks(staff_perm, keys)
    if staff.teacher_id:
        teacher_perm, _ = TeacherPermission.objects.get_or_create(teacher=staff.teacher)
        changed += apply_tasks(teacher_perm, keys)
    return changed


#: Friendly labels for the permission flags shown in the staff/teacher views.
MODULE_FIELD_LABELS = {
    "can_access_library": "Library",
    "can_access_sports": "Sports & Clubs",
    "can_access_transport": "Transport & Fleet",
    "can_access_health": "Health & Medical",
    "can_access_accommodation": "Accommodation",
    "can_access_discipline": "Discipline",
    "can_access_communication": "Communication",
    "can_access_erp": "ERP & Operations",
    "can_access_curriculum": "Curriculum",
    "can_manage_hr": "HR & Payroll",
    "can_manage_accountant": "Accountant Dashboard",
    "can_manage_fees": "Fees",
    "can_mark_attendance": "Attendance",
    "can_view_results": "Results",
    "can_upload_marks": "Marks Entry",
}


def matched_task_keys(permission):
    """Keys of the task presets fully enabled on a permission row."""
    if permission is None:
        return []
    keys = []
    for key, preset in TASK_PRESETS.items():
        if preset["fields"] and all(
            getattr(permission, field, False) for field in preset["fields"]
        ):
            keys.append(key)
    return keys


def matched_task_labels(permission):
    """Task presets fully enabled on a permission row."""
    if permission is None:
        return []
    return [TASK_PRESETS[key]["label"] for key in matched_task_keys(permission)]


def module_access_summary(permission):
    """A short, human-readable list of the modules this person can open."""
    if permission is None:
        return ""
    labels = []
    for field, label in MODULE_FIELD_LABELS.items():
        if getattr(permission, field, False) and label not in labels:
            labels.append(label)
    if not labels:
        return "No additional module access"
    return ", ".join(labels)
