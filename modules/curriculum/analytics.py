from datetime import date

from django.db.models import Count, Q

from results.models import School, User

from .models import (
    AIUsageEvent, AcademicCalendar, CalendarAdoption, CurriculumAdoption,
    CurriculumDocument, CurriculumVersion, LessonDelivery, LessonPlan,
    SchemeEntry, SchemeOfWork, TeachingRecord,
)


def _percentage(part, whole):
    return round((part / whole) * 100, 1) if whole else 0


def _planning_completeness(queryset):
    total = SchemeEntry.objects.filter(scheme__in=queryset).count()
    covered = SchemeEntry.objects.filter(
        scheme__in=queryset
    ).exclude(learning_outcomes="").count()
    return _percentage(covered, total)


def teacher_dashboard_data(user):
    today = date.today()
    schemes = SchemeOfWork.objects.filter(
        Q(school=user.school) | Q(school__isnull=True), teacher=user
    )
    lessons = LessonPlan.objects.filter(school=user.school, teacher=user)
    records = TeachingRecord.objects.filter(teacher=user)
    current_week = (
        schemes.filter(
            calendar__weeks__start_date__lte=today,
            calendar__weeks__end_date__gte=today,
        )
        .values(
            "calendar__weeks__number", "calendar__weeks__label",
            "calendar__weeks__start_date", "calendar__weeks__end_date",
        )
        .first()
    )
    return {
        "dashboard_kind": "teacher",
        "title": "Teacher Curriculum Dashboard",
        "current_week": current_week,
        "lessons_pending": lessons.filter(status__in=["draft", "submitted"]).count(),
        "schemes_pending": schemes.filter(status__in=["draft", "submitted"]).count(),
        "planning_completeness": _planning_completeness(schemes),
        "lessons_taught": records.count(),
        "lessons_assessed": records.filter(assessment_conducted=True).count(),
        "recent_records": records.select_related("lesson")[:8],
        "recent_schemes": schemes.select_related("subject", "grade")[:8],
        "recent_lessons": lessons.select_related("subject", "school_class")[:8],
    }


def school_dashboard_data(school):
    today = date.today()
    schemes = SchemeOfWork.objects.filter(
        Q(school=school) | Q(school__isnull=True)
    )
    lessons = LessonPlan.objects.filter(school=school)
    teacher_total = User.objects.filter(school=school, role="teacher", is_active=True).count()
    participating_ids = set(
        schemes.exclude(teacher=None).values_list("teacher_id", flat=True)
    ) | set(lessons.exclude(teacher=None).values_list("teacher_id", flat=True))
    compliant_ids = set(
        schemes.filter(status__in=["submitted", "approved"])
        .exclude(teacher=None).values_list("teacher_id", flat=True)
    )
    # Two aggregate queries total (the previous version ran two queries per
    # teacher — O(2N) — which does not scale to a large school staff).
    planned_counts = dict(
        SchemeEntry.objects.filter(
            scheme__school=school,
            week__end_date__lt=today,
        )
        .exclude(scheme__teacher=None)
        .values_list("scheme__teacher_id")
        .annotate(total=Count("id"))
    )
    prepared_rows = (
        SchemeEntry.objects.filter(
            scheme__school=school,
            week__end_date__lt=today,
            lesson_plans__status__in=["submitted", "approved"],
            lesson_plans__school=school,
        )
        .exclude(scheme__teacher=None)
        .values_list("scheme__teacher_id", "lesson_plans__teacher_id")
        .annotate(total=Count("id", distinct=True))
    )
    prepared_counts = {
        scheme_teacher_id: total
        for scheme_teacher_id, lesson_teacher_id, total in prepared_rows
        # A teacher only "prepared" entries whose lessons they themselves
        # submitted/approved (matches the original per-teacher semantics).
        if scheme_teacher_id == lesson_teacher_id
    }
    teachers_behind = []
    for teacher in User.objects.filter(school=school, role="teacher", is_active=True):
        past_entries = planned_counts.get(teacher.pk, 0)
        prepared = prepared_counts.get(teacher.pk, 0)
        if past_entries > prepared:
            teachers_behind.append({
                "teacher": teacher,
                "planned": past_entries,
                "prepared": prepared,
                "gap": past_entries - prepared,
            })
    subject_rows = []
    for row in schemes.values("subject__name").annotate(
        schemes=Count("id", distinct=True),
        total_entries=Count("entries", distinct=True),
        covered=Count(
            "entries", filter=~Q(entries__learning_outcomes=""), distinct=True,
        ),
    ).order_by("subject__name"):
        row["coverage"] = _percentage(row["covered"], row["total_entries"])
        subject_rows.append(row)
    current_calendar = AcademicCalendar.objects.filter(
        school=school, status="published",
        start_date__lte=today, end_date__gte=today,
    ).first()
    decided = schemes.filter(status__in=["approved", "rejected"]).count()
    # Automatic curriculum coverage: what was planned vs actually taught.
    records = TeachingRecord.objects.filter(lesson__school=school)
    lessons_planned = lessons.count()
    lessons_taught = records.filter(
        completion_status__in=["taught", "partially_taught"]
    ).count()
    taught_coverage = _percentage(lessons_taught, lessons_planned)
    return {
        "lessons_planned": lessons_planned,
        "lessons_taught": lessons_taught,
        "taught_coverage": taught_coverage,
        "assessments_conducted": records.filter(assessment_conducted=True).count(),
        "follow_ups_required": records.filter(follow_up_required=True).count(),
        "dashboard_kind": "school",
        "title": "School Curriculum Dashboard",
        "planning_completeness": _planning_completeness(schemes),
        "teachers_behind": teachers_behind,
        "teachers_behind_count": len(teachers_behind),
        "approval_status": dict(
            schemes.values_list("status").annotate(total=Count("id"))
        ),
        "approval_rate": _percentage(schemes.filter(status="approved").count(), decided),
        "coverage_by_subject": subject_rows,
        "curriculum_usage": {
            "teachers": len(participating_ids),
            "teacher_total": teacher_total,
            "schemes": schemes.count(),
            "lessons": lessons.count(),
        },
        "calendar": current_calendar,
        "calendar_counts": dict(
            AcademicCalendar.objects.filter(school=school)
            .values_list("status").annotate(total=Count("id"))
        ),
        "teacher_compliance": _percentage(len(compliant_ids), teacher_total),
        "submitted_schemes": schemes.filter(status="submitted").select_related(
            "teacher", "subject", "grade"
        )[:10],
        "submitted_lessons": lessons.filter(status="submitted").select_related(
            "teacher", "subject", "school_class"
        )[:10],
    }


