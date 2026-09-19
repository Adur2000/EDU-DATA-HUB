"""Configurable multi-school grading engine.

Single source of truth for turning a mark into {grade_code, grade_name,
points, remark, status}. Every surface (report cards, PDF/Excel exports,
analytics, dashboards) must grade through this module — no hardcoded
boundaries anywhere else.

Systems with school=NULL are the platform's built-in templates (managed by
the CEO only); schools receive editable copies. The legacy hardcoded CBC
behaviour is preserved exactly by LEGACY_CBC_RULES: results with no grading
system (or schools without an active system) keep grading identically to
the pre-engine behaviour.
"""
import logging

from django.db import transaction
from django.utils import timezone

from .models import GradingRule, GradingSystem

logger = logging.getLogger(__name__)


# ============================================================================
# Legacy hardcoded rules (the pre-engine behaviour, verbatim).
# Used as a safe fallback when a school has no active grading system so old
# results and previews keep producing identical output.
# ============================================================================
LEGACY_CBC_RULES = [
    # (min, max, code, name, points, remark, is_pass, color)
    (90, 100, "EE1", "Exceeding Expectations", 8, "Excellent", True, "#1d7a3e"),
    (75, 89, "EE2", "Exceeding Expectations", 7, "Very Good", True, "#2f9e44"),
    (58, 74, "ME1", "Meeting Expectations", 6, "Good", True, "#1971c2"),
    (41, 57, "ME2", "Meeting Expectations", 5, "Satisfactory", True, "#339af0"),
    (31, 40, "AE1", "Approaching Expectations", 4, "Average", False, "#f08c00"),
    (21, 30, "AE2", "Approaching Expectations", 3, "Below Average", False, "#f59f00"),
    (11, 20, "BE1", "Below Expectations", 2, "Weak", False, "#e03131"),
    (0, 10, "BE2", "Below Expectations", 1, "Very Weak", False, "#c92a2a"),
]


# ============================================================================
# Built-in templates (created from these dicts by ensure_builtin_templates)
# ============================================================================
BUILTIN_TEMPLATES = {
    "cbc": {
        "name": "Kenyan CBC (Competency-Based)",
        "grading_type": "competency",
        "description": "The original EduData Hub CBC scale: EE/ME/AE/BE levels "
                       "with 1–8 points. Default for existing schools.",
        "max_mark": 100,
        "passing_mark": 41,
        "rules": LEGACY_CBC_RULES,
    },
    "percentage": {
        "name": "Percentage / Letter Grades",
        "grading_type": "percentage",
        "description": "Classic letter grading: A through E with pass/fail "
                       "split at 50%.",
        "max_mark": 100,
        "passing_mark": 50,
        "rules": [
            (90, 100, "A", "Excellent", 12, "Excellent", True, "#15803d"),
            (80, 89, "B+", "Very Good", 10, "Very Good", True, "#22c55e"),
            (70, 79, "B", "Good", 8, "Good", True, "#65a30d"),
            (60, 69, "C", "Average", 6, "Average", True, "#ca8a04"),
            (50, 59, "D", "Below Average", 4, "Below Average", True, "#f59e0b"),
            (0, 49, "E", "Needs Improvement", 2, "Needs Improvement", False, "#dc2626"),
        ],
    },
    "descriptor": {
        "name": "Descriptor-Based (Performance Levels)",
        "grading_type": "descriptor",
        "description": "Four plain-language performance descriptors instead "
                       "of letter codes.",
        "max_mark": 100,
        "passing_mark": 50,
        "rules": [
            (75, 100, "EXC", "Exceeds Expectations", 4, "Outstanding performance", True, "#15803d"),
            (50, 74, "MET", "Meets Expectations", 3, "Solid, reliable work", True, "#2563eb"),
            (25, 49, "APP", "Approaching Expectations", 2, "Developing; needs support", False, "#f59e0b"),
            (0, 24, "BLW", "Below Expectations", 1, "Requires intervention", False, "#dc2626"),
        ],
    },
}


