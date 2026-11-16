import datetime
import hashlib
import io
import re
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.template.loader import render_to_string
from docx import Document
from pypdf import PdfReader
from xhtml2pdf import pisa

from django.core.exceptions import ValidationError
from results.models import AcademicYear, School

from .models import (
    AcademicCalendar, AcademicWeek, CurriculumSection, LessonDelivery, LessonPlan,
    ResourceChunk, SchemeEntry,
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


def _content_signature(section_type, title, content):
    """Stable identity of an extracted block, used to make reprocessing
    idempotent: unchanged blocks keep their row (and with it the human
    review state, embeddings, and scheme provenance links)."""
    payload = "\x1f".join((section_type, title, content)).encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def parse_curriculum_document(document):
    """Extract typed curriculum sections from an uploaded PDF.

    Reprocessing is IDEMPOTENT: blocks whose (type, title, content) are
    unchanged keep their existing row — approved review state, embeddings,
    and SchemeEntry.source_sections provenance all survive. New blocks enter
    as ``pending`` for the human review queue; blocks that disappeared from
    the PDF are removed.

    A PDF with no extractable text (a scanned/image-only file) is marked
    ``failed`` with a clear diagnostic instead of silently succeeding with
    zero sections. Failure state is saved OUTSIDE the parse transaction so
    it survives the rollback of partial extraction.
    """
    document.status = "processing"
    document.processing_error = ""
    document.save(update_fields=["status", "processing_error", "updated_at"])
    try:
        with transaction.atomic():
            document.file.open("rb")
            reader = PdfReader(document.file)
            pages = []
            parsed = []  # (section_type, title, content, page_number, order)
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
                    parsed.append((section_type, title, content, page_number, order))
                    order += 1
            extracted_text = "\n\n".join(pages)
            if not extracted_text:
                raise ValueError(
                    "No text could be extracted from this PDF. It is probably "
                    "a scanned or image-only document — OCR is not enabled on "
                    "this server, so please upload a text-based PDF."
                )
            extracted_at = timezone.now().isoformat()
            existing_by_signature = {}
            for section in document.sections.all():
                signature = _content_signature(
                    section.section_type, section.title, section.content
                )
                existing_by_signature.setdefault(signature, []).append(section)
            keep_ids = []
            created = []
            for section_type, title, content, page_number, block_order in parsed:
                signature = _content_signature(section_type, title, content)
                candidates = existing_by_signature.get(signature)
                if candidates:
                    section = candidates.pop(0)
                    keep_ids.append(section.pk)
                    if (section.page_number != page_number
                            or section.order != block_order):
                        section.page_number = page_number
                        section.order = block_order
                        section.save(update_fields=["page_number", "order"])
                    continue
                created.append(
                    CurriculumSection(
                        document=document,
                        section_type=section_type,
                        title=title,
                        content=content,
                        page_number=page_number,
                        order=block_order,
                        # Extraction provenance: which extractor produced this
                        # block and when, for the review queue and audits.
                        metadata={
                            "extractor": "pypdf-heading-v1",
                            "extracted_at": extracted_at,
                        },
                    )
                )
            if keep_ids:
                document.sections.exclude(pk__in=keep_ids).delete()
            else:
                document.sections.all().delete()
            if created:
                CurriculumSection.objects.bulk_create(created)
                # Index new sections for AI retrieval (no-op without a key).
                ai.embed_sections(created)
            document.page_count = len(reader.pages)
            document.extracted_text = extracted_text
            document.status = "ready"
            document.save(
                update_fields=[
                    "page_count", "extracted_text", "status",
                    "processing_error", "updated_at",
                ]
            )
    except Exception as exc:
        # Saved after the atomic block has rolled back the partial parse, so
        # the diagnostic survives (the old in-transaction save was lost).
        document.status = "failed"
        document.processing_error = str(exc)[:2000]
        document.save(update_fields=["status", "processing_error", "updated_at"])
        raise
    finally:
        document.file.close()
    return document


MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}
_DATE_RE = re.compile(r"([A-Za-z]+)\.?\s+(\d{1,2}),?\s*(\d{4})?")


def _parse_calendar_date(raw, default_year=None):
    """'January 5, 2026' / 'January 5 2026' -> datetime.date or None."""
    match = _DATE_RE.search(raw or "")
    if not match:
        return None
    month = MONTHS.get(match.group(1).lower())
    if not month:
        return None
    year = int(match.group(3)) if match.group(3) else default_year
    if not year:
        return None
    try:
        return datetime.date(year, month, int(match.group(2)))
    except ValueError:
        return None


