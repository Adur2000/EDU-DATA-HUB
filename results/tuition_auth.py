"""Tuition Management authorization — the single source of truth.

Every tuition route composes its decorators like this::

    @login_required
    @tuition_guard("finance")
    def tuition_finance(request): ...

``tuition_guard`` checks, in order, independently of the template layer:

1. Authenticated (``login_required`` above it).
2. Role — students/parents are bounced out of management surfaces entirely.
3. Tenant context resolved SERVER-SIDE from the user's own record — never
   from a school id, querystring or POST field.
4. Entitlement — :class:`results.models.TuitionEntitlement` when present,
   otherwise the documented legacy rule (see ``entitlement_for``).
5. School-level permission ``can_manage_tuition`` (admins pass inside
   ``has_perm_flag``, exactly like ``require_perm`` does today).
6. The per-tutor ``TuitionTeacherAccess`` section flag — only for a login
   user who is linked to a ``TuitionRoomTeacher`` (explicit ``user`` FK or an
   exact email match inside the same school). Admins are managers and are not
   subject to the flags; unlinked teachers keep whatever their school-level
   ``can_manage_tuition`` grant gives them.

Policy decisions (explicit, per spec §5C.5):
* **No grace period.** Suspended/expired/not-enabled blocks ALL tuition
  surfaces — pages, POST actions, exports, portals and background reminders.
  Only the Control Tower keeps access, for administrative recovery.
* Missing ``TuitionTeacherAccess`` row for a linked tutor = every section
  denied (least privilege); the Admin Room creates the row and grants flags.
"""

from datetime import date
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.urls import reverse

from .models import (
    SchoolControl,
    SchoolFeatureAccess,
    SchoolSubscription,
    TuitionEntitlement,
    TuitionRoomTeacher,
)

#: Section key -> TuitionTeacherAccess flag guarding it.
SECTION_FLAGS = {
    "subjects": "can_subjects",
    "teachers": "can_teachers",
    "sessions": "can_sessions",
    "live": "can_sessions",
    "students": "can_students",
    "assessment": "can_assessment",
    "timetable": "can_timetable",
    "attendance": "can_attendance",
    "finance": "can_finance",
    "admin": "can_admin",
    "analytics": "can_analytics",
}

#: Roles that run the management surfaces of the product.
# A group head office login manages tuition for every campus in its group.
_MANAGER_ROLES = ("admin", "teacher", "staff")


def is_tuition_manager(user):
    """Management surface: school staff, or a group head that belongs to a group."""
    if getattr(user, "role", "") in _MANAGER_ROLES:
        return True
    from .group_access import is_group_head

    return is_group_head(user)


