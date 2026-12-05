"""Context processor for the Tuition Room.

Provides mode-aware flags to every ``results/tuition/*`` template without
touching the 34 individual views:

- ``is_full_school_tenant`` — True only for Type A tenants; gates the
  "Back to School Admin" footer link. Standalone (``tuition_only``)
  tenants must never see non-Tuition navigation.
- ``tuition_role_badge`` — friendly role label for the topbar avatar.
- ``tuition_has_portals`` — flips the Portals nav section on now that the
  Parent/Student portal admin pages exist (Phase 1 STEP 8/9).
- ``tuition_side_sub`` — plan + days-left card under the sidebar logo, the
  same live countdown the school admin dashboard shows. Only computed for
  Tuition Room requests so no other page pays for the extra query.
"""

from django.utils import timezone

#: Template the library module's shell should extend while the visitor is
#: browsing the library *from* the Tuition Room (``base_library.html``
#: already honours ``shell_base`` — see modules/library/templates).
TUITION_SHELL = "results/tuition/base.html"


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

    context = {
        "is_full_school_tenant": is_full_school,
        "tuition_role_badge": badge,
        "tuition_has_portals": True,  # Phase 1 portals are live
    }
    context.update(_portal_shell(user, school, role))
    if _is_tuition_request(request) and not context.get("portal_name"):
        # Admin shell only — students and tutors see their own portal chrome.
        context["tuition_side_sub"] = sidebar_subscription(school)
    return context


def _is_tuition_request(request):
    """True only while the visitor is inside the Tuition Room."""
    resolver = getattr(request, "resolver_match", None)
    url_name = (getattr(resolver, "url_name", None) or "")
    if url_name.startswith("tuition"):
        return True
    return (getattr(request, "path", "") or "").startswith("/tuition/")


def sidebar_subscription(school):
    """Plan, days left and urgency for the sidebar countdown card.

    The platform subscription is the thing both the school admin and the
    Control Tower treat as the billing relationship, so it wins when present.
    A standalone centre without one still gets a countdown from its Tuition
    product entitlement rather than an empty card.
    """
    if school is None:
        return None
    from .models import SchoolSubscription, TuitionEntitlement

    today = timezone.localdate()
    sub = (SchoolSubscription.objects.filter(school=school)
           .select_related("plan").first())
    if sub is not None:
        end = sub.end_date
        days = max((end - today).days, 0) if end else 0
        valid = bool(end and sub.is_active and end >= today)
        label = sub.plan.name if sub.plan else sub.get_plan_type_display()
        return {
            "kind": "subscription",
            "plan_label": label,
            "days_left": days,
            "is_valid": valid,
            "end_date": end,
            "status": _urgency(valid, days),
        }

    ent = TuitionEntitlement.objects.filter(school=school).first()
    if ent is None or ent.end_date is None:
        return None
    days = max((ent.end_date - today).days, 0)
    valid = ent.effective_status() in ("active", "trial")
    return {
        "kind": "tuition",
        "plan_label": f"Tuition · {ent.get_plan_display()}",
        "days_left": days,
        "is_valid": valid,
        "end_date": ent.end_date,
        "status": _urgency(valid, days),
    }


def _urgency(valid, days):
    if not valid:
        return "danger"
    if days <= 7:
        return "danger"
    if days <= 30:
        return "warn"
    return "ok"


#: Module switches a CEO can flip off per school. Students keep *seeing* the
#: navigation item (it is part of the product), but it renders locked and the
#: locked-feature modal opens instead of a silent redirect.
_STUDENT_FEATURES = ("library", "exams", "results", "timetable", "attendance", "classes")


def _portal_shell(user, school, role):
    """Pick the sidebar shell for this viewer.

    The shell is decided from the *account*, never from a querystring, and it
    is resolved by one context processor so every existing route renders the
    right navigation without touching the 34 individual views.

    Returns ``portal_name`` / ``portal_nav_template`` / ``portal_brand`` plus
    ``tuition_sections`` (the lock map for manager accounts) and
    ``tuition_features`` (module switches for students).
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return {}

    out = {}

    if role == "student":
        from .tuition_auth import SECTION_FLAGS
        out.update({
            "portal_name": "student",
            "portal_nav_template": "results/tuition/nav_student.html",
            "portal_brand": "Learning Portal",
            "tuition_sections": {s: True for s in SECTION_FLAGS},
        })
        features = {k: True for k in _STUDENT_FEATURES}
        if school is not None:
            from .models import SchoolFeatureAccess
            fa = SchoolFeatureAccess.objects.filter(school=school).values(*_STUDENT_FEATURES).first()
            if fa:
                features = {k: bool(fa.get(k, True)) for k in _STUDENT_FEATURES}
        out["tuition_features"] = features
        return out

    if role in ("teacher", "staff"):
        # Staff are never assigned a tuition class, but a *linked* member of
        # staff still belongs in the tutor workspace rather than the admin one.
        from .tuition_auth import SECTION_FLAGS, allowed_sections, linked_tutor
        tutor = linked_tutor(user, school)
        # allowed_sections() looks the same tutor row up again; only call it
        # when there is one, otherwise the answer is the full flag set.
        granted = set(SECTION_FLAGS) if tutor is None else allowed_sections(user, school)
        out["tuition_sections"] = {s: (s in granted) for s in SECTION_FLAGS}
        if tutor is not None:
            out.update({
                "portal_name": "tutor",
                "portal_nav_template": "results/tuition/nav_tutor.html",
                "portal_brand": "Tutor Portal",
            })
        # A school teacher who does not tutor here keeps the admin shell and
        # is still denied by tuition_guard wherever their flags say no.
        return out

    # Admin / CEO / superuser and every other account keep the admin shell,
    # where every section is open to them by definition.
    from .tuition_auth import SECTION_FLAGS
    out["tuition_sections"] = {s: True for s in SECTION_FLAGS}
    return out


def tuition_library_shell(request):
    """Keep library pages inside the Tuition Room shell.

    Rules:
      * A **standalone tuition tenant** always gets the Tuition Room shell —
        it has no school system to fall back to.
      * A visitor who entered the library from the Tuition Room keeps the
        shell for as long as they browse library pages (``tuition_library``
        sets the sticky flag); the first non-library page clears it, so the
        school side of a shared library stays untouched.

    Also injects ``section = "library"`` so the Tuition Room sidebar
    highlights the active entry. Returns nothing on ordinary pages, so the
    default ``base.html`` shell keeps applying everywhere else.
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}

    resolver = getattr(request, "resolver_match", None)
    # ``ResolverMatch.namespace`` is the live namespace (``app_namespace``
    # is not populated on every resolver) — this distinction is what made
    # the sticky flag evaporate on the first navigation.
    namespace = (getattr(resolver, "namespace", None)
                 or getattr(resolver, "app_namespace", None) or "")
    url_name = getattr(resolver, "url_name", None) or ""
    school = getattr(user, "school", None)
    standalone = (school is not None and getattr(
        school, "tenant_mode", "full_school") == "tuition_only")

    # Both the tuition entry points (/tuition/library/…) and the library's
    # own namespaced routes count as "inside the library".
    in_library = (namespace == "module_library" or
                  url_name in ("tuition_library", "tuition_library_kiosk"))

    if in_library:
        if standalone or request.session.get("tuition_library"):
            request.session["tuition_library"] = True
            return {"shell_base": TUITION_SHELL, "section": "library"}
        return {}

    # Any non-library page ends the sticky library session shell.
    if request.session.get("tuition_library"):
        request.session.pop("tuition_library", None)
    return {}
