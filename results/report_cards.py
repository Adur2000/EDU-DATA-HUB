"""Single source of truth for Report Card data and calculations.

Both the individual report card (``student_report``) and the bulk printing
workflow (``report_cards_bulk_print`` / ``report_cards_bulk_pdf``) build their
context through :func:`build_report_card_context`, so grading, positions,
attendance, analytics and comments are always computed exactly once and
exactly the same way. There is no separate "bulk" calculation path.

A single :class:`ReportCardCache` is shared across every student in a bulk run
so a class of 32 students does not re-query the same cohort 32 times.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from django.db.models import Avg, Count, Sum
from django.urls import reverse
from django.utils import timezone

from . import grading
from .models import Attendance, Exam, Result, ResultPublication, Student

# Chart bars are rendered as absolute-mm table cells (not percentages) so the
# same markup lays out deterministically in a browser and in xhtml2pdf.
ANALYSIS_BAR_MM = 20.0
DIST_BAR_MM = 90.0
MIN_BAR_MM = 0.4


class ReportCardCache:
    """Memoises the per-student / per-cohort data a report card needs."""

    def __init__(self):
        self._results = {}
        self._avg = {}
        self._avg_map = {}
        self._subject_avg = {}
        self._cohort_class = {}
        self._cohort_stream = {}
        self._attendance = {}
        self._student_exams = {}

    # ------------------------------------------------------------------
    # Per student
    # ------------------------------------------------------------------
    def results(self, student, exam):
        key = (student.id, exam.id)
        if key not in self._results:
            self._results[key] = list(
                Result.objects.filter(student=student, exam=exam).select_related("subject")
            )
        return self._results[key]

    def avg_pct(self, student, exam):
        key = (student.id, exam.id)
        if key not in self._avg:
            rs = self.results(student, exam)
            max_score = exam.max_score or 100
            if not rs or not max_score:
                self._avg[key] = None if not rs else 0
            else:
                self._avg[key] = sum(r.marks / max_score * 100 for r in rs) / len(rs)
        return self._avg[key]

    def attendance(self, student, term_obj=None):
        key = (student.id, term_obj.id if term_obj else None)
        if key not in self._attendance:
            recs = Attendance.objects.filter(student=student)
            if term_obj and term_obj.start_date:
                end = term_obj.end_date or date.today()
                recs = recs.filter(date__gte=term_obj.start_date, date__lte=end)
            total = recs.count()
            self._attendance[key] = (
                round(recs.filter(status__in=["Present", "Late"]).count() / total * 100, 1)
                if total
                else None
            )
        return self._attendance[key]

    def student_exams(self, student):
        if student.id not in self._student_exams:
            self._student_exams[student.id] = list(
                Exam.objects.filter(
                    id__in=Result.objects.filter(student=student).values_list("exam_id", flat=True)
                ).order_by("year", "id")
            )
        return self._student_exams[student.id]

    # ------------------------------------------------------------------
    # Cohorts (one query per cohort, reused for every student in it)
    # ------------------------------------------------------------------
    def class_cohort(self, student):
        sc = student.student_class
        if not sc:
            return []
        key = (sc.id, student.school_id)
        if key not in self._cohort_class:
            self._cohort_class[key] = list(
                Student.objects.filter(student_class=sc, school_id=student.school_id)
            )
        return self._cohort_class[key]

    def stream_cohort(self, student):
        sc = student.student_class
        stream = sc.stream if sc else None
        if not stream:
            return []
        key = (stream.id, student.school_id)
        if key not in self._cohort_stream:
            self._cohort_stream[key] = list(
                Student.objects.filter(
                    student_class__stream=stream, school_id=student.school_id
                )
            )
        return self._cohort_stream[key]

    def avg_map(self, exam, students):
        """Whole-cohort averages in one aggregate query."""
        ids = tuple(sorted(s.id for s in students))
        key = (exam.id, ids)
        if key not in self._avg_map:
            max_score = exam.max_score or 100
            rows = (
                Result.objects.filter(exam=exam, student_id__in=ids)
                .values("student_id")
                .annotate(total=Sum("marks"), n=Count("id"))
            )
            mapped = {}
            for row in rows:
                n = row["n"] or 0
                mapped[row["student_id"]] = (
                    round(row["total"] / (n * max_score) * 100, 4) if n and max_score else 0
                )
            self._avg_map[key] = mapped
        return self._avg_map[key]

    def subject_avg(self, exam, student_class):
        """Class average per subject in one aggregate query."""
        key = (exam.id, student_class.id if student_class else None)
        if key not in self._subject_avg:
            if student_class is None:
                self._subject_avg[key] = {}
            else:
                rows = (
                    Result.objects.filter(exam=exam, student__student_class=student_class)
                    .values("subject_id")
                    .annotate(avg_m=Avg("marks"))
                )
                self._subject_avg[key] = {r["subject_id"]: r["avg_m"] for r in rows}
        return self._subject_avg[key]


def published_exam_rows(student):
    """Every exam whose results an admin has published to this learner's class.

    Returns oldest → newest dicts of ``{"exam", "term", "year", "published_at"}``.
    A class accumulates one publication row per publish action, so the newest
    row for each exam decides its state: publishing then un-publishing an exam
    removes it again. This is the ONLY gate portals use to decide what a
    learner (or parent) may see — an exam with no published row never appears.
    """
    klass = getattr(student, "student_class", None)
    if student is None or klass is None:
        return []
    pubs = (
        ResultPublication.objects
        .filter(school=student.school, school_class=klass, exam__isnull=False)
        .select_related("exam", "exam__term")
        .order_by("-published_at")
    )
    newest = {}
    for pub in pubs:
        newest.setdefault(pub.exam_id, pub)

    rows = []
    for pub in newest.values():
        if pub.status != "published":
            continue
        exam = pub.exam
        rows.append({
            "exam": exam,
            "term": exam.term.name if exam.term else (pub.term or ""),
            "year": exam.year or pub.year,
            "published_at": pub.published_at,
        })
    rows.sort(key=lambda row: (row["year"], row["exam"].id))
    return rows


def latest_published_exam(student):
    """The newest exam published to the learner's class, or ``None``."""
    rows = published_exam_rows(student)
    return rows[-1]["exam"] if rows else None


