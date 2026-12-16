"""Academic Hub — one dashboard with tabs for the existing academic features.

Pure UI reorganization: every tab reuses the existing views' data-gathering
and their extracted partial templates. No models, URLs, permissions, or
business logic change. The original pages keep working untouched (they now
include the same partials), and all existing POST targets are unchanged.
"""
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render

from . import grading
from .grading import get_active_system, grading_legend
from .models import Exam, Result, SchoolClass, Stream, Student, Subject, Teacher, Term
from .views import get_school, school_terms


@login_required
def academic_hub(request):
    """The 8-tab academic dashboard. `?tab=` selects the active tab
    (server-side, so each tab loads only its own queries/CSS)."""
    user = request.user

    # ---- School resolution (mirrors the existing views' conventions) ----
    school = get_school(user)
    if school is None and user.is_superuser:
        school = getattr(user, "school", None)

    tab = request.GET.get("tab", "classes")
    valid_tabs = {
        "classes", "streams", "subjects", "exams",
        "results", "upload", "export", "grading", "reportcards",
    }
    if tab not in valid_tabs:
        tab = "classes"

    from .views import _sidebar_perms
    sp = _sidebar_perms(user)

    # School-wide counts for the header metric cards (five cheap COUNTs, no
    # row loading). Empty for accounts with no school.
    metrics = {"classes": 0, "streams": 0, "subjects": 0,
               "exams": 0, "students": 0}
    if school is not None:
        metrics = {
            "classes": SchoolClass.objects.filter(school=school).count(),
            "streams": Stream.objects.filter(school=school).count(),
            "subjects": Subject.objects.filter(school=school).count(),
            "exams": Exam.objects.filter(school=school).count(),
            "students": Student.objects.filter(school=school).count(),
        }

    context = {
        "active_tab": tab,
        "school": school,
        "sidebar_perms": sp,
        "metrics": metrics,
    }

    # ------------------------------------------------------------------
    # Per-tab data — copied 1:1 from the existing views so behaviour is
    # identical. POSTs go to the original URLs (add/exam/edit/delete are
    # untouched); each tab links to its standalone page too.
    # ------------------------------------------------------------------
    if tab == "classes":
        classes = SchoolClass.objects.filter(school=school) if school else SchoolClass.objects.none()
        teachers = Teacher.objects.filter(school=school) if school else Teacher.objects.none()
        context.update({
            "classes": classes,
            "teachers": teachers,
            "hub_streams": Stream.objects.filter(school=school) if school else Stream.objects.none(),
        })

    elif tab == "streams":
        context["hub_streams"] = (
            Stream.objects.filter(school=school) if school else Stream.objects.none()
        )
        # The partial's loop uses `streams`; keep the standalone name.
        context["streams"] = context["hub_streams"]

    elif tab == "subjects":
        context["subjects"] = (
            Subject.objects.filter(school=school) if school else Subject.objects.none()
        )

    elif tab == "exams":
        exams = Exam.objects.select_related("school", "term")
        if user.is_superuser:
            exams = exams.all().order_by("school__name", "-year", "name")
        elif school:
            exams = exams.filter(school=school).order_by("-year", "name")
        else:
            exams = Exam.objects.none()
        context.update({
            "exams": exams,
            "active_count": exams.filter(is_active=True).count(),
        })

    elif tab == "results":
        if not school:
            context.update({
                "rows": [], "hub_subjects": [], "terms": [],
                "hub_students": [], "error": "No school assigned to this user",
            })
        else:
            selected_term = request.GET.get("term")
            selected_student = request.GET.get("student")

            students = (
                Student.objects.filter(school=school)
                .select_related("student_class")
                .order_by("name")
            )
            if selected_student:
                students = students.filter(id=selected_student)

            subjects = Subject.objects.filter(school=school).order_by("name")

            term_qs = Term.objects.filter(school=school)
            if not term_qs.exists():
                term_qs = Term.objects.all()
            terms, seen = [], {}
            for t in term_qs.order_by("name"):
                if t.name not in seen:
                    seen[t.name] = t
                    terms.append(t)

            gsys = get_active_system(school)
            rule_colors = {
                r.grade_code: r.color for r in gsys.rules.all()
            } if gsys else {}

            rows = []
            for student in students:
                row = {"student": student, "subjects": [], "result_id": None, "term": "-"}
                for subject in subjects:
                    rq = Result.objects.filter(
                        school=school, student=student, subject=subject
                    ).select_related("exam", "exam__term")
                    if selected_term:
                        rq = rq.filter(exam__term_id=selected_term)
                    result = rq.order_by("-id").first()
                    if result:
                        if row["term"] == "-" and result.exam and result.exam.term:
                            row["term"] = result.exam.term.name
                        g = grading.calculate_grade(result.marks, grading_system=gsys)
                        row["subjects"].append({
                            "mark": result.marks,
                            "grade": g["grade_code"],
                            "color": rule_colors.get(g["grade_code"], ""),
                            "status": "S" if result.is_submitted else "D",
                            "result_id": result.id,
                        })
                        if row["result_id"] is None:
                            row["result_id"] = result.id
                    else:
                        row["subjects"].append({
                            "mark": "-", "grade": "-", "status": "-", "result_id": None,
                        })
                rows.append(row)

            context.update({
                "rows": rows,
                "hub_subjects": subjects,
                "terms": terms,
                "hub_students": Student.objects.filter(school=school).order_by("name"),
                "selected_term": selected_term,
                "selected_student": selected_student,
            })

    elif tab == "upload":
        context["active_exams"] = (
            Exam.objects.filter(is_active=True, school=school)
            .select_related("term").order_by("-year", "name")
            if school else Exam.objects.none()
        )
        context["classes"] = (
            SchoolClass.objects.filter(school=school)
            .select_related("stream").order_by("name")
            if school else SchoolClass.objects.none()
        )
        context["streams"] = (
            Stream.objects.filter(school=school).order_by("name")
            if school else Stream.objects.none()
        )

    elif tab == "export":
        context["exams"] = (
            Exam.objects.filter(school=school).order_by("-year", "name")
            if school and not user.is_superuser else Exam.objects.all().order_by("-year", "name")
        )
        # Class (and optional stream) filters narrow the exported roster.
        context["export_classes"] = (
            SchoolClass.objects.filter(school=school)
            .select_related("stream").order_by("name")
            if school else SchoolClass.objects.none()
        )
        context["export_streams"] = (
            Stream.objects.filter(school=school).order_by("name")
            if school else Stream.objects.none()
        )

    elif tab == "grading":
        gsys = get_active_system(school)
        context.update({
            "grading_system": gsys,
            "grading_legend": grading_legend(grading_system=gsys) if gsys else grading_legend(None),
            "can_configure": user.is_superuser or getattr(user, "role", "") == "admin"
            or hasattr(user, "schooladmin"),
        })

    elif tab == "reportcards":
        # Relocated from the main dashboard: same pickers feeding the same
        # `student_report` endpoint, same permission gate.
        classes = (
            SchoolClass.objects.filter(school=school).select_related("stream").order_by("name")
            if school else SchoolClass.objects.none()
        )
        all_exams = list(
            Exam.objects.filter(school=school).select_related("term").order_by("-year", "name")
            if school else Exam.objects.none()
        )
        term_options = school_terms(school).order_by("name") if school else Term.objects.none()
        year_options = sorted({e.year for e in all_exams if e.year}, reverse=True)
        sel_class_id = (request.GET.get("class_id") or "").strip()
        sel_student_id = (request.GET.get("student_id") or "").strip()
        sel_top_term = (request.GET.get("term_id") or "").strip()
        sel_top_year = (request.GET.get("year") or "").strip()
        sel_exam_id = (request.GET.get("exam_id") or "").strip()

        students = (
            Student.objects.filter(school=school).order_by("name")
            if school else Student.objects.none()
        )
        if sel_class_id.isdigit():
            students = students.filter(student_class_id=int(sel_class_id))
        students = list(students)
        if sel_student_id and not any(str(s.id) == sel_student_id for s in students):
            sel_student_id = ""

        picker_exams = all_exams
        if sel_top_term.isdigit():
            picker_exams = [e for e in picker_exams if e.term_id == int(sel_top_term)]
        if sel_top_year.isdigit():
            picker_exams = [e for e in picker_exams if str(e.year) == sel_top_year]
        if sel_exam_id and not any(str(e.id) == sel_exam_id for e in picker_exams):
            sel_exam_id = ""

        context.update({
            "classes": classes,
            "students": students,
            "exams": picker_exams,
            "term_options": term_options,
            "year_options": year_options,
            "selected_class_id": sel_class_id,
            "selected_student_id": sel_student_id,
            "selected_term_id": sel_top_term,
            "selected_year": sel_top_year,
            "selected_exam_id": sel_exam_id,
        })

        # ---- bulk print filter options (school-scoped, never hardcoded) ----
        if school:
            stream_classes = {}
            for c in classes:
                if c.stream_id:
                    stream_classes.setdefault(c.stream_id, set()).add(c.name)
            bulk_options = {
                "classes": list(classes.values_list("name", flat=True).distinct().order_by("name")),
                "streams": [
                    {"id": s.id, "name": s.name,
                     "classes": sorted(stream_classes.get(s.id, set()))}
                    for s in Stream.objects.filter(school=school).order_by("name")
                ],
                "years": year_options,
                "terms": [
                    {"id": t.id, "name": t.name}
                    for t in Term.objects.filter(school=school).order_by("name")
                ],
                "exams": [
                    {"id": e.id, "name": e.name, "year": e.year,
                     "term_id": e.term_id,
                     "term_name": e.term.name if e.term else ""}
                    for e in all_exams
                ],
            }
        else:
            bulk_options = {"classes": [], "streams": [], "years": [], "terms": [], "exams": []}
        context["bulk_options"] = bulk_options

    # Template vars used by the shared partials under their original names.
    if tab in ("classes",):
        context.setdefault("streams", context.get("hub_streams"))
    if tab == "results":
        context.setdefault("subjects", context.get("hub_subjects"))
        context.setdefault("students", context.get("hub_students"))

    return render(request, "results/academic_hub.html", context)
