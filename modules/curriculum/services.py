import io
import re
from datetime import timedelta

from django.db import transaction
from django.template.loader import render_to_string
from docx import Document
from pypdf import PdfReader
from xhtml2pdf import pisa

from .models import AcademicWeek, CurriculumSection, LessonPlan, SchemeEntry
from . import ai


HEADING_TYPES = {
    "strand": "strand",
    "sub strand": "sub_strand",
    "sub-strand": "sub_strand",
    "learning outcome": "outcome",
    "specific learning outcome": "outcome",
    "core competenc": "competency",
    "value": "value",
    "pertinent contemporary": "pci",
    "learning experience": "activity",
    "activit": "activity",
    "resource": "resource",
    "assessment": "assessment",
    "teacher note": "notes",
}


def _classify_heading(text):
    lowered = text.lower().strip(" :.-")
    for key, section_type in HEADING_TYPES.items():
        if key in lowered:
            return section_type
    return "content"


@transaction.atomic
def parse_curriculum_document(document):
    document.status = "processing"
    document.processing_error = ""
    document.save(update_fields=["status", "processing_error", "updated_at"])
    document.sections.all().delete()
    try:
        document.file.open("rb")
        reader = PdfReader(document.file)
        pages = []
        sections = []
        order = 0
        for page_number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append(text)
            blocks = [block.strip() for block in re.split(r"\n\s*\n|(?=\n[A-Z][A-Z \-/]{4,}\n)", text) if block.strip()]
            for block in blocks:
                lines = [line.strip() for line in block.splitlines() if line.strip()]
                if not lines:
                    continue
                title = lines[0][:300]
                content = "\n".join(lines[1:]).strip() or title
                section_type = _classify_heading(title)
                sections.append(
                    CurriculumSection(
                        document=document,
                        section_type=section_type,
                        title=title,
                        content=content,
                        page_number=page_number,
                        order=order,
                    )
                )
                order += 1
        if sections:
            CurriculumSection.objects.bulk_create(sections)
            # Index the new sections for AI retrieval (no-op without a key).
            ai.embed_sections(sections)
        document.page_count = len(reader.pages)
        document.extracted_text = "\n\n".join(pages)
        document.status = "ready"
        document.save(
            update_fields=[
                "page_count", "extracted_text", "status",
                "processing_error", "updated_at",
            ]
        )
    except Exception as exc:
        document.status = "failed"
        document.processing_error = str(exc)[:2000]
        document.save(update_fields=["status", "processing_error", "updated_at"])
        raise
    finally:
        document.file.close()
    return document


@transaction.atomic
def generate_calendar_weeks(calendar):
    calendar.weeks.all().delete()
    cursor = calendar.start_date
    week_number = 1
    while cursor <= calendar.end_date:
        week_end = min(cursor + timedelta(days=6), calendar.end_date)
        working_days = sum(
            1 for offset in range((week_end - cursor).days + 1)
            if (cursor + timedelta(days=offset)).weekday() < 5
        )
        AcademicWeek.objects.create(
            calendar=calendar,
            number=week_number,
            start_date=cursor,
            end_date=week_end,
            working_days=working_days,
            label=f"Week {week_number}",
        )
        cursor = week_end + timedelta(days=1)
        week_number += 1
    return calendar.weeks.count()


def retrieve_sections(grade, subject_name, limit=60):
    """Hybrid retrieval: dense embedding ranking when AI is configured,
    keyword ranking as the deterministic fallback."""
    sections = list(
        CurriculumSection.objects.filter(
            document__status="ready",
            document__grade=grade,
        ).select_related("document", "document__learning_area")[:1000]
    )
    if not sections:
        return []

    query = f"{subject_name} {grade.name}"
    query_vector = ai._query_embedding(query)
    if query_vector is not None:
        return ai.rank_sections_by_embedding(sections, query_vector, limit)

    subject_terms = {part.lower() for part in re.findall(r"\w+", subject_name) if len(part) > 2}
    ranked = []
    for section in sections:
        haystack = (
            f"{section.title} {section.content} "
            f"{section.document.learning_area or ''}"
        ).lower()
        score = sum(haystack.count(term) for term in subject_terms)
        ranked.append((score, section.order, section))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in ranked[:limit]]


