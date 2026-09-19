"""Grading configuration UI (School Settings → Grading System).

School admins: pick a template, customize rules, save drafts, validate,
activate, archive, preview marks. CEO/Super Admin additionally manages the
global templates. Teachers get read-only views. Everything is tenant-scoped:
a school can only ever touch its own systems.
"""
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .grading import (
    activate_system,
    calculate_grade,
    create_new_version,
    duplicate_for_school,
    get_active_system,
    grade_distribution,
    grading_legend,
    validate_grading_system,
)
from .models import GradingRule, GradingSystem, Result, User

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Access helpers
# ---------------------------------------------------------------------------
def _viewer_school(user):
    """School this user configures grading for (None for superusers).

    Mirrors the app's standard school resolution: explicit profile first
    (SchoolAdmin/Teacher/Student), then the user.school FK used by the rest
    of the codebase (e.g. teacher_list, add_teacher).
    """
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return None
    admin = getattr(user, "schooladmin", None)
    if admin is not None and admin.school_id:
        return admin.school
    teacher = getattr(user, "teacher", None)
    if teacher is not None and teacher.school_id:
        return teacher.school
    student = getattr(user, "student", None)
    if student is not None and student.school_id:
        return student.school
    return user.school  # the FK used across results/views.py (may be None)


def _can_configure(user, school):
    """School admins (role='admin' with a school) and superusers configure.

    Accepts either the SchoolAdmin profile or the role="admin" convention
    used throughout results/views.py.
    """
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if school is None:
        return False
    return hasattr(user, "schooladmin") or getattr(user, "role", "") == "admin"


def _get_school_system_or_404(user, pk):
    """Fetch a school-owned grading system, enforcing tenant isolation."""
    school = _viewer_school(user)
    qs = GradingSystem.objects.filter(school__isnull=False)
    if not user.is_superuser:
        qs = qs.filter(school=school)
    return get_object_or_404(qs.select_related("school"), pk=pk)


def _template_or_404(pk):
    return get_object_or_404(GradingSystem, school__isnull=True, pk=pk)


# ---------------------------------------------------------------------------
# Main pages
# ---------------------------------------------------------------------------
@login_required
def grading_home(request):
    """Template gallery + the school's own grading systems."""
    school = _viewer_school(request.user)
    can_configure = _can_configure(request.user, school)
    is_superuser = request.user.is_superuser
    # Authenticated users with no grading context (no school, no role) get a
    # clean empty page rather than a 404; anonymous users are bounced to login
    # by @login_required already.
    if school is None and not is_superuser and not can_configure:
        return render(request, "results/grading/home.html", {
            "school": None,
            "school_systems": GradingSystem.objects.none(),
            "templates": GradingSystem.objects.none(),
            "active_system": None,
            "can_configure": False,
            "is_superuser": False,
            "no_context": True,
        })

    school_systems = GradingSystem.objects.none()
    if request.user.is_superuser:
        school_systems = (
            GradingSystem.objects.filter(school__isnull=False)
            .select_related("school")
            .order_by("-updated_at")
        )
    elif can_configure:
        school_systems = (
            GradingSystem.objects.filter(school=school)
            .order_by("-status", "-updated_at")
        )

    templates = (
        GradingSystem.objects.filter(school__isnull=True, status="active")
        .prefetch_related("rules")
        .order_by("name")
    )
    active_system = get_active_system(school) if school else None

    return render(request, "results/grading/home.html", {
        "school": school,
        "school_systems": school_systems,
        "templates": templates,
        "active_system": active_system,
        "can_configure": can_configure,
        "is_superuser": request.user.is_superuser,
    })


@login_required
@require_POST
def grading_use_template(request, pk):
    """Copy a global template into an editable school draft."""
    school = _viewer_school(request.user)
    if not _can_configure(request.user, school):
        messages.error(request, "You do not have permission to configure grading.")
        return redirect("grading_home")
    if school is None:
        messages.error(
            request,
            "Global templates cannot be used directly. A school admin copies a "
            "template into their school, where it becomes an editable draft.",
        )
        return redirect("grading_home")

    template = _template_or_404(pk)
    if template.status != "active":
        messages.error(request, "That template is not available.")
        return redirect("grading_home")

    system = duplicate_for_school(template, school, request.user)
    messages.success(
        request,
        f"Created draft \"{system.name}\" from the template. Edit the rules, "
        "then activate when ready.",
    )
    return redirect("grading_detail", pk=system.pk)


