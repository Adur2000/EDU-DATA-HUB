"""Tenant ownership checks for sensitive uploaded files.

``srms.urls.protected_media`` already refuses anonymous access to private
uploads, but a signed-in user from School A could still open a file belonging
to School B if they knew (or guessed) its path under ``/media/``. Upload paths
carry no tenant segment, so the only reliable owner is the database row that
references the file. This module resolves that row and compares its school
with the caller's school.

The policy is deny-by-default for the prefixes listed below: if no owning row
can be found, the file is not served. That intentionally breaks direct links
to orphaned uploads, which is the safe direction for identity documents,
payslips and photographs.
"""

from django.apps import apps
from django.db.models import Q

from .help_reachout import is_control_tower

#: path prefix -> (app label, model, file fields that may own the path)
OWNED_PREFIXES = {
    "student_photos/": ("results", "Student", ("photo",)),
    "teacher_photos/": ("results", "Teacher", ("photo",)),
    "staff_photos/": ("results", "StaffRecord", ("photo",)),
    "staff_documents/": (
        "results", "StaffRecord", ("police_clearance", "national_id_file"),
    ),
    "payslips/": ("results", "PayrollRecord", ("payslip_pdf",)),
}


def owning_school_ids(path):
    """Return ``(school_ids, is_owned_prefix)`` for a media path.

    ``school_ids`` is the set of schools whose records reference the file.
    A prefix may be owned but have no rows (orphaned file), in which case the
    set is empty and access is refused.
    """
    for prefix, (app_label, model_name, fields) in OWNED_PREFIXES.items():
        if not path.startswith(prefix):
            continue
        model = apps.get_model(app_label, model_name)
        query = Q()
        for field in fields:
            query |= Q(**{field: path})
        return (
            set(model.objects.filter(query).values_list("school_id", flat=True)),
            True,
        )
    return set(), False


def user_may_read_media(user, path):
    """True when ``user`` may read ``path`` under the tenant policy."""
    school_ids, owned = owning_school_ids(path)
    if not owned:
        # Not a policed prefix: protected_media's authentication rule applies.
        return True
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if is_control_tower(user):
        return True
    # Ask the single resolver, not ``user.school``: a school admin's school
    # lives on their SchoolAdmin profile, and a group member's on the school
    # they switched to. Reading the raw FK denied owners their own files and
    # ignored the validated group context.
    from . import tenant

    school = tenant.resolve_user_school(user)
    if school is None:
        return False
    return school.pk in school_ids