def _fmt_date(d):
    if not d:
        return ""
    suffix = (
        "th"
        if 4 <= d.day <= 20 or 24 <= d.day <= 30
        else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
    )
    return f"{d.day}{suffix} {d.strftime('%B, %Y')}"


def _change_dir(diff):
    if diff is None:
        return "none"
    if diff > 0.05:
        return "up"
    if diff < -0.05:
        return "down"
    return "same"


def _rank_in(cache, exam, cohort):
    """Competition-style ranks (ties share the same rank). Returns (ranks, total)."""
    avgs = cache.avg_map(exam, cohort)
    scored = sorted(
        ((avgs.get(m.id), m) for m in cohort if avgs.get(m.id) is not None and m.id in avgs),
        key=lambda t: t[0],
        reverse=True,
    )
    ranks, prev, rank = {}, None, 0
    for i, (sc, m) in enumerate(scored, start=1):
        if sc != prev:
            rank, prev = i, sc
        ranks[m.id] = rank
    return ranks, len(scored)


def build_report_card_context(student, exam, school, cache=None, request=None):
    """Build everything a report card needs.

    ``student`` / ``exam`` may be ``None`` (used by the picker screens); the
    returned dict then carries empty defaults so templates stay safe.
    """
    cache = cache or ReportCardCache()

    # ---- configurable grading (engine; legacy CBC when no custom system) ----
    gsys = grading.get_active_system(school)
    legend = grading.grading_legend(grading_system=gsys)
    grade_order = [item["grade_code"] for item in legend]
    grade_labels = {item["grade_code"]: item["grade_name"] for item in legend}
    grade_colors = {item["grade_code"]: (item["color"] or "#6b7280") for item in legend}

    # Two-column grading scale (left half / right half) for the footer table.
    _half = (len(legend) + 1) // 2
    grading_rows = [
        [legend[i], legend[i + _half] if i + _half < len(legend) else None]
        for i in range(_half)
    ]

    ctx = {
        "student": student,
        "exam": exam,
        "school": school or (student.school if student else None),
        "rows": [],
        "class_avgs": [],
        "grade_dist": [],
        "term_compare": [],
        "avg_pct": 0,
        "total_marks": 0,
        "total_out_of": 0,
        "pass_rate": 0,
        "passed": 0,
        "sat": 0,
        "position_class": None,
        "position_stream": None,
        "class_size": 0,
        "stream_size": 0,
        "attendance": None,
        "behaviour": None,
        "report_no": "",
        "report_date": "",
        "term_label": "",
        "class_teacher": "",
        "principal_name": "",
        "teacher_comment": "",
        "principal_remark": "",
        "total_points": 0,
        "overall_pl": "",
        "overall_label": "",
        "overall_color": "#0B63CE",
        "grading_legend": legend,
        "grading_rows": grading_rows,
        "grading_system": gsys,
        "report_url": "",
        "dist_total_mm": 0,
        "dist_bar_mm": DIST_BAR_MM,
        "generated_at": timezone.localtime(),
    }

    if not (student and exam):
        return ctx

    selected = cache.results(student, exam)
    if not selected:
        return ctx

    max_score = exam.max_score or 100
    ctx["report_date"] = _fmt_date(date.today())

    # ---- per-subject rows ----
    rows = []
    for r in selected:
        pct = round(r.marks / max_score * 100, 1) if max_score else 0
        g = grading.calculate_grade(r.marks, grading_system=gsys)
        rows.append({
            "subject_id": r.subject_id,
            "subject": r.subject.name,
            "marks": r.marks,
            "out_of": max_score,
            "pct": pct,
            "grade": g["grade_code"],
            "grade_name": g["grade_name"],
            "remark": g["remark"],
            "points": g["points"],
            "status": g["status"],
            "color": grade_colors.get(g["grade_code"], "#6b7280"),
            "is_pass": g["status"] == "Pass",
        })
    rows.sort(key=lambda x: x["subject"])
    ctx["rows"] = rows

    total_marks = sum(r["marks"] for r in rows)
    total_out_of = len(rows) * max_score
    avg_pct = round(total_marks / total_out_of * 100, 1) if total_out_of else 0
    total_points = sum(r["points"] for r in rows)
    overall_g = grading.calculate_grade(avg_pct, grading_system=gsys)
    overall_pl = overall_g["grade_code"]

    sat = len(rows)
    passed = sum(1 for r in rows if r["status"] == "Pass")
    pass_rate = round(passed / sat * 100, 1) if sat else 0

    # ---- positions ----
    cohort_class = cache.class_cohort(student)
    ranks, class_size = _rank_in(cache, exam, cohort_class)
    position_class = ranks.get(student.id)

    cohort_stream = cache.stream_cohort(student)
    stream_size = 0
    position_stream = None
    if cohort_stream:
        s_ranks, stream_size = _rank_in(cache, exam, cohort_stream)
        position_stream = s_ranks.get(student.id)

    # ---- attendance + behaviour ----
    attendance = cache.attendance(student, exam.term)
    if attendance is None:
        behaviour = "—"
    elif attendance >= 95:
        behaviour = "Excellent"
    elif attendance >= 90:
        behaviour = "Very Good"
    elif attendance >= 80:
        behaviour = "Good"
    elif attendance >= 70:
        behaviour = "Fair"
    else:
        behaviour = "Needs Improvement"

    # ---- grade distribution for the class ----
    grade_dist = []
    bucket = Counter()
    class_avgs_map = cache.avg_map(exam, cohort_class)
    for m in cohort_class:
        a = class_avgs_map.get(m.id)
        if a is not None:
            bucket[grading.calculate_grade(a, grading_system=gsys)["grade_code"]] += 1
    total_b = sum(bucket.values()) or 1
    run = 0.0
    for lvl in grade_order:
        cnt = bucket.get(lvl, 0)
        if not cnt:
            continue
        p = round(cnt / total_b * 100, 1)
        grade_dist.append({
            "level": lvl,
            "label": grade_labels.get(lvl, lvl),
            "count": cnt,
            "pct": p,
            "color": grade_colors.get(lvl, "#6b7280"),
            "start": round(run, 1),
            "end": round(run + p, 1),
            "bar_mm": max(MIN_BAR_MM, round(p / 100 * DIST_BAR_MM, 2)),
        })
        run += p
    dist_total_mm = round(sum(g["bar_mm"] for g in grade_dist), 2)

    # ---- class averages per subject (student vs class) ----
    subj_avg = cache.subject_avg(exam, student.student_class)
    class_avgs = [{
        "subject": r["subject"],
        "student_pct": r["pct"],
        "class_pct": round((subj_avg.get(r["subject_id"], 0) or 0) / max_score * 100, 1) if max_score else 0,
        "student_mm": max(MIN_BAR_MM, round(r["pct"] / 100 * ANALYSIS_BAR_MM, 2)),
        "class_mm": max(MIN_BAR_MM, round(
            ((subj_avg.get(r["subject_id"], 0) or 0) / max_score * 100 if max_score else 0)
            / 100 * ANALYSIS_BAR_MM, 2)),
    } for r in rows]

    # ---- term comparison vs previous exam ----
    term_compare = []
    student_exams = cache.student_exams(student)
    prev_exam = None
    for i, ex in enumerate(student_exams):
        if ex.id == exam.id and i > 0:
            prev_exam = student_exams[i - 1]
            break
    if prev_exam:
        prev_results = list(Result.objects.filter(student=student, exam=prev_exam))
        if prev_results:
            prev_max = prev_exam.max_score or 100
            prev_total = sum(r.marks for r in prev_results)
            prev_avg = (
                round(prev_total / (len(prev_results) * prev_max) * 100, 1) if prev_max else 0
            )
            p_ranks, _ = _rank_in(cache, prev_exam, cohort_class)
            prev_pos = p_ranks.get(student.id)
            prev_att = cache.attendance(student, prev_exam.term)

            avg_diff = round(avg_pct - prev_avg, 1)
            pos_diff = (prev_pos or 0) - (position_class or 0)  # positive = climbed
            att_diff = round((attendance or 0) - (prev_att or 0), 1)
            total_diff = total_marks - prev_total

            term_compare = [
                {"metric": "Average Score",
                 "prev": f"{prev_avg}%", "curr": f"{avg_pct}%",
                 "change": f"{'+' if avg_diff > 0 else ''}{avg_diff}%",
                 "dir": _change_dir(avg_diff)},
                {"metric": "Position in Class",
                 "prev": (f"{prev_pos} / {class_size}" if prev_pos else "—"),
                 "curr": (f"{position_class} / {class_size}" if position_class else "—"),
                 "change": (f"+{pos_diff}" if pos_diff > 0 else (str(pos_diff) if pos_diff < 0 else "—")),
                 "dir": _change_dir(pos_diff)},
                {"metric": "Attendance",
                 "prev": (f"{prev_att}%" if prev_att is not None else "—"),
                 "curr": (f"{attendance}%" if attendance is not None else "—"),
                 "change": (f"{'+' if att_diff > 0 else ''}{att_diff}%"
                            if attendance is not None and prev_att is not None else "—"),
                 "dir": _change_dir(att_diff)},
                {"metric": "Total Marks",
                 "prev": f"{prev_total}/{len(prev_results) * prev_max}",
                 "curr": f"{total_marks}/{total_out_of}",
                 "change": f"{'+' if total_diff > 0 else ''}{total_diff}",
                 "dir": _change_dir(total_diff)},
            ]

    # ---- report metadata ----
    if exam.term:
        term_label = f"{exam.term.name.upper()}, {exam.year} ACADEMIC YEAR"
        t_digits = re.findall(r"\d+", exam.term.name)
        term_short = f"T{t_digits[0]}" if t_digits else re.sub(r"[^A-Za-z0-9]", "", exam.term.name)[:2].upper()
    else:
        term_label = f"{exam.year} ACADEMIC YEAR"
        term_short = f"Y{exam.year}"
    code = (school.code or school.name[:3].upper()) if school else "SR"
    report_no = f"{code}/{exam.year}/{term_short}/{student.student_id.rsplit('/', 1)[-1]}"
    class_teacher = (
        student.student_class.teacher.full_name
        if (student.student_class and student.student_class.teacher) else "—"
    )
    principal_name = ""
    if school and school.admin:
        principal_name = school.admin.get_full_name() or school.admin.username

    # ---- auto comments ----
    best = max(rows, key=lambda r: r["pct"]) if rows else None
    worst = min(rows, key=lambda r: r["pct"]) if rows else None
    if avg_pct >= 75:
        teacher_comment = (
            f"{student.name} has performed exceptionally well this term, with an average of "
            f"{avg_pct}%. {best['subject']} stands out as a particular strength. Keep up the outstanding work!"
        )
    elif avg_pct >= 58:
        teacher_comment = (
            f"{student.name} is a hardworking student who has shown solid progress this term, "
            f"averaging {avg_pct}%. {best['subject']} is a clear strength; a little more attention "
            f"to {worst['subject']} will lift results even higher."
        )
    elif avg_pct >= 41:
        teacher_comment = (
            f"{student.name} has the ability to perform well and averaged {avg_pct}% this term. "
            f"Greater consistency and focus, especially in {worst['subject']}, are encouraged."
        )
    else:
        teacher_comment = (
            f"{student.name} averaged {avg_pct}% this term and would benefit from a structured "
            f"revision plan and extra support, particularly in {worst['subject']}. We are here to help."
        )
    if pass_rate >= 90:
        principal_remark = (
            f"{student.name} has demonstrated commendable academic growth and discipline. "
            "The school congratulates this performance and encourages continued excellence."
        )
    elif pass_rate >= 60:
        principal_remark = (
            f"{student.name} continues to show good academic standing and positive conduct. "
            "Maintaining focus and consistency will lead to even greater achievement."
        )
    else:
        principal_remark = (
            f"{student.name} is encouraged to apply greater effort towards the subjects that "
            "need attention. With determination and support, improvement is very achievable."
        )

    # ---- link back to the individual report (footer "Report URL") ----
    report_url = ""
    if request is not None:
        try:
            report_url = request.build_absolute_uri(
                reverse("student_report")
                + f"?class_id={student.student_class_id or ''}"
                + f"&student_id={student.id}&exam_id={exam.id}"
            )
        except Exception:
            report_url = ""

    ctx.update({
        "rows": rows,
        "class_avgs": class_avgs,
        "grade_dist": grade_dist,
        "term_compare": term_compare,
        "avg_pct": avg_pct,
        "total_marks": total_marks,
        "total_out_of": total_out_of,
        "pass_rate": pass_rate,
        "passed": passed,
        "sat": sat,
        "position_class": position_class,
        "position_stream": position_stream,
        "class_size": class_size,
        "stream_size": stream_size,
        "attendance": attendance,
        "behaviour": behaviour,
        "report_no": report_no,
        "term_label": term_label,
        "class_teacher": class_teacher,
        "principal_name": principal_name,
        "teacher_comment": teacher_comment,
        "principal_remark": principal_remark,
        "total_points": total_points,
        "overall_pl": overall_pl,
        "overall_label": grade_labels.get(overall_pl, ""),
        "overall_color": grade_colors.get(overall_pl, "#0B63CE"),
        "report_url": report_url,
        "dist_total_mm": dist_total_mm,
        "dist_bar_mm": DIST_BAR_MM,
    })
    return ctx