def ensure_builtin_templates():
    """Idempotently create the platform's built-in grading templates.

    Templates live as GradingSystem rows with school=NULL. Existing templates
    are never modified — safe to call at startup or from a migration.
    """
    created = []
    for key, spec in BUILTIN_TEMPLATES.items():
        system, was_created = GradingSystem.objects.get_or_create(
            school=None,
            name=spec["name"],
            defaults={
                "description": spec["description"],
                "grading_type": spec["grading_type"],
                "max_mark": spec["max_mark"],
                "passing_mark": spec["passing_mark"],
                "status": "active",
            },
        )
        if was_created:
            for order, (mn, mx, code, name, pts, remark, is_pass, color) in enumerate(
                spec["rules"]
            ):
                GradingRule.objects.create(
                    grading_system=system,
                    min_mark=mn, max_mark=mx,
                    grade_code=code, grade_name=name,
                    points=pts, remark=remark,
                    is_pass=is_pass,
                    display_order=order,
                    color=color,
                )
            created.append(system)
    return created


# ============================================================================
# Resolution
# ============================================================================
def get_active_system(school):
    """The school's active grading system, or None (legacy behaviour).

    Falls back to None when school is None so unscoped contexts (e.g. a
    superuser previewing) never crash.
    """
    if school is None:
        return None
    return (
        GradingSystem.objects.filter(school=school, status="active")
        .select_related("school")
        .first()
    )


def system_for_result(result):
    """The grading system a stored result was graded with (may be None)."""
    return result.grading_system


# ============================================================================
# Calculation
# ============================================================================
EMPTY_GRADE = {
    "grade_code": "",
    "grade_name": "",
    "points": 0,
    "remark": "",
    "status": "",
    "rule": None,
    "is_legacy": False,
}


def _match_rule(rules, mark):
    for rule in rules:
        if rule.min_mark <= mark <= rule.max_mark:
            return rule
    # Gap fallback: a decimal mark landing between two bands (e.g. 79.9 with
    # bands ending at 79 / starting at 80) grades into the band below it.
    # Marks beyond the overall span (above the top band or below the bottom
    # band) still return None → empty grade.
    if not rules:
        return None
    span_min = min(r.min_mark for r in rules)
    span_max = max(r.max_mark for r in rules)
    if span_min <= mark <= span_max:
        below = [r for r in rules if r.max_mark <= mark]
        if below:
            return max(below, key=lambda r: r.max_mark)
    return None


def _grade_from_rule(rule, is_legacy=False):
    return {
        "grade_code": rule.grade_code,
        "grade_name": rule.grade_name or rule.grade_code,
        "points": int(rule.points) if rule.points == int(rule.points) else float(rule.points),
        "remark": rule.remark,
        "status": "Pass" if rule.is_pass else "Fail",
        "rule": rule,
        "is_legacy": is_legacy,
    }


def calculate_grade(mark, grading_system=None, school=None):
    """Grade a mark via a grading system (or the school's active one).

    Accepts either an explicit `grading_system` (for historical results —
    the exact version recorded on the result) or a `school` (uses the
    school's current active system). Falls back to the legacy CBC scale so
    schools without a configured system keep their existing behaviour.

    Returns a dict: grade_code, grade_name, points, remark, status, rule.
    Blank/invalid/out-of-range marks return a safe empty grade dict.
    """
    if mark is None or mark == "":
        return dict(EMPTY_GRADE)
    try:
        mark = float(mark)
    except (TypeError, ValueError):
        return dict(EMPTY_GRADE)

    system = grading_system
    if system is None and school is not None:
        system = get_active_system(school)

    if system is None:
        # Legacy fallback — identical boundaries/points to the old code for
        # integer marks. Decimal marks between bands resolve to the band
        # below, matching the configured-system behaviour.
        class _LegacyRule:  # lightweight shim matching _match_rule's interface
            __slots__ = ("min_mark", "max_mark", "grade_code", "grade_name",
                         "points", "remark", "is_pass")

            def __init__(self, row):
                (self.min_mark, self.max_mark, self.grade_code,
                 self.grade_name, self.points, self.remark,
                 self.is_pass) = row[:7]

        rule = _match_rule([_LegacyRule(r) for r in LEGACY_CBC_RULES], mark)
        if rule is None:
            return dict(EMPTY_GRADE)
        return {
            "grade_code": rule.grade_code, "grade_name": rule.grade_name,
            "points": rule.points, "remark": rule.remark,
            "status": "Pass" if rule.is_pass else "Fail",
            "rule": None, "is_legacy": True,
        }

    rules = list(system.rules.all())
    rule = _match_rule(rules, mark)
    if rule is None:
        logger.info(
            "Mark %s outside grading system %s ranges", mark, system.pk
        )
        return dict(EMPTY_GRADE)
    return _grade_from_rule(rule)