@login_required
def grading_create(request):
    """Blank custom grading system."""
    school = _viewer_school(request.user)
    if not _can_configure(request.user, school):
        messages.error(request, "You do not have permission to configure grading.")
        return redirect("grading_home")
    if school is None:
        messages.error(
            request,
            "Select a school context to create a grading system "
            "(superusers manage global templates instead).",
        )
        return redirect("grading_home")

    if request.method == "POST":
        name = (request.POST.get("name") or "").strip()
        if not name:
            messages.error(request, "Give the grading system a name.")
            return redirect("grading_create")
        if GradingSystem.objects.filter(school=school, name=name).exists():
            messages.error(request, f"A grading system named \"{name}\" already exists.")
            return redirect("grading_create")
        system = GradingSystem.objects.create(
            school=school,
            name=name,
            description=(request.POST.get("description") or "").strip(),
            grading_type=request.POST.get("grading_type") or "percentage",
            max_mark=int(request.POST.get("max_mark") or 100),
            passing_mark=int(request.POST.get("passing_mark") or 50),
            status="draft",
            created_by=request.user,
        )
        messages.success(request, f"Draft \"{system.name}\" created. Add grade rules next.")
        return redirect("grading_detail", pk=system.pk)

    return render(request, "results/grading/create.html", {
        "school": school,
        "grading_types": GradingSystem.GRADING_TYPES,
    })


@login_required
def grading_detail(request, pk):
    """Draft editor: rules table, add/edit/delete, validation, preview."""
    system = _get_school_system_or_404(request.user, pk)
    can_configure = _can_configure(request.user, system.school)

    errors = validate_grading_system(system) if can_configure else []
    rules = system.rules.order_by("-min_mark")
    legend = grading_legend(grading_system=system)

    # Live mark preview (server-side — no JS-only validation).
    preview = None
    preview_mark = request.POST.get("preview_mark") if request.method == "POST" else request.GET.get("preview_mark")
    if preview_mark not in (None, ""):
        preview = calculate_grade(preview_mark, grading_system=system)

    context = {
        "system": system,
        "rules": rules,
        "legend": legend,
        "errors": errors,
        "can_configure": can_configure,
        "can_activate": can_configure and system.status == "draft" and not errors,
        "grading_types": GradingSystem.GRADING_TYPES,
        "preview": preview,
        "preview_mark": preview_mark or "",
        "usage_count": Result.objects.filter(grading_system=system).count(),
        "used_by_results": Result.objects.filter(grading_system=system).exists(),
    }
    return render(request, "results/grading/detail.html", context)


@login_required
def grading_edit(request, pk):
    """Edit system metadata (drafts only; active systems need a new version)."""
    system = _get_school_system_or_404(request.user, pk)
    if not _can_configure(request.user, system.school):
        messages.error(request, "You do not have permission to edit grading systems.")
        return redirect("grading_home")

    if system.status == "active":
        messages.error(
            request,
            "This grading system is active and used by results. Create a new "
            "version to make changes.",
        )
        return redirect("grading_detail", pk=system.pk)

    if request.method == "POST":
        system.name = (request.POST.get("name") or system.name).strip()
        system.description = (request.POST.get("description") or "").strip()
        system.grading_type = request.POST.get("grading_type") or system.grading_type
        try:
            system.max_mark = int(request.POST.get("max_mark") or system.max_mark)
            system.passing_mark = int(request.POST.get("passing_mark") or system.passing_mark)
        except (TypeError, ValueError):
            messages.error(request, "Maximum/passing marks must be whole numbers.")
            return redirect("grading_edit", pk=system.pk)
        system.save()
        messages.success(request, "Grading system updated.")
        return redirect("grading_detail", pk=system.pk)

    return render(request, "results/grading/edit.html", {
        "system": system,
        "grading_types": GradingSystem.GRADING_TYPES,
    })


@login_required
@require_POST
def grading_activate(request, pk):
    """Activate after server-side validation (rejects invalid configs)."""
    system = _get_school_system_or_404(request.user, pk)
    if not _can_configure(request.user, system.school):
        messages.error(request, "You do not have permission to activate grading systems.")
        return redirect("grading_home")
    if system.status != "draft":
        messages.error(request, "Only draft grading systems can be activated.")
        return redirect("grading_detail", pk=system.pk)

    try:
        activate_system(system, request.user)
    except ValueError as exc:
        for err in str(exc).split("; "):
            messages.error(request, err)
        return redirect("grading_detail", pk=system.pk)

    messages.success(
        request,
        f"\"{system.name}\" is now the active grading system for "
        f"{system.school.name}.",
    )
    return redirect("grading_detail", pk=system.pk)