def resolve_school(user):
    """Server-side tenant context for a tuition user (never from the request)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return getattr(user, "school", None)


def entitlement_for(school):
    """Effective Tuition Management entitlement for one school.

    Thin wrapper over :func:`entitlement_map` (same policy, single row).
    """
    if school is None:
        return _DENIED_NO_WORKSPACE
    from .feature_access import cached_entitlement
    return cached_entitlement(school, _entitlement_one_school)


def _entitlement_one_school(school):
    """Resolve one school's entitlement from rows already read this request.

    Same policy as :func:`entitlement_map`, but the control, feature and
    subscription rows come from ``feature_access`` so the dashboard header
    and sidebar do not SELECT them a second time.
    """
    from .feature_access import access_row, control_row, subscription_row

    control = control_row(school)
    access = access_row(school)
    sub = subscription_row(school)
    ent = (TuitionEntitlement.objects.filter(school=school)
           .select_related("updated_by").first())
    return _entitlement_one(
        school,
        suspended=bool(control is not None and control.is_suspended),
        ent=ent,
        feature_on=None if access is None else access.tuition,
        sub=sub,
    )


_DENIED_NO_WORKSPACE = {
    "allowed": False,
    "status": "disabled",
    "label": "No workspace",
    "reason": "No tuition workspace is linked to this account.",
}


def entitlement_map(schools):
    """``{school.pk: entitlement dict}`` with exactly four queries total,
    regardless of how many schools are passed (used by the Control Tower
    customer table and the bulk policy checks).

    Resolution order per school:
      1. Platform suspension (``SchoolControl.is_suspended``) always wins.
      2. An explicit :class:`TuitionEntitlement` row is authoritative
         (including expiry derived from ``end_date``).
      3. Legacy rule (no row — grandfathered customers, never backfilled):
         tuition-only tenants are allowed (they bought only this product);
         full-school tenants are allowed while the ``SchoolFeatureAccess``
         module flag is on and their platform subscription is not explicitly
         expired/inactive.
    """
    schools = [s for s in schools if s is not None]
    if not schools:
        return {}
    ids = [s.pk for s in schools]

    from .models import SchoolControl, SchoolFeatureAccess, SchoolSubscription

    controls = {c.school_id: c.is_suspended for c in
                SchoolControl.objects.filter(school_id__in=ids).only(
                    "school_id", "is_suspended")}
    ents = {e.school_id: e for e in
            TuitionEntitlement.objects.filter(school_id__in=ids).select_related(
                "updated_by")}
    access = {a.school_id: a.tuition for a in
              SchoolFeatureAccess.objects.filter(school_id__in=ids).only(
                  "school_id", "tuition")}
    subs = {s.school_id: s for s in
            SchoolSubscription.objects.filter(school_id__in=ids).only(
                "school_id", "plan_type", "is_active")}

    out = {}
    for school in schools:
        out[school.pk] = _entitlement_one(
            school,
            suspended=controls.get(school.pk, False),
            ent=ents.get(school.pk),
            feature_on=access.get(school.pk),
            sub=subs.get(school.pk),
        )
    return out


def _entitlement_one(school, *, suspended, ent, feature_on, sub):
    if suspended:
        return {
            "allowed": False,
            "status": "suspended",
            "label": "Suspended",
            "reason": "This school account is suspended by the platform operator.",
        }

    if ent is not None:
        status = ent.effective_status()
        labels = dict(ent.STATUS_CHOICES)
        reason = ""
        if status == "expired":
            reason = (f"Tuition Management expired on {ent.end_date:%d %b %Y}."
                      if ent.end_date else "Tuition Management has expired.")
        elif status == "suspended":
            reason = "Tuition Management has been suspended by the platform operator."
        elif status == "disabled":
            reason = "Tuition Management is not enabled for this school yet."
        return {
            "allowed": ent.allows_access(),
            "status": status,
            "label": labels.get(status, status.title()),
            "reason": reason,
        }

    # ── Legacy rule (no explicit record — see module docstring) ──────────
    if getattr(school, "tenant_mode", "full_school") == "tuition_only":
        return {
            "allowed": True,
            "status": "legacy",
            "label": "Standalone customer",
            "reason": "",
        }

    if feature_on is False:
        return {
            "allowed": False,
            "status": "disabled",
            "label": "Not enabled",
            "reason": "Tuition Management is switched off for this school.",
        }

    if sub is not None and (sub.plan_type == "expired" or not sub.is_active):
        return {
            "allowed": False,
            "status": "expired",
            "label": "Expired",
            "reason": "The school's platform subscription has expired.",
        }

    return {
        "allowed": True,
        "status": "legacy",
        "label": "Active",
        "reason": "",
    }


def linked_tutor(user, school):
    """The ``TuitionRoomTeacher`` this login user operates as, or ``None``.

    Match order: the explicit ``user`` FK first, then an exact email match
    inside the same school (legacy rows created before the FK existed).
    """
    if school is None:
        return None
    tutor = TuitionRoomTeacher.objects.filter(school=school, user=user).first()
    if tutor is not None:
        return tutor
    email = (getattr(user, "email", "") or "").strip().lower()
    if not email:
        return None
    return TuitionRoomTeacher.objects.filter(
        school=school, email__iexact=email).first()


def allowed_sections(user, school):
    """Set of section keys this user may use — drives quick actions in UI.

    Managers (platform operators / school admins) get every section; a linked
    tutor gets exactly the sections their ``TuitionTeacherAccess`` flags allow.
    """
    role = getattr(user, "role", "")
    if getattr(user, "is_superuser", False) or role in ("ceo", "super_admin", "admin"):
        return set(SECTION_FLAGS)
    tutor = linked_tutor(user, school)
    if tutor is None:
        # Unlinked teacher/staff with can_manage_tuition: treated as a
        # delegated manager (the school-level grant is the explicit decision).
        return set(SECTION_FLAGS)
    access = getattr(tutor, "access", None) if tutor else None
    if access is None:
        return set()
    return {sec for sec, flag in SECTION_FLAGS.items() if getattr(access, flag, False)}


def _deny_entitlement(request):
    messages.error(
        request,
        "Tuition Management is unavailable for this workspace. "
        "Contact your institution administrator or the platform operator.",
    )
    return redirect("tuition_access_denied")


def tuition_guard(section=""):
    """See module docstring. Compose UNDER ``@login_required``."""
    flag = SECTION_FLAGS.get(section)

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            role = getattr(user, "role", "") or ""

            if not user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())

            # Platform operators administer the product from the Control Tower
            # and may also open a school's tuition room directly.
            if user.is_superuser or role in ("ceo", "super_admin"):
                return view_func(request, *args, **kwargs)

            # 2. Role gate — portals and management surfaces never mix.
            if role in ("student", "parent"):
                messages.error(
                    request,
                    "This area is for tuition administrators and tutors.",
                )
                return redirect(
                    "parent_dashboard" if role == "parent" else "student_dashboard")
            if not is_tuition_manager(user):
                messages.error(request, "You do not have access to Tuition Management.")
                return redirect("login")

            # 3. Tenant context, server-side.
            school = resolve_school(user)
            if school is None:
                messages.error(
                    request, "No tuition workspace is linked to this account.")
                return redirect("login")

            # 4. Entitlement (pages, POSTs, exports and portals alike).
            if not entitlement_for(school)["allowed"]:
                return _deny_entitlement(request)

            # 5. School-level permission.
            #    Bypass rules (both explicit product decisions):
            #      a) a tuition-only tenant has NO school permission matrix —
            #         it bought this product alone, so the entitlement (step 4)
            #         is the gate;
            #      b) a login created for a Tuition Room tutor is governed by
            #         its own TuitionTeacherAccess flags (step 6), not by a
            #         school-wide grant it can never hold a record for.
            #    Unlinked teachers/staff of a full-school tenant still need
            #    the school-level grant, exactly as before.
            from .views import has_perm_flag
            school_is_tuition_only = (
                getattr(school, "tenant_mode", "full_school") == "tuition_only")
            tutor_record = linked_tutor(user, school)
            is_linked_tutor = tutor_record is not None
            # Teachers use the read/write Tutor Portal, never the admin room —
            # even if a school-level can_manage_tuition flag is left over.
            if (role == "teacher" and not school_is_tuition_only
                    and not is_linked_tutor):
                messages.error(
                    request,
                    "Teachers use the Tutor Portal. Ask your tuition "
                    "administrator to link your tutor profile.",
                )
                return redirect("teacher_dashboard")
            if not has_perm_flag(user, "can_manage_tuition") and not (
                    school_is_tuition_only or is_linked_tutor):
                messages.error(
                    request,
                    "You do not have permission to access Tuition Management. "
                    "Ask your school admin to enable it for you.",
                )
                if role == "teacher":
                    return redirect("teacher_dashboard")
                if role == "staff":
                    return redirect("staff_dashboard")
                return redirect("login")

            # 5b. A linked tutor's own flags are the control — if none are
            #     granted, they may not enter the room at all (the dashboard
            #     is part of the room, and it carries money figures). Admins
            #     are managers and never fall under tutor flags.
            if (is_linked_tutor and not school_is_tuition_only
                    and role in ("teacher", "staff")):
                _tutor_access = getattr(tutor_record, "access", None)
                if _tutor_access is None or not any(
                        getattr(_tutor_access, f, False)
                        for f in SECTION_FLAGS.values()):
                    messages.error(
                        request,
                        "Your Tuition Room access has not been granted yet. "
                        "Ask the tuition administrator to enable your sections "
                        "in the Admin Room.",
                    )
                    return redirect("login")

            # 6. Per-tutor section flag (linked tutors only).
            if section and role in ("teacher", "staff"):
                tutor = tutor_record
                if tutor is not None:
                    access = getattr(tutor, "access", None)
                    if access is None or not getattr(access, flag, False):
                        messages.error(
                            request,
                            f"You do not have \"{section}\" access in the "
                            "Tuition Room. Ask the tuition administrator to "
                            "grant it in the Admin Room.",
                        )
                        return redirect("tuition_dashboard")

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def tuition_portal_guard(roles):
    """Entitlement + role gate for the parent/student tuition portals.

    Deliberately does NOT require ``can_manage_tuition`` — portals are
    read-only self-service and are restricted by link ownership inside the
    views themselves.
    """
    roles = tuple(roles)

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = request.user
            role = getattr(user, "role", "") or ""
            if not user.is_authenticated:
                from django.contrib.auth.views import redirect_to_login
                return redirect_to_login(request.get_full_path())
            if user.is_superuser or role in ("ceo", "super_admin"):
                return view_func(request, *args, **kwargs)
            if role not in roles:
                from django.http import Http404
                raise Http404()
            school = resolve_school(user)
            if school is None or not entitlement_for(school)["allowed"]:
                messages.error(
                    request,
                    "This portal is unavailable — the tuition subscription "
                    "has expired or is suspended.",
                )
                home = {"parent": "parent_dashboard",
                        "student": "student_dashboard"}.get(role, "login")
                return redirect(home)
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def lands_in_tuition_room(user):
    """Where a fresh sign-in should land: the Tuition Room or the school system.

    True for
      * every manager-role user of a **standalone tuition tenant**
        (``tenant_mode = tuition_only`` — the product IS the room), and
      * a login that exists only as a **Tuition Room tutor**: linked to a
        ``TuitionRoomTeacher`` while holding no school Teacher or StaffRecord
        (school teachers/staff keep their own dashboards).

    Students and parents always keep their portal landings — the tuition
    portals are reached through their own routes, not the management room.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return False
    if not is_tuition_manager(user):
        return False
    school = getattr(user, "school", None)
    if school is None:
        return False
    if getattr(school, "tenant_mode", "full_school") == "tuition_only":
        return True
    if linked_tutor(user, school) is None:
        return False
    from .models import StaffRecord, Teacher
    has_school_job = Teacher.objects.filter(
        school=school, user=user).exists() or StaffRecord.objects.filter(
        school=school, user=user).exists()
    return not has_school_job