def grade_for_result(result):
    """Grade using the exact system recorded on the result (historical safety)."""
    return calculate_grade(result.marks, grading_system=result.grading_system)


def grade_distribution(results, grading_system=None, school=None):
    """Count results per grade band for charts/summaries.

    Returns a list of dicts ordered as the system displays its rules:
    {code, name, color, count, pct}. Bands with zero results are omitted.
    Legacy fallback uses the CBC colours.
    """
    system = grading_system
    if system is None and school is not None:
        system = get_active_system(school)

    counts = {}
    for r in results:
        g = calculate_grade(
            getattr(r, "marks", None),
            grading_system=system if system is not None else getattr(r, "grading_system", None),
            school=None,
        )
        code = g["grade_code"]
        if not code:
            continue
        entry = counts.setdefault(code, {"count": 0, "meta": g})
        entry["count"] += 1

    total = sum(e["count"] for e in counts.values()) or 1
    out = []
    if system is not None:
        ordered_rules = [
            (r.grade_code, r.grade_name or r.grade_code, r.color or "#6b7280")
            for r in system.rules.order_by("-min_mark")
        ]
    else:
        ordered_rules = [
            (code, name, color)
            for _, _, code, name, _, _, _, color in LEGACY_CBC_RULES
        ]

    for code, name, color in ordered_rules:
        if code not in counts:
            continue
        entry = counts[code]
        out.append({
            "code": code,
            "name": name,
            "color": color,
            "count": entry["count"],
            "pct": round(entry["count"] / total * 100, 1),
        })
    return out


def grading_legend(grading_system=None, school=None):
    """Rules for display as a report-card legend (grade, range, points, remark)."""
    system = grading_system
    if system is None and school is not None:
        system = get_active_system(school)

    if system is None:
        return [
            {
                "grade_code": code, "grade_name": name,
                "range": f"{mn}\u2013{mx}", "points": pts, "remark": remark,
                "color": color, "is_pass": is_pass,
            }
            for mn, mx, code, name, pts, remark, is_pass, color in LEGACY_CBC_RULES
        ]
    return [
        {
            "grade_code": r.grade_code,
            "grade_name": r.grade_name or r.grade_code,
            "range": f"{int(r.min_mark):g}\u2013{int(r.max_mark):g}"
            if r.min_mark == int(r.min_mark) and r.max_mark == int(r.max_mark)
            else f"{r.min_mark:g}\u2013{r.max_mark:g}",
            "points": int(r.points) if r.points == int(r.points) else float(r.points),
            "remark": r.remark,
            "color": r.color,
            "is_pass": r.is_pass,
        }
        for r in system.rules.order_by("-min_mark")
    ]


# ============================================================================
# Validation
# ============================================================================
def validate_grading_system(system):
    """Server-side validation of a grading system's rules.

    Returns a list of human-readable error strings (empty = valid).
    Enforced again on activation — invalid systems can never go live.
    """
    errors = []
    rules = list(system.rules.all())

    if system.max_mark <= 0:
        errors.append("Maximum mark must be greater than zero.")
    if system.passing_mark > system.max_mark:
        errors.append(
            f"Passing mark ({system.passing_mark:g}) cannot exceed the "
            f"maximum mark ({system.max_mark:g})."
        )

    if not rules:
        errors.append("Add at least one grade rule before activating.")
        return errors

    # Per-rule checks
    seen_codes = {}
    for rule in rules:
        label = f"Grade {rule.grade_code} ({rule.min_mark:g}\u2013{rule.max_mark:g})"
        if rule.min_mark > rule.max_mark:
            errors.append(f"{label}: minimum mark is greater than the maximum mark.")
        if rule.min_mark < 0:
            errors.append(f"{label}: minimum mark cannot be negative.")
        if rule.max_mark > system.max_mark:
            errors.append(
                f"{label}: maximum mark exceeds the system maximum "
                f"({system.max_mark:g})."
            )
        if rule.points < 0:
            errors.append(f"{label}: points cannot be negative.")
        if not rule.grade_code.strip():
            errors.append(f"{label}: grade code is required.")
        code_key = rule.grade_code.strip().lower()
        if code_key in seen_codes:
            errors.append(
                f"Duplicate grade code \"{rule.grade_code}\" "
                f"({seen_codes[code_key]} and {rule.min_mark:g}\u2013{rule.max_mark:g})."
            )
        else:
            seen_codes[code_key] = f"{rule.min_mark:g}\u2013{rule.max_mark:g}"

    # Overlap + coverage checks
    ordered = sorted(rules, key=lambda r: r.min_mark)
    for i in range(len(ordered) - 1):
        cur, nxt = ordered[i], ordered[i + 1]
        cur_label = f"Grade {cur.grade_code} ({cur.min_mark:g}\u2013{cur.max_mark:g})"
        nxt_label = f"Grade {nxt.grade_code} ({nxt.min_mark:g}\u2013{nxt.max_mark:g})"
        if cur.max_mark >= nxt.min_mark and cur.min_mark <= nxt.max_mark:
            errors.append(
                f"{cur_label} overlaps with {nxt_label}. "
                "Please correct the ranges before activation."
            )

    if system.max_mark not in {int(r.max_mark) for r in rules}:
        errors.append(
            f"No grade rule covers the maximum mark ({system.max_mark:g}); "
            "top marks would be ungradeable."
        )
    if min(r.min_mark for r in rules) > 0:
        errors.append(
            f"No grade rule starts at 0; marks below "
            f"{min(r.min_mark for r in rules):g} would be ungradeable."
        )

    return errors