def control_tower_dashboard_data():
    from . import retrieval

    schools = School.objects.all()
    total_schools = schools.count()
    latest_curriculum = CurriculumVersion.objects.filter(
        status="published"
    ).select_related("curriculum").order_by("-year", "-published_at").first()
    latest_calendar = AcademicCalendar.objects.filter(
        status="published"
    ).order_by("-created_at").first()
    curriculum_adoption_count = (
        CurriculumAdoption.objects.filter(
            curriculum_version=latest_curriculum
        ).count() if latest_curriculum else 0
    )
    calendar_adoption_count = (
        CalendarAdoption.objects.filter(calendar=latest_calendar).count()
        if latest_calendar else 0
    )
    usage = AIUsageEvent.objects.aggregate(
        requests=Count("id"),
        successful=Count("id", filter=Q(success=True)),
    )
    usage["tokens"] = sum(
        event.request_tokens + event.response_tokens
        for event in AIUsageEvent.objects.only("request_tokens", "response_tokens")
    )
    usage["has_recorded_calls"] = AIUsageEvent.objects.exists()
    curriculum_versions = CurriculumVersion.objects.select_related(
        "curriculum"
    ).annotate(document_count=Count("documents"))
    calendar_versions = AcademicCalendar.objects.select_related(
        "school", "academic_year", "term"
    )
    return {
        "dashboard_kind": "control",
        "title": "Control Tower Curriculum Dashboard",
        "curriculum_versions": curriculum_versions[:12],
        "curriculum_version_total": curriculum_versions.count(),
        "calendar_versions": calendar_versions[:12],
        "calendar_version_total": calendar_versions.count(),
        "latest_curriculum": latest_curriculum,
        "latest_calendar": latest_calendar,
        "schools_latest_curriculum": curriculum_adoption_count,
        "schools_latest_curriculum_pct": _percentage(
            curriculum_adoption_count, total_schools
        ),
        "schools_latest_calendar": calendar_adoption_count,
        "schools_latest_calendar_pct": _percentage(
            calendar_adoption_count, total_schools
        ),
        "total_schools": total_schools,
        "ai_usage": usage,
        "retrieval": retrieval.index_status(),
        "ready_documents": CurriculumDocument.objects.filter(status="ready").count(),
        "failed_documents": CurriculumDocument.objects.filter(status="failed").count(),
    }


def lesson_delivery_status_counts(school=None, teacher=None):
    """LessonDelivery status breakdown for the school and Control Tower
    dashboards — the foundation of the Action Centre and delivery health."""
    queryset = LessonDelivery.objects.all()
    if school:
        queryset = queryset.filter(lesson__school=school)
    if teacher:
        queryset = queryset.filter(lesson__teacher=teacher)
    counts = (
        queryset.values("status").annotate(total=Count("id")).order_by("status")
    )
    result = {status: 0 for status, _ in LessonDelivery.COMPLETION_STATUSES}
    result.update({row["status"]: row["total"] for row in counts})
    return result