def _parse_date_range(pairs, default_year=None):
    """First/last dates from _DATE_RE.findall tuples, inheriting missing years.

    Calendar rows like 'February 25 - March 1, 2026' carry a single explicit
    year, and 'December 21 - January 2, 2027' rolls the earlier date back a
    year when the range crosses New Year.
    """
    parsed = []
    for month_name, day, text_year in pairs:
        month = MONTHS.get(month_name.lower())
        if not month:
            continue
        parsed.append([month, int(day), int(text_year) if text_year else None])
    if not parsed:
        return None, None

    anchors = [i for i, item in enumerate(parsed) if item[2]]
    if anchors:
        anchor = anchors[0]
        for i in range(anchor - 1, -1, -1):
            bump = 1 if parsed[i][0] > parsed[i + 1][0] else 0
            parsed[i][2] = parsed[i + 1][2] - bump
        for i in range(anchor + 1, len(parsed)):
            bump = 1 if parsed[i][0] < parsed[i - 1][0] else 0
            parsed[i][2] = parsed[i - 1][2] + bump
    else:
        for item in parsed:
            item[2] = default_year

    try:
        start = datetime.date(parsed[0][2], parsed[0][0], parsed[0][1])
        end = datetime.date(parsed[-1][2], parsed[-1][0], parsed[-1][1])
    except ValueError:
        return None, None
    return start, end


@transaction.atomic
def parse_calendar_document(calendar, year=None):
    """Extract the official term structure from an uploaded school calendar PDF.

    Handles the standard MoE layout: TERMS (opening/closing), Half-Term
    breaks, Holidays and National Exams. Produces one draft AcademicCalendar
    per term ('<Year> Term <n>') with weeks generated and non-instructional
    weeks flagged (half_term / is_examination). Returns created calendars.
    """
    calendar.source_document.open("rb")
    try:
        reader = PdfReader(calendar.source_document)
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    finally:
        calendar.source_document.close()

    if year is None:
        match = re.search(r"\b(20\d{2})\b", text)
        year = int(match.group(1)) if match else timezone.localdate().year

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    term_rows = []      # (term_no, opening, closing)
    half_terms = []     # (start, end)
    exam_windows = []   # (start, end)
    holiday_windows = []  # (start, end)
    closing_windows = []  # (start, end)

    for line in lines:
        lowered = line.lower()
        dates = _DATE_RE.findall(line)

        # Half-term rows read 'Term 1 Half-Term  February 25 - March 1, 2026'
        # so they must be tested before the plain term-row pattern below.
        if "half-term" in lowered or "half term" in lowered:
            start, end = _parse_date_range(dates, year)
            if start and end and end >= start:
                half_terms.append((start, end))
            continue

        # Holiday rows read 'April Holidays  April 6 - 10, 2026' and must be
        # matched before the term-row pattern below.
        if "holiday" in lowered:
            start, end = _parse_date_range(dates, year)
            if start and end and end >= start:
                holiday_windows.append((start, end))
            continue

        term_match = re.match(r"term\s*(\d)\b", lowered)
        if term_match and "half" not in lowered and len(dates) >= 2:
            opening, closing = _parse_date_range(dates, year)
            if opening and closing and closing > opening:
                term_rows.append((int(term_match.group(1)), opening, closing))
            continue

        # Explicit closing rows: 'Closing April 3, 2026' / 'Close of term ...'
        if "clos" in lowered:
            start, end = _parse_date_range(dates, year)
            if start and end and end >= start:
                closing_windows.append((start, end))
            continue

        if any(
            k in lowered
            for k in ("kpsea", "klea", "kjsea", "kplea", "kjsa", "kcse", "national exam")
        ):
            start, end = _parse_date_range(dates, year)
            if start and end and end >= start:
                exam_windows.append((start, end))
            continue

    if not term_rows:
        raise ValueError(
            "No term rows found. Expected lines like "
            "'Term 1  January 5, 2026  April 3, 2026  13 Weeks'."
        )

    def overlaps(start, end, window):
        return start <= window[1] and end >= window[0]

    created = []
    for term_no, opening, closing in term_rows:
        term_calendar = AcademicCalendar.objects.create(
            school=calendar.school,
            title=f"{year} Term {term_no}",
            version=calendar.version,
            start_date=opening,
            end_date=closing,
            status="draft",
            uploaded_by=calendar.uploaded_by,
        )
        generate_calendar_weeks(term_calendar)
        for week in term_calendar.weeks.all():
            if any(overlaps(week.start_date, week.end_date, ht) for ht in half_terms):
                week.half_term = True
                week.break_kind = "half_term"
                week.is_instructional = False
                week.label = f"Week {week.number} (half-term)"
                week.save(update_fields=[
                    "half_term", "break_kind", "is_instructional", "label",
                ])
            elif any(overlaps(week.start_date, week.end_date, ex) for ex in exam_windows):
                week.is_examination = True
                week.break_kind = "examination"
                week.is_instructional = False
                week.label = f"Week {week.number} (national exams)"
                week.save(update_fields=[
                    "is_examination", "break_kind", "is_instructional", "label",
                ])
            elif any(
                overlaps(week.start_date, week.end_date, hol) for hol in holiday_windows
            ):
                week.break_kind = "holiday"
                week.is_instructional = False
                week.label = f"Week {week.number} (holiday)"
                week.save(update_fields=["break_kind", "is_instructional", "label"])
            elif any(
                overlaps(week.start_date, week.end_date, cw) for cw in closing_windows
            ) or (week.start_date <= closing <= week.end_date):
                # The week holding the term's closing date is the closing week,
                # even when the calendar states it only via the term row.
                week.break_kind = "closing"
                week.is_instructional = False
                week.label = f"Week {week.number} (closing)"
                week.save(update_fields=["break_kind", "is_instructional", "label"])
        created.append(term_calendar)
    return created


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


def retrieve_sections(grade, subject_name, limit=60, school=None):
    """Approved-evidence retrieval for scheme/lesson generation.

    Delegates to the modular retrieval layer (``modules.curriculum.retrieval``)
    which enforces HUMAN-APPROVED-only candidates, tenant scoping (the
    school's documents plus platform-wide ones), and hybrid keyword/semantic
    ranking with the deterministic keyword path as guaranteed fallback.
    """
    from . import retrieval

    sections_qs = CurriculumSection.objects.filter(
        document__status="ready",
        document__grade=grade,
        review_status="approved",
    )
    if school is not None:
        sections_qs = sections_qs.filter(
            Q(document__school=school) | Q(document__school__isnull=True)
        )
    sections = list(
        sections_qs.select_related("document", "document__learning_area")[:1000]
    )
    if not sections:
        return []
    ranked, _mode = retrieval.rank_sections(
        sections,
        keyword_query=subject_name,
        semantic_query=f"{subject_name} {grade.name}",
        limit=limit,
        order_getter=lambda section: section.order,
    )
    return ranked


def _page_label(pages):
    """Compact page citation: ``p. 4`` or ``pp. 1–3, 7``."""
    numbers = sorted({int(page) for page in pages if page})
    if not numbers:
        return ""
    ranges, start, previous = [], numbers[0], numbers[0]
    for number in numbers[1:]:
        if number == previous + 1:
            previous = number
            continue
        ranges.append((start, previous))
        start = previous = number
    ranges.append((start, previous))
    parts = [
        str(a) if a == b else f"{a}–{b}"
        for a, b in ranges
    ]
    return ("p. " if len(parts) == 1 and "–" not in parts[0] else "pp. ") + ", ".join(parts)


def resource_citations(chunks):
    """Exact title + page citations for the books behind one scheme row."""
    grouped = {}
    for chunk in chunks or []:
        resource = getattr(chunk, "resource", None)
        if resource is None:
            continue
        item = grouped.setdefault(resource.pk, {
            "title": (resource.title or "Resource").strip(),
            "pages": [],
        })
        if chunk.page_number:
            item["pages"].append(chunk.page_number)
    citations = []
    for item in grouped.values():
        pages = _page_label(item["pages"])
        citations.append(
            f"{item['title']}{(' ' + pages) if pages else ''}"
        )
    return "; ".join(citations)


def _bucket_items(items, weeks):
    """Spread evidence across teaching weeks without dropping any resource."""
    buckets = [[] for _ in weeks]
    total = len(items)
    if not total:
        return buckets
    for index, item in enumerate(items):
        bucket = min(index * len(weeks) // total, len(weeks) - 1)
        buckets[bucket].append(item)
    return buckets


@transaction.atomic
def generate_scheme_entries(scheme, user=None):
    scheme.entries.all().delete()
    weeks = list(
        (scheme.calendar.weeks.all() if scheme.calendar_id else AcademicWeek.objects.none())
    )
    sections = retrieve_sections(scheme.grade, scheme.subject.name, school=scheme.school)
    if not sections:
        raise ValueError(
            "No parsed curriculum content matches this grade. Upload and process a curriculum PDF first."
        )
    if not weeks:
        raise ValueError("The selected calendar has no academic weeks.")

    # Break weeks (half-term, holiday, exams, closing) stay visible in the
    # scheme grid — they render as full-width rows at their calendar position —
    # but lesson content is only distributed across instructional weeks.
    teaching_weeks = [w for w in weeks if not w.is_break]
    if not teaching_weeks:
        raise ValueError(
            "The selected calendar has no instructional weeks (all weeks are breaks)."
        )

    resource_chunks = retrieve_resource_chunks(
        scheme.grade, scheme.subject.name, limit=120,
    )
    resource_buckets = _bucket_items(resource_chunks, teaching_weeks)

    # AI path first; falls back to deterministic keyword generation.
    if ai.ai_enabled():
        created = ai.generate_scheme_with_ai(
            scheme, sections, teaching_weeks, school=scheme.school, user=user,
            resource_chunks=resource_chunks,
        )
        if created:
            scheme.generation_method = "ai"
            scheme.save(update_fields=["generation_method", "updated_at"])
            return created

    strand = ""
    sub_strand = ""
    buckets = _bucket_items(sections, teaching_weeks)

    for index, (week, bucket) in enumerate(zip(teaching_weeks, buckets), start=1):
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
        citation = resource_citations(resource_buckets[index - 1])
        materials = content("resource")
        if citation and citation not in materials:
            materials = "\n".join(part for part in (materials, citation) if part)
        entry = SchemeEntry.objects.create(
            scheme=scheme,
            week=week,
            sequence=index,
            strand=strand or (bucket[0].title if bucket else ""),
            sub_strand=sub_strand,
            learning_outcomes=content("outcome") or content("content"),
            key_inquiry=content("inquiry"),
            competencies=content("competency"),
            values=content("value"),
            pcis=content("pci"),
            activities=content("activity"),
            resources=materials,
            reference=citation or content("reference"),
            assessment=content("assessment"),
        )
        entry.source_sections.set(bucket)
    scheme.generation_method = "keyword"
    scheme.generation_notes = "Keyword retrieval fallback (AI unavailable or failed)."
    scheme.save(update_fields=["generation_method", "generation_notes", "updated_at"])
    return scheme.entries.count()


def validate_delivery_status_transition(current_status, new_status):
    """Enforce the LessonDelivery lifecycle; never allow backward jumps.

    Re-saving the same status is always allowed so delivery details
    (coverage, reflection, dates) can be corrected without reopening.
    """
    if current_status == new_status:
        return
    if current_status == LessonDelivery.PLANNED and new_status not in {
        LessonDelivery.READY,
        LessonDelivery.TAUGHT,
        LessonDelivery.PARTIALLY_TAUGHT,
        LessonDelivery.RESCHEDULED,
        LessonDelivery.CANCELLED,
    }:
        raise ValidationError(
            "A planned lesson must first be set ready, moved, or cancelled."
        )
    if current_status == LessonDelivery.READY and new_status not in {
        LessonDelivery.TAUGHT,
        LessonDelivery.PARTIALLY_TAUGHT,
        LessonDelivery.RESCHEDULED,
        LessonDelivery.CANCELLED,
    }:
        raise ValidationError(
            "A ready lesson must be marked taught, moved, or cancelled."
        )
    if current_status == LessonDelivery.TAUGHT and new_status not in {
        LessonDelivery.REFLECTED,
        LessonDelivery.NOT_TAUGHT,
        LessonDelivery.RESCHEDULED,
        LessonDelivery.CANCELLED,
    }:
        raise ValidationError(
            "A taught lesson must be reflected, marked not taught, rescheduled, or cancelled."
        )
    if current_status == LessonDelivery.REFLECTED and new_status not in {
        LessonDelivery.ASSESSED,
        LessonDelivery.PARTIALLY_TAUGHT,
        LessonDelivery.NOT_TAUGHT,
        LessonDelivery.CANCELLED,
    }:
        raise ValidationError(
            "A reflected lesson must be assessed, moved to an exception state, or cancelled."
        )
    if current_status == LessonDelivery.ASSESSED:
        raise ValidationError(
            "An assessed lesson cannot be changed. Reopen an exception first."
        )


def scheme_rows(scheme):
    """Grid rows for a scheme, aligned 1:1 with the calendar's weeks.

    Returns a list of {"kind": "lesson" | "break", "week": AcademicWeek|None,
    "entry": SchemeEntry|None}. Break weeks (half-term, holiday, exams,
    closing) always appear at their calendar position so the printed scheme
    lines up with the uploaded calendar; lesson rows carry the entry for that
    week. Schemes without a calendar fall back to a plain entry list.
    """
    weeks = list(scheme.calendar.weeks.all()) if scheme.calendar_id else []
    entries = list(scheme.entries.select_related("week").order_by("sequence"))
    if not weeks:
        return [
            {"kind": "lesson", "week": entry.week, "entry": entry}
            for entry in entries
        ]
    entry_by_week = {entry.week_id: entry for entry in entries if entry.week_id}
    rows = []
    for week in weeks:
        entry = entry_by_week.get(week.pk)
        if week.is_break:
            rows.append({"kind": "break", "week": week, "entry": None})
        elif entry is not None:
            rows.append({"kind": "lesson", "week": week, "entry": entry})
    used = {row["entry"].pk for row in rows if row["entry"]}
    for entry in entries:  # entries not bound to this calendar (safety net)
        if entry.pk not in used:
            rows.append({"kind": "lesson", "week": entry.week, "entry": entry})
    return rows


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


def scheme_docx(scheme, tsc_number=""):
    """Official KICD scheme-of-work layout (landscape).

    Header: NAME / TSC NO. / SCHOOL box, then the
    SCHOOL | GRADE | LEARNING AREA | TERM | YEAR strip, then the
    10-column scheme grid matching the printed template.
    """
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.shared import Pt

    document = Document()
    section = document.sections[0]
    section.orient_landscape = True
    section.page_width, section.page_height = section.page_height, section.page_width

    document.add_paragraph(
        f"{scheme.subject.name.upper()} SCHEME OF WORK "
        f"{scheme.grade.name.upper()} {scheme.term.name.upper()}",
        style="Title",
    )

    head = document.add_table(rows=3, cols=2)
    head.style = "Table Grid"
    head.alignment = WD_TABLE_ALIGNMENT.CENTER
    rows = (
        ("NAME", scheme.teacher.get_full_name() if scheme.teacher else ""),
        ("TSC NO.", tsc_number or ""),
        ("SCHOOL", scheme.school.name if scheme.school else "All schools"),
    )
    for row, (label, value) in zip(head.rows, rows):
        row.cells[0].text = label
        if row.cells[0].paragraphs[0].runs:
            row.cells[0].paragraphs[0].runs[0].bold = True
        row.cells[1].text = value or ""

    document.add_paragraph()

    info = document.add_table(rows=2, cols=5)
    info.style = "Table Grid"
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    for cell, label in zip(info.rows[0].cells,
                           ("SCHOOL", "GRADE", "LEARNING AREA", "TERM", "YEAR")):
        cell.text = label
        if cell.paragraphs[0].runs:
            cell.paragraphs[0].runs[0].bold = True
    for cell, value in zip(info.rows[1].cells, (
        scheme.school.name if scheme.school else "All schools", scheme.grade.name, scheme.subject.name,
        scheme.term.name, scheme.academic_year.name,
    )):
        cell.text = value

    document.add_paragraph()

    grid = document.add_table(rows=1, cols=10)
    grid.style = "Table Grid"
    headers = (
        "Wk", "LSN", "Strand", "Sub-strand",
        "Specific Learning Outcomes", "Key Inquiry Question(s)",
        "Learning Experiences", "Learning Resources",
        "Assessment Methods", "Refl",
    )
    for cell, label in zip(grid.rows[0].cells, headers):
        cell.text = label
        if cell.paragraphs[0].runs:
            cell.paragraphs[0].runs[0].bold = True
            cell.paragraphs[0].runs[0].font.size = Pt(8)

    last_week = None
    for row_data in scheme_rows(scheme):
        if row_data["kind"] == "break":
            week = row_data["week"]
            cells = grid.add_row().cells
            merged = cells[0]
            for other in cells[1:]:
                merged = merged.merge(other)
            merged.text = (
                f"{week.break_title} · Week {week.number} · "
                f"{week.start_date.strftime('%d %b %Y')} – "
                f"{week.end_date.strftime('%d %b %Y')}"
            )
            for paragraph in merged.paragraphs:
                for run in paragraph.runs:
                    run.font.bold = True
                    run.font.size = Pt(8)
            continue
        week = row_data["week"]
        entry = row_data["entry"]
        week_no = week.number if week else entry.sequence
        wk = str(week_no) if week_no != last_week else ""
        last_week = week_no
        resources = entry.resources or ""
        if entry.reference and entry.reference not in resources:
            resources = (resources + "\n" + entry.reference).strip()
        values = (
            wk, str(entry.sequence), entry.strand, entry.sub_strand,
            "By the end of the lesson the learner should be able to:\n"
            + (entry.learning_outcomes or ""),
            entry.key_inquiry, entry.activities, resources,
            entry.assessment, entry.reflection,
        )
        row = grid.add_row()
        for cell, value in zip(row.cells, values):
            cell.text = value or ""
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(8)

    output = io.BytesIO()
    document.save(output)
    output.seek(0)
    return output


def lesson_docx(lesson, tsc_number=""):
    """Lesson plan as a Word document, styled like the scheme export.

    Header: NAME / TSC NO. / SCHOOL, then the school/class/subject/date
    strip, the curriculum reference (when the lesson hangs off a scheme
    entry), then every lesson-plan section.
    """
    from docx.enum.table import WD_TABLE_ALIGNMENT

    document = Document()
    document.add_paragraph(
        f"{lesson.subject.name.upper()} LESSON PLAN · {lesson.school_class.name.upper()}",
        style="Title",
    )

    head = document.add_table(rows=3, cols=2)
    head.style = "Table Grid"
    head.alignment = WD_TABLE_ALIGNMENT.CENTER
    head_rows = (
        ("NAME", lesson.teacher.get_full_name() if lesson.teacher else ""),
        ("TSC NO.", tsc_number or ""),
        ("SCHOOL", lesson.school.name if lesson.school else ""),
    )
    for row, (label, value) in zip(head.rows, head_rows):
        row.cells[0].text = label
        if row.cells[0].paragraphs[0].runs:
            row.cells[0].paragraphs[0].runs[0].bold = True
        row.cells[1].text = value or ""

    document.add_paragraph()

    info = document.add_table(rows=2, cols=5)
    info.style = "Table Grid"
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    for cell, label in zip(
        info.rows[0].cells, ("SCHOOL", "CLASS", "SUBJECT", "DATE", "STATUS")
    ):
        cell.text = label
        if cell.paragraphs[0].runs:
            cell.paragraphs[0].runs[0].bold = True
    for cell, value in zip(info.rows[1].cells, (
        lesson.school.name, lesson.school_class.name, lesson.subject.name,
        lesson.lesson_date.strftime("%d %b %Y"), lesson.get_status_display(),
    )):
        cell.text = value

    document.add_paragraph()

    entry = lesson.scheme_entry
    if entry is not None:
        ref = document.add_table(rows=2, cols=3)
        ref.style = "Table Grid"
        ref.alignment = WD_TABLE_ALIGNMENT.CENTER
        for cell, label in zip(ref.rows[0].cells, ("Strand", "Sub-strand", "Learning outcomes")):
            cell.text = label
            if cell.paragraphs[0].runs:
                cell.paragraphs[0].runs[0].bold = True
        ref.rows[1].cells[0].text = entry.strand or ""
        ref.rows[1].cells[1].text = entry.sub_strand or ""
        ref.rows[1].cells[2].text = entry.learning_outcomes or ""
        document.add_paragraph()

    sections = (
        ("Lesson title", lesson.title),
        ("Lesson objectives", lesson.objectives),
        ("Introduction / prior learning", lesson.introduction),
        ("Teacher activities", lesson.teacher_activities),
        ("Learner activities", lesson.learner_activities),
        ("Differentiated learning", lesson.differentiated_learning),
        ("Teaching and learning resources", lesson.resources),
        ("Assessment for learning", lesson.assessment),
        ("Homework", lesson.homework),
        ("Remedial activities", lesson.remedial_activities),
        ("Extension / enrichment", lesson.extension_activities),
        ("Safety considerations", lesson.safety_considerations),
        ("Teacher reflection / follow-up", lesson.reflection),
    )
    for heading, body in sections:
        para = document.add_paragraph()
        run = para.add_run(f"{heading}:")
        run.bold = True
        para.add_run(f" {(body or '—').strip()}")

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


def parse_resource_document(resource):
    """Extract and chunk an uploaded textbook/guide into ResourceChunks.

    The parsing is deliberately light (headings + blocks, like the curriculum
    parser) so it works offline without AI; embeddings are added when a key
    is configured. Reprocessing is idempotent (unchanged blocks keep their
    row and embeddings), and a textless (scanned) PDF fails with a clear
    diagnostic instead of silently producing zero chunks.
    """
    resource.status = "processing"
    resource.processing_error = ""
    resource.save(update_fields=["status", "processing_error", "updated_at"])
    try:
        with transaction.atomic():
            resource.file.open("rb")
            reader = PdfReader(resource.file)
            pages = []
            parsed = []  # (chunk_type, title, content, page_number, order)
            order = 0
            for page_number, page in enumerate(reader.pages, start=1):
                text = (page.extract_text() or "").strip()
                pages.append(text)
                blocks = [
                    block.strip()
                    for block in re.split(r"\n\s*\n|(?=\n[A-Z0-9][A-Z0-9 \-/.]{3,}\n)", text)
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
                    parsed.append((chunk_type, title, content, page_number, order))
                    order += 1
            extracted_text = "\n\n".join(pages)
            if not extracted_text:
                raise ValueError(
                    "No text could be extracted from this PDF. It is probably "
                    "a scanned or image-only document — OCR is not enabled on "
                    "this server, so please upload a text-based PDF."
                )
            existing_by_signature = {}
            for chunk in resource.chunks.all():
                signature = _content_signature(
                    chunk.chunk_type, chunk.title, chunk.content
                )
                existing_by_signature.setdefault(signature, []).append(chunk)
            keep_ids = []
            created = []
            for chunk_type, title, content, page_number, block_order in parsed:
                signature = _content_signature(chunk_type, title, content)
                candidates = existing_by_signature.get(signature)
                if candidates:
                    chunk = candidates.pop(0)
                    keep_ids.append(chunk.pk)
                    if (chunk.page_number != page_number
                            or chunk.order != block_order):
                        chunk.page_number = page_number
                        chunk.order = block_order
                        chunk.save(update_fields=["page_number", "order"])
                    continue
                created.append(
                    ResourceChunk(
                        resource=resource,
                        chunk_type=chunk_type,
                        title=title,
                        content=content,
                        page_number=page_number,
                        order=block_order,
                    )
                )
            if keep_ids:
                resource.chunks.exclude(pk__in=keep_ids).delete()
            else:
                resource.chunks.all().delete()
            if created:
                ResourceChunk.objects.bulk_create(created)
                ai.embed_chunks(created)
            resource.page_count = len(reader.pages)
            resource.extracted_text = extracted_text
            resource.status = "ready"
            resource.save(
                update_fields=[
                    "page_count", "extracted_text", "status",
                    "processing_error", "updated_at",
                ]
            )
    except Exception as exc:
        # Saved after the atomic block has rolled back the partial parse, so
        # the diagnostic survives (the old in-transaction save was lost).
        resource.status = "failed"
        resource.processing_error = str(exc)[:2000]
        resource.save(update_fields=["status", "processing_error", "updated_at"])
        raise
    finally:
        resource.file.close()
    return resource


def retrieve_resource_chunks(grade, subject_name, limit=30):
    """Approved-resource retrieval feeding scheme/lesson generation.

    Delegates to the modular retrieval layer — approved, ready resources
    only, with hybrid ranking and deterministic keyword fallback.
    """
    from . import retrieval

    chunks = list(
        ResourceChunk.objects.filter(
            resource__status="ready",
            resource__is_approved=True,
            resource__grade=grade,
            resource__learning_area__name__iexact=subject_name,
        ).select_related("resource", "resource__learning_area")[:800]
    )
    if not chunks:
        return []
    ranked, _mode = retrieval.rank_sections(
        chunks,
        keyword_query=subject_name,
        semantic_query=f"{subject_name} {grade.name}",
        limit=len(chunks),
        order_getter=lambda chunk: chunk.order,
        text_getter=retrieval._chunk_text,
    )
    # Round-robin across books so a single large textbook cannot crowd every
    # other approved resource for the same class and subject out of planning.
    by_resource = {}
    for chunk in ranked:
        by_resource.setdefault(chunk.resource_id, []).append(chunk)
    selected = []
    while len(selected) < limit and by_resource:
        for resource_id in list(by_resource):
            queue = by_resource[resource_id]
            if not queue:
                by_resource.pop(resource_id)
                continue
            selected.append(queue.pop(0))
            if len(selected) >= limit:
                break
    return selected


def regenerate_scheme_entry(entry, user=None):
    """Rebuild a single scheme row from approved curriculum content without
    touching the rest of the scheme (targeted regeneration)."""
    scheme = entry.scheme
    sections = retrieve_sections(
        scheme.grade, scheme.subject.name, limit=40, school=scheme.school
    )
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



# =========================================================
# MANUAL "TERMS DATE" CALENDAR (Control Tower table entry)
# =========================================================

def format_date_long(value):
    """'5th January 2026' — the printed style of the official table."""
    if not value:
        return "\u2014"
    day = value.day
    suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day, "th")
    return f"{day}{suffix} {value.strftime('%B %Y')}"


def detect_draft_kind(label):
    """Infer a row type from its label; None when it cannot be recognised."""
    lowered = (label or "").lower()
    if "half" in lowered:
        return "half_term"
    if any(key in lowered for key in ("holiday", "vacation", "break of")):
        return "holiday"
    if any(
        key in lowered
        for key in ("kpsea", "klea", "kjsea", "kplea", "kjsa", "kcse", "exam")
    ):
        return "exam"
    if "term" in lowered:
        return "term"
    return None


@transaction.atomic
def academic_year_for_calendar_year(year, school=None):
    """AcademicYear for a TERMS DATE calendar year.

    Years are school-scoped, so reuse an existing record with that name (the
    school's own first, then any school's — every school in the system runs
    the same calendar year) and only create one when none exists anywhere.
    """
    name = str(year)
    if school is not None:
        year_obj, _ = AcademicYear.objects.get_or_create(school=school, name=name)
        return year_obj
    found = (
        AcademicYear.objects.filter(name=name)
        .order_by("-is_current", "school_id")
        .first()
    )
    if found:
        return found
    fallback = School.objects.order_by("pk").first()
    if fallback is None:
        return None
    return AcademicYear.objects.get_or_create(school=fallback, name=name)[0]


def build_draft_calendar(draft):
    """Create/update the ONE calendar for a manually entered TERMS DATE
    table, counting academic weeks from those dates.

    The whole table becomes a single calendar spanning the first term
    opening to the last term closing, named after the table — so every
    school plans on the same calendar instead of juggling one calendar per
    term. Term rows are the teaching windows; half-term, holiday and exam
    rows (and any unlabelled gap between terms) mark non-instructional
    weeks so schemes render breaks at the right position.

    The calendar is published immediately so schemes can be generated from
    it straight away. Returns (calendars, rows_outside_the_calendar).
    """
    all_rows = list(draft.rows.all())
    if not all_rows:
        raise ValueError("Add at least one row before building the calendar.")
    for row in all_rows:
        if bool(row.opening) != bool(row.closing):
            raise ValueError(
                f"{row.label}: enter BOTH opening and closing dates "
                "(or leave both empty to skip this row)."
            )
        if row.opening and row.closing and row.closing < row.opening:
            raise ValueError(
                f"{row.label}: the closing date cannot be before the opening date."
            )
    # Rows with no dates yet are simply not part of this build.
    rows = [row for row in all_rows if row.opening and row.closing]
    if not rows:
        raise ValueError("Enter dates on at least one row before building.")
    term_rows = [row for row in rows if row.kind == "term"]
    if not term_rows:
        raise ValueError(
            "Enter dates on at least one Term row (e.g. 'Term I')."
        )

    # ONE calendar for the whole table: it spans the first term opening to
    # the last term closing and carries the table's name, so the calendar
    # built here is THE calendar used across Curriculum Intelligence.
    span_start = min(row.opening for row in term_rows)
    span_end = max(row.closing for row in term_rows)

    calendar = next(
        (row.calendar for row in all_rows if row.calendar_id is not None), None
    )
    if calendar is None:
        calendar = AcademicCalendar.objects.create(
            school=draft.school,
            title=draft.display_title,
            academic_year=academic_year_for_calendar_year(
                draft.year, draft.school
            ),
            start_date=span_start,
            end_date=span_end,
            status="published",
            uploaded_by=draft.created_by,
        )
        generate_calendar_weeks(calendar)
    else:
        dates_changed = (
            calendar.start_date != span_start or calendar.end_date != span_end
        )
        if dates_changed and SchemeEntry.objects.filter(
            week__calendar=calendar
        ).exists():
            raise ValueError(
                f"{calendar.title} already has scheme entries planned against "
                "its weeks, so its dates cannot be rebuilt. Archive that "
                "calendar or adjust only rows that need no date change."
            )
        calendar.title = draft.display_title
        calendar.start_date = span_start
        calendar.end_date = span_end
        calendar.status = "published"
        update_fields = ["title", "start_date", "end_date", "status"]
        if calendar.academic_year_id is None:
            calendar.academic_year = academic_year_for_calendar_year(
                draft.year, draft.school
            )
            update_fields.append("academic_year")
        calendar.save(update_fields=update_fields)
        if dates_changed or not calendar.weeks.exists():
            generate_calendar_weeks(calendar)
    # Every row of the table belongs to this one calendar.
    draft.rows.update(calendar=calendar)

    weeks = list(calendar.weeks.order_by("number"))

    def overlapping(row):
        return [
            week for week in weeks
            if week.start_date <= row.closing and week.end_date >= row.opening
        ]

    # The week holding each term's closing date becomes the closing week.
    for row in term_rows:
        closing_week = next(
            (week for week in weeks
             if week.start_date <= row.closing and week.end_date >= row.closing),
            None,
        )
        if closing_week is not None and not closing_week.break_kind:
            closing_week.break_kind = "closing"
            closing_week.is_instructional = False
            closing_week.label = f"Week {closing_week.number} (closing)"
            closing_week.save(
                update_fields=["break_kind", "is_instructional", "label"]
            )

    # Break rows (half-term / holiday / exams) mark every week they overlap.
    break_kind_map = {
        "half_term": "half_term",
        "holiday": "holiday",
        "exam": "examination",
    }
    unmatched = []
    for row in rows:
        if row.kind == "term":
            continue
        hit = False
        for week in overlapping(row):
            break_kind = break_kind_map[row.kind]
            if break_kind == "half_term":
                week.half_term = True
            elif break_kind == "examination":
                week.is_examination = True
            week.break_kind = break_kind
            week.is_instructional = False
            week.label = f"Week {week.number} ({row.label})"
            week.save(update_fields=[
                "half_term", "is_examination", "break_kind",
                "is_instructional", "label",
            ])
            hit = True
        if not hit:
            unmatched.append(row.label)

    # Weeks inside the calendar but outside every term row are gaps between
    # terms: never teaching weeks, so planning never schedules into them.
    term_week_pks = {
        week.pk for row in term_rows for week in overlapping(row)
    }
    for week in weeks:
        if week.pk in term_week_pks or week.break_kind:
            continue
        week.break_kind = "holiday"
        week.is_instructional = False
        week.label = f"Week {week.number} (between terms)"
        week.save(update_fields=["break_kind", "is_instructional", "label"])

    draft.built_at = timezone.now()
    draft.save(update_fields=["built_at", "updated_at"])
    return [calendar], unmatched


def calendar_docx(draft):
    """The TERMS DATE table as a Word document (same layout as the PDF)."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt as DocxPt

    document = Document()
    title = document.add_paragraph(draft.display_title)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in title.runs:
        run.bold = True
        run.font.size = DocxPt(14)

    table = document.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    for cell, label in zip(table.rows[0].cells, ("", "OPENING", "CLOSING", "DURATION")):
        cell.text = label
        if cell.paragraphs[0].runs:
            cell.paragraphs[0].runs[0].bold = True

    for row in draft.rows.all():
        values = (
            row.label,
            format_date_long(row.opening),
            format_date_long(row.closing),
            row.duration,
        )
        for cell, value in zip(table.add_row().cells, values):
            cell.text = value

    output = io.BytesIO()
    document.save(output)
    output.seek(0)
    return output