def duplicate_for_school(template, school, user, name=None):
    """Copy a template into an editable school-owned system.

    The global template is never modified. Returns the new school system
    in draft status with all rules copied. If the school already uses that
    name, a numeric suffix keeps the name unique.
    """
    name = name or template.name
    if GradingSystem.objects.filter(school=school, name=name).exists():
        base, n = name, 2
        while GradingSystem.objects.filter(school=school, name=name).exists():
            name = f"{base} ({n})"
            n += 1
    system = GradingSystem.objects.create(
        school=school,
        name=name,
        description=template.description,
        grading_type=template.grading_type,
        max_mark=template.max_mark,
        passing_mark=template.passing_mark,
        status="draft",
        based_on=template,
        created_by=user,
    )
    rules = []
    for rule in template.rules.all():
        rules.append(GradingRule(
            grading_system=system,
            min_mark=rule.min_mark, max_mark=rule.max_mark,
            grade_code=rule.grade_code, grade_name=rule.grade_name,
            points=rule.points, remark=rule.remark,
            is_pass=rule.is_pass, display_order=rule.display_order,
            color=rule.color,
        ))
    GradingRule.objects.bulk_create(rules)
    return system


def create_new_version(system, user):
    """Create a new draft version of a system (rules copied, version+1).

    Used when an ACTIVE system needs changes: the active row is preserved
    (historical results keep pointing at it) and edits continue on the new
    version until it is activated.
    """
    with transaction.atomic():
        new_system = GradingSystem.objects.create(
            school=system.school,
            name=system.name,
            description=system.description,
            grading_type=system.grading_type,
            max_mark=system.max_mark,
            passing_mark=system.passing_mark,
            status="draft",
            version=system.version + 1,
            based_on=system.based_on,
            created_by=user,
        )
        rules = [
            GradingRule(
                grading_system=new_system,
                min_mark=r.min_mark, max_mark=r.max_mark,
                grade_code=r.grade_code, grade_name=r.grade_name,
                points=r.points, remark=r.remark,
                is_pass=r.is_pass, display_order=r.display_order,
                color=r.color,
            )
            for r in system.rules.all()
        ]
        GradingRule.objects.bulk_create(rules)
    return new_system


@transaction.atomic
def activate_system(system, user):
    """Activate a draft system after full validation.

    The previous active system (if any) is archived, never deleted, so
    historical references remain resolvable. Raises ValueError with the
    validation errors if the system is invalid.
    """
    errors = validate_grading_system(system)
    if errors:
        raise ValueError("; ".join(errors))
    if system.is_template:
        raise ValueError("Global templates cannot be activated for a school.")

    GradingSystem.objects.filter(
        school=system.school, status="active"
    ).exclude(pk=system.pk).update(status="archived")

    system.status = "active"
    system.updated_at = timezone.now()
    system.save(update_fields=["status", "updated_at"])
    logger.info(
        "Grading system %s v%s activated for school %s by %s",
        system.name, system.version, system.school_id, user,
    )
    return system