@transaction.atomic
def generate_scheme_entries(scheme, user=None):
    scheme.entries.all().delete()
    weeks = list(
        (scheme.calendar.weeks.all() if scheme.calendar_id else AcademicWeek.objects.none())
    )
    sections = retrieve_sections(scheme.grade, scheme.subject.name)
    if not sections:
        raise ValueError(
            "No parsed curriculum content matches this grade. Upload and process a curriculum PDF first."
        )
    if not weeks:
        raise ValueError("The selected calendar has no academic weeks.")

    # AI path first; falls back to deterministic keyword generation.
    if ai.ai_enabled():
        created = ai.generate_scheme_with_ai(
            scheme, sections, weeks, school=scheme.school, user=user,
        )
        if created:
            scheme.generation_method = "ai"
            scheme.save(update_fields=["generation_method", "updated_at"])
            return created

    strand = ""
    sub_strand = ""
    buckets = [[] for _ in weeks]
    for index, section in enumerate(sections):
        buckets[min(index * len(weeks) // max(len(sections), 1), len(weeks) - 1)].append(section)

    for index, (week, bucket) in enumerate(zip(weeks, buckets), start=1):
        typed = {}
        for section in bucket:
            typed.setdefault(section.section_type, []).append(section)
            if section.section_type == "strand":
                strand = section.title
            elif section.section_type == "sub_strand":
                sub_strand = section.title
        content = lambda key: "\n".join(
            item.content for item in typed.get(key, [])
        )
        entry = SchemeEntry.objects.create(
            scheme=scheme,
            week=week,
            sequence=index,
            strand=strand or (bucket[0].title if bucket else ""),
            sub_strand=sub_strand,
            learning_outcomes=content("outcome") or content("content"),
            competencies=content("competency"),
            values=content("value"),
            pcis=content("pci"),
            activities=content("activity"),
            resources=content("resource"),
            assessment=content("assessment"),
        )
        entry.source_sections.set(bucket)
    scheme.generation_method = "keyword"
    scheme.generation_notes = "Keyword retrieval fallback (AI unavailable or failed)."
    scheme.save(update_fields=["generation_method", "generation_notes", "updated_at"])
    return scheme.entries.count()


def populate_lesson_plan(lesson, user=None):
    entry = lesson.scheme_entry
    if not entry:
        return lesson
    # AI path first; falls back to the deterministic template.
    if ai.ai_enabled() and ai.generate_lesson_with_ai(
        lesson, entry, school=lesson.school, user=user,
    ):
        lesson.generation_method = "ai"
        lesson.save(update_fields=["generation_method", "updated_at"])
        return lesson
    lesson.generation_method = "keyword"
    lesson.objectives = entry.learning_outcomes
    lesson.introduction = (
        f"Connect prior learning to {entry.sub_strand or entry.strand}. "
        "Share the lesson purpose and success criteria with learners."
    )
    lesson.teacher_activities = entry.activities or "Guide a curriculum-grounded learning activity."
    lesson.learner_activities = entry.activities or "Participate, practise, discuss, and demonstrate understanding."
    lesson.differentiated_learning = (
        "Provide scaffolds and peer support where needed; offer an extension task "
        "to learners who demonstrate early mastery."
    )
    lesson.resources = entry.resources
    lesson.assessment = entry.assessment or "Use observation, questioning, and an exit task."
    lesson.homework = f"Reinforce the learning outcomes for {entry.sub_strand or entry.strand}."
    lesson.reflection = "Record evidence of learning and adjustments needed for the next lesson."
    lesson.remedial_activities = "Re-teach unmet outcomes using concrete examples and guided practice."
    lesson.extension_activities = "Apply the concept in a new context or learner-led project."
    lesson.save()
    return lesson


def scheme_docx(scheme):
    document = Document()
    document.add_heading(scheme.title, 0)
    document.add_paragraph(
        f"{scheme.school.name} | {scheme.subject.name} | {scheme.grade.name} | "
        f"{scheme.academic_year.name} {scheme.term.name}"
    )
    table = document.add_table(rows=1, cols=8)
    headers = ["Week", "Strand", "Sub Strand", "Outcomes", "Activities", "Resources", "Assessment", "Remarks"]
    for cell, label in zip(table.rows[0].cells, headers):
        cell.text = label
    for entry in scheme.entries.select_related("week"):
        values = [
            str(entry.week or entry.sequence), entry.strand, entry.sub_strand,
            entry.learning_outcomes, entry.activities, entry.resources,
            entry.assessment, entry.remarks,
        ]
        for cell, value in zip(table.add_row().cells, values):
            cell.text = value or ""
    output = io.BytesIO()
    document.save(output)
    output.seek(0)
    return output


def render_pdf(template_name, context):
    output = io.BytesIO()
    html = render_to_string(template_name, context)
    result = pisa.CreatePDF(io.StringIO(html), dest=output)
    if result.err:
        raise ValueError("PDF generation failed.")
    output.seek(0)
    return output
