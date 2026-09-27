import io
import re
from datetime import timedelta

from django.db import transaction
from django.template.loader import render_to_string
from docx import Document
from pypdf import PdfReader
from xhtml2pdf import pisa

from .models import (
    AcademicWeek, CurriculumSection, LessonPlan, ResourceChunk, SchemeEntry,
)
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
            # Heading lines like "STRAND 1.0 NUMBERS" include digits and
            # dots — the class must allow them or whole PDFs collapse into
            # a single unreviewable block.
            blocks = [block.strip() for block in re.split(r"\n\s*\n|(?=\n[A-Z0-9][A-Z0-9 \-/.]{3,}\n)", text) if block.strip()]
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
        days = [cursor + timedelta(days=offset) for offset in range((week_end - cursor).days + 1)]
        working_days = sum(1 for day in days if day.weekday() < 5)
        AcademicWeek.objects.create(
            calendar=calendar,
            number=week_number,
            start_date=cursor,
            end_date=week_end,
            working_days=working_days,
            label=f"Week {week_number}",
            # Weeks dominated by weekends/holidays are not instructional;
            # planning never places lessons there.
            is_instructional=working_days > 0,
        )
        cursor = week_end + timedelta(days=1)
        week_number += 1
    return calendar.weeks.count()


def retrieve_sections(grade, subject_name, limit=60):
    """Hybrid retrieval: dense embedding ranking when AI is configured,
    keyword ranking as the deterministic fallback.

    Only HUMAN-APPROVED curriculum sections are retrieved — AI extraction is
    never authoritative until a Control Tower administrator approves it.
    """
    sections = list(
        CurriculumSection.objects.filter(
            document__status="ready",
            document__grade=grade,
            review_status="approved",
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


@transaction.atomic
def parse_resource_document(resource):
    """Extract and chunk an uploaded textbook/guide into ResourceChunks.

    The parsing is deliberately light (headings + blocks, like the curriculum
    parser) so it works offline without AI; embeddings are added when a key
    is configured.
    """
    resource.status = "processing"
    resource.processing_error = ""
    resource.save(update_fields=["status", "processing_error", "updated_at"])
    resource.chunks.all().delete()
    try:
        resource.file.open("rb")
        reader = PdfReader(resource.file)
        pages = []
        chunks = []
        order = 0
        for page_number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append(text)
            blocks = [
                block.strip()
                for block in re.split(r"\n\s*\n|(?=\n[A-Z][A-Z \-/]{4,}\n)", text)
                if block.strip()
            ]
            for block in blocks:
                lines = [line.strip() for line in block.splitlines() if line.strip()]
                if not lines:
                    continue
                title = lines[0][:300]
                content = "\n".join(lines[1:]).strip() or title
                lowered = title.lower()
                if "chapter" in lowered or "unit" in lowered:
                    chunk_type = "chapter"
                elif "example" in lowered:
                    chunk_type = "example"
                elif "exercise" in lowered or "question" in lowered:
                    chunk_type = "exercise"
                elif "activity" in lowered:
                    chunk_type = "activity"
                elif "define" in lowered or "definition" in lowered or "glossary" in lowered:
                    chunk_type = "definition"
                else:
                    chunk_type = "content"
                chunks.append(
                    ResourceChunk(
                        resource=resource,
                        chunk_type=chunk_type,
                        title=title,
                        content=content,
                        page_number=page_number,
                        order=order,
                    )
                )
                order += 1
        if chunks:
            ResourceChunk.objects.bulk_create(chunks)
            ai.embed_chunks(chunks)
        resource.page_count = len(reader.pages)
        resource.extracted_text = "\n\n".join(pages)
        resource.status = "ready"
        resource.save(
            update_fields=[
                "page_count", "extracted_text", "status",
                "processing_error", "updated_at",
            ]
        )
    except Exception as exc:
        resource.status = "failed"
        resource.processing_error = str(exc)[:2000]
        resource.save(update_fields=["status", "processing_error", "updated_at"])
        raise
    finally:
        resource.file.close()
    return resource


def retrieve_resource_chunks(grade, subject_name, limit=30):
    """Approved-resource retrieval feeding scheme/lesson generation."""
    chunks = list(
        ResourceChunk.objects.filter(
            resource__status="ready",
            resource__is_approved=True,
            resource__grade=grade,
        ).select_related("resource")[:800]
    )
    if not chunks:
        return []
    query_vector = ai._query_embedding(f"{subject_name} {grade.name}")
    if query_vector is not None:
        scored = []
        for chunk in chunks:
            vector = chunk.embedding or None
            if vector:
                scored.append((-ai._cosine(query_vector, vector), chunk.order, chunk))
            else:
                scored.append((float("inf"), chunk.order, chunk))
        scored.sort(key=lambda row: (row[0], row[1]))
        return [row[2] for row in scored[:limit]]
    subject_terms = {p.lower() for p in re.findall(r"\w+", subject_name) if len(p) > 2}
    ranked = []
    for chunk in chunks:
        haystack = f"{chunk.title} {chunk.content}".lower()
        score = sum(haystack.count(term) for term in subject_terms)
        ranked.append((score, chunk.order, chunk))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in ranked[:limit]]


def regenerate_scheme_entry(entry, user=None):
    """Rebuild a single scheme row from approved curriculum content without
    touching the rest of the scheme (targeted regeneration)."""
    scheme = entry.scheme
    sections = retrieve_sections(scheme.grade, scheme.subject.name, limit=40)
    if not sections:
        raise ValueError(
            "No approved curriculum content matches this grade yet. "
            "Upload, review and approve curriculum sections first."
        )
    # Prefer outcome/activity sections around the entry's current strand when
    # it is already set, else the first strand in the approved content.
    focus = (entry.strand or "").strip().lower()
    if focus:
        matching = [
            s for s in sections
            if focus in (s.title or "").lower() or focus in (s.content or "").lower()
        ]
        sections = matching or sections
    typed = {}
    for section in sections[:25]:
        typed.setdefault(section.section_type, []).append(section)

    def content(key):
        return "\n".join(item.content for item in typed.get(key, []))[:4000]

    entry.learning_outcomes = content("outcome") or content("content") or entry.learning_outcomes
    entry.competencies = content("competency") or entry.competencies
    entry.values = content("value") or entry.values
    entry.pcis = content("pci") or entry.pcis
    entry.activities = content("activity") or entry.activities
    entry.resources = content("resource") or entry.resources
    entry.assessment = content("assessment") or entry.assessment
    entry.source_sections.set(sections[:25])
    entry.save()
    return entry