def tuition_home_for(user):
    """Where a tuition identity lands, or ``None`` when it has none.

    The single answer to "which tuition destination does this account own?"
    It is consumed by ``portal_views._home_for_role``, which in turn drives
    ``login_view``, the shared shell's ``home_url``, ``portal_login`` and the
    news redirect — so every caller resolves destinations the same way.

    Before this existed the decision was duplicated: ``login_view`` had its
    own ladder (twice, in that module) while ``_home_for_role`` had a second
    ladder with no tuition awareness at all, so a login created through
    Tuition Management reached the ordinary school Teacher Dashboard the
    moment anything other than the login POST resolved its home.

    Rules (spec §5 table):

      * **Tuition-only tenants** — parents and students enter their own
        portal; every other manager-role login enters the Tuition Room.
      * **A login that exists only for tuition** — a full-school student or
        parent whose sole record is a ``TuitionStudentUserLink`` has no school
        dashboard to go to (the school student dashboard hard-bounces such
        accounts back to ``login``), so it enters the tuition portal too.
      * **Full-school tenants, otherwise** — a login that exists *only* as a
        Tuition Room tutor enters the Tuition Room. Its generic
        ``role='teacher'`` never wins the decision.
      * Anything else returns ``None`` so the school ladder decides, keeping
        ordinary school teachers, students, parents and admins exactly where
        they were (spec §3E/§3F — multi-role accounts keep their school home).

    Cheap by design: this runs on every authenticated page render through
    ``portal_shell``'s ``home_url``, so the role is checked before any
    database access and the tuition-only path costs nothing but the school.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if getattr(user, "is_superuser", False):
        return None
    role = getattr(user, "role", "") or ""
    if role not in ("parent", "student") and not is_tuition_manager(user):
        return None
    school = getattr(user, "school", None)
    if school is None:
        return None
    tuition_only = getattr(school, "tenant_mode", "full_school") == "tuition_only"

    if role in ("parent", "student"):
        if not tuition_only and not _tuition_only_portal_user(user, role):
            return None
        return "tuition_parent_portal" if role == "parent" \
            else "tuition_student_portal"

    return "tuition_dashboard" if lands_in_tuition_room(user) else None


def _tuition_only_portal_user(user, role):
    """True when this login exists *only* for tuition (no school portal).

    A full-school student/parent who is also a school student keeps the school
    portal — the tuition portal stays reachable from there (spec §3F). Only a
    login with a tuition link and no school-side record is redirected, because
    for that account the school dashboard is a dead end.
    """
    from .models import TuitionStudentUserLink

    if role == "student":
        if not TuitionStudentUserLink.objects.filter(
                student_user=user).exists():
            return False
        return getattr(user, "student_profile", None) is None

    if not TuitionStudentUserLink.objects.filter(parent=user).exists():
        return False
    from .portal import parent_children
    return not parent_children(user)


def entitled_tuition_school_ids():
    """Ids of schools with tuition data whose entitlement still allows access.

    Used by background jobs (reminders) so they stop the moment an
    entitlement is suspended or expires. Only schools that actually own
    tuition records are considered, so the scan stays small."""
    from django.db.models import Q

    from .models import School

    candidates = School.objects.filter(
        Q(tenant_mode="tuition_only")
        | Q(tuition_room_students__isnull=False)
        | Q(tuition_sessions__isnull=False)
        | Q(tuition_entitlement__isnull=False)
    ).distinct()
    return [s.pk for s in candidates if entitlement_for(s)["allowed"]]


@login_required
def tuition_access_denied(request):
    """Explains WHY Tuition Management is unavailable — no tuition data here,
    so it is safe to render for any signed-in user whose entitlement failed."""
    school = resolve_school(request.user)
    ent = entitlement_for(school)
    return render(request, "results/tuition/access_denied.html", {
        "entitlement": ent,
        "school": school,
        "is_platform_user": bool(
            request.user.is_superuser
            or getattr(request.user, "role", "") in ("ceo", "super_admin")
        ),
    })