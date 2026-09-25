"""Context processor for the Tuition Room.

Provides mode-aware flags to every ``results/tuition/*`` template without
touching the 34 individual views:

- ``is_full_school_tenant`` — True only for Type A tenants; gates the
  "Back to School Admin" footer link. Standalone (``tuition_only``)
  tenants must never see non-Tuition navigation.
- ``tuition_role_badge`` — friendly role label for the topbar avatar.
- ``tuition_has_portals`` — flips the Portals nav section on now that the
  Parent/Student portal admin pages exist (Phase 1 STEP 8/9).
"""


def tuition_context(request):
    user = getattr(request, "user", None)
    school = getattr(user, "school", None) if user is not None and getattr(user, "is_authenticated", False) else None

    is_full_school = True
    if school is not None:
        is_full_school = getattr(school, "tenant_mode", "full_school") == "full_school"

    role = getattr(user, "role", "") or ""
    badge = {
        "admin": "Administrator",
        "ceo": "Director",
        "super_admin": "Administrator",
        "teacher": "Tutor",
        "student": "Student",
        "parent": "Parent",
    }.get(role, role.title() if role else "Staff")

    return {
        "is_full_school_tenant": is_full_school,
        "tuition_role_badge": badge,
        "tuition_has_portals": True,  # Phase 1 portals are live
    }
