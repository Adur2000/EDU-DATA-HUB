"""Template context for the combined Admissions surface.

The school admin sidebar has a single **Admissions** entry (the student
register at ``student_list``). The Admissions Centre lives *inside* that page
as a second tab, so both tabs need the same small, live summary: how many
learners are registered and how many applications are in the pipeline.

The counts are only computed on the two tabs of that surface (and are filled
from the same ``services.dashboard_stats`` the Centre itself uses), so no
other page pays for the queries.
"""

from django.db import DatabaseError

from results.models import Student
from results.utils.school import get_school

from . import services

#: Resolver names that belong to the Admissions surface.
SURFACE_VIEWS = {"student_list"}
SURFACE_NAMESPACE = "module_admissions"


def admissions_surface(request):
    match = getattr(request, "resolver_match", None)
    if match is None:
        return {}

    namespace = getattr(match, "namespace", "") or ""
    view_name = getattr(match, "view_name", "") or ""
    if namespace != SURFACE_NAMESPACE and view_name not in SURFACE_VIEWS:
        return {}

    tab = "register" if view_name in SURFACE_VIEWS else "centre"

    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"adm_surface_tab": tab, "adm_surface": None}

    try:
        school = get_school(user)
        if school is None:
            return {"adm_surface_tab": tab, "adm_surface": None}
        stats = services.dashboard_stats(school)
        # The Student register view already counted the school in its header
        # aggregate; reuse that number instead of a second COUNT(*).
        learners = getattr(request, "_student_register_total", None)
        if learners is None:
            learners = Student.objects.filter(school=school).count()
    except DatabaseError:
        # The app is installed but its tables are not migrated yet.
        return {"adm_surface_tab": tab, "adm_surface": None}

    ready_to_enrol = max(stats["offers_accepted"] - stats["enrolled"], 0)
    return {
        "adm_surface_tab": tab,
        "adm_surface": {
            "learners": learners,
            "applications": stats["applications"],
            "enquiries": stats["enquiries"],
            "awaiting_review": stats["awaiting_review"],
            "documents_missing": stats["documents_missing"],
            "assessments_pending": stats["assessments_pending"],
            "offers_issued": stats["offers_issued"],
            "ready_to_enrol": ready_to_enrol,
            "enrolled": stats["enrolled"],
            "pending": (stats["awaiting_review"] + stats["documents_missing"]
                        + stats["assessments_pending"]),
        },
    }