@login_required
@require_POST
def grading_archive(request, pk):
    """Archive (never delete) a system. Historical references stay intact."""
    system = _get_school_system_or_404(request.user, pk)
    if not _can_configure(request.user, system.school):
        messages.error(request, "You do not have permission to archive grading systems.")
        return redirect("grading_home")
    if system.status == "active" and system.school:
        messages.error(
            request,
            "The active system cannot be archived. Activate another system first "
            "or archive it via its replacement.",
        )
        return redirect("grading_detail", pk=system.pk)
    system.status = "archived"
    system.save(update_fields=["status"])
    messages.success(request, f"\"{system.name}\" archived. It stays available for history.")
    return redirect("grading_home")


@login_required
@require_POST
def grading_new_version(request, pk):
    """Branch an active system into a new draft version (historical safety)."""
    system = _get_school_system_or_404(request.user, pk)
    if not _can_configure(request.user, system.school):
        messages.error(request, "You do not have permission to edit grading systems.")
        return redirect("grading_home")
    if system.status != "active":
        messages.error(request, "Only active systems need versioning — drafts edit directly.")
        return redirect("grading_detail", pk=system.pk)

    new_system = create_new_version(system, request.user)
    messages.success(
        request,
        f"Created version {new_system.version} draft. The active system is "
        "untouched until you activate the new version.",
    )
    return redirect("grading_detail", pk=new_system.pk)


# ---------------------------------------------------------------------------
# Rule CRUD (drafts only)
# ---------------------------------------------------------------------------
def _editable_draft_or_redirect(request, system_pk):
    system = _get_school_system_or_404(request.user, system_pk)
    if not _can_configure(request.user, system.school):
        messages.error(request, "You do not have permission to edit grading rules.")
        return None, True
    if system.status != "draft":
        messages.error(
            request,
            "Rules on a non-draft system cannot change. Create a new version first.",
        )
        return None, True
    return system, False


def _parse_rule_form(request):
    """Parse + lightly validate rule POST data. Returns (fields, error)."""
    try:
        fields = {
            "min_mark": float(request.POST.get("min_mark")),
            "max_mark": float(request.POST.get("max_mark")),
            "grade_code": (request.POST.get("grade_code") or "").strip(),
            "grade_name": (request.POST.get("grade_name") or "").strip(),
            "points": float(request.POST.get("points") or 0),
            "remark": (request.POST.get("remark") or "").strip(),
            "is_pass": request.POST.get("is_pass") == "on",
            "display_order": int(request.POST.get("display_order") or 0),
            "color": (request.POST.get("color") or "").strip(),
        }
    except (TypeError, ValueError):
        return None, "Marks, points and order must be valid numbers."
    if not fields["grade_code"]:
        return None, "Grade code is required."
    return fields, None


def _rule_code_conflict(system, fields, exclude_pk=None):
    """True if another rule in the system already uses this grade code."""
    qs = system.rules.filter(
        grade_code__iexact=(fields["grade_code"] or "").strip()
    )
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    return qs.exists()


@login_required
@require_POST
def grading_rule_add(request, system_pk):
    system, blocked = _editable_draft_or_redirect(request, system_pk)
    if blocked:
        return redirect("grading_detail", pk=system_pk)
    fields, error = _parse_rule_form(request)
    if error:
        messages.error(request, error)
        return redirect("grading_detail", pk=system_pk)
    if _rule_code_conflict(system, fields):
        messages.error(
            request,
            f"Grade code \"{fields['grade_code']}\" already exists in this system.",
        )
        return redirect("grading_detail", pk=system_pk)
    GradingRule.objects.create(grading_system=system, **fields)
    messages.success(request, f"Grade {fields['grade_code']} added.")
    return redirect("grading_detail", pk=system_pk)


@login_required
@require_POST
def grading_rule_edit(request, system_pk, rule_pk):
    system, blocked = _editable_draft_or_redirect(request, system_pk)
    if blocked:
        return redirect("grading_detail", pk=system_pk)
    rule = get_object_or_404(GradingRule, grading_system=system, pk=rule_pk)
    fields, error = _parse_rule_form(request)
    if error:
        messages.error(request, error)
        return redirect("grading_detail", pk=system_pk)
    # Swapping two rules' codes (rename A→A+ then fix the old A) is allowed:
    # duplicates only block activation, never draft editing.
    for key, value in fields.items():
        setattr(rule, key, value)
    rule.save()
    messages.success(request, f"Grade {rule.grade_code} updated.")
    return redirect("grading_detail", pk=system_pk)


@login_required
@require_POST
def grading_rule_delete(request, system_pk, rule_pk):
    system, blocked = _editable_draft_or_redirect(request, system_pk)
    if blocked:
        return redirect("grading_detail", pk=system_pk)
    rule = get_object_or_404(GradingRule, grading_system=system, pk=rule_pk)
    code = rule.grade_code
    rule.delete()
    messages.success(request, f"Grade {code} deleted.")
    return redirect("grading_detail", pk=system_pk)


# ---------------------------------------------------------------------------
# CEO / Super Admin: global template management
# ---------------------------------------------------------------------------
@login_required
def grading_template_edit(request, pk):
    """Edit a global template. Superusers only."""
    if not request.user.is_superuser:
        raise Http404()
    template = _template_or_404(pk)
    rules = template.rules.order_by("-min_mark")
    errors = validate_grading_system(template)

    preview = None
    preview_mark = request.POST.get("preview_mark") if request.method == "POST" else request.GET.get("preview_mark")
    if preview_mark not in (None, ""):
        preview = calculate_grade(preview_mark, grading_system=template)

    return render(request, "results/grading/template_edit.html", {
        "system": template,
        "rules": rules,
        "legend": grading_legend(grading_system=template),
        "errors": errors,
        "grading_types": GradingSystem.GRADING_TYPES,
        "preview": preview,
        "preview_mark": preview_mark or "",
    })


@login_required
@require_POST
def grading_template_rule_add(request, system_pk):
    if not request.user.is_superuser:
        raise Http404()
    template = _template_or_404(system_pk)
    fields, error = _parse_rule_form(request)
    if error:
        messages.error(request, error)
        return redirect("grading_template_edit", pk=system_pk)
    try:
        GradingRule.objects.create(grading_system=template, **fields)
    except Exception:
        messages.error(
            request,
            f"Grade code \"{fields['grade_code']}\" already exists in this template.",
        )
    return redirect("grading_template_edit", pk=system_pk)


@login_required
@require_POST
def grading_template_rule_edit(request, system_pk, rule_pk):
    if not request.user.is_superuser:
        raise Http404()
    template = _template_or_404(system_pk)
    rule = get_object_or_404(GradingRule, grading_system=template, pk=rule_pk)
    fields, error = _parse_rule_form(request)
    if error:
        messages.error(request, error)
        return redirect("grading_template_edit", pk=system_pk)
    for key, value in fields.items():
        setattr(rule, key, value)
    try:
        rule.save()
    except Exception:
        messages.error(
            request,
            f"Grade code \"{fields['grade_code']}\" already exists in this template.",
        )
    return redirect("grading_template_edit", pk=system_pk)


@login_required
@require_POST
def grading_template_rule_delete(request, system_pk, rule_pk):
    if not request.user.is_superuser:
        raise Http404()
    template = _template_or_404(system_pk)
    rule = get_object_or_404(GradingRule, grading_system=template, pk=rule_pk)
    rule.delete()
    return redirect("grading_template_edit", pk=system_pk)


@login_required
@require_POST
def grading_template_meta(request, system_pk):
    """Update template metadata + max/pass marks (superusers only)."""
    if not request.user.is_superuser:
        raise Http404()
    template = _template_or_404(system_pk)
    template.name = (request.POST.get("name") or template.name).strip()
    template.description = (request.POST.get("description") or "").strip()
    template.grading_type = request.POST.get("grading_type") or template.grading_type
    try:
        template.max_mark = int(request.POST.get("max_mark") or template.max_mark)
        template.passing_mark = int(request.POST.get("passing_mark") or template.passing_mark)
    except (TypeError, ValueError):
        messages.error(request, "Maximum/passing marks must be whole numbers.")
        return redirect("grading_template_edit", pk=system_pk)
    template.save()
    messages.success(request, "Template updated.")
    return redirect("grading_template_edit", pk=system_pk)


# ---------------------------------------------------------------------------
# Read-only rule reference (teachers etc.)
# ---------------------------------------------------------------------------
@login_required
def grading_rules_view(request):
    """The school's active grading rules — usable by any staff of the school."""
    school = _viewer_school(request.user)
    system = get_active_system(school)
    return render(request, "results/grading/rules_view.html", {
        "system": system,
        "legend": grading_legend(grading_system=system) if system else grading_legend(None),
    })
