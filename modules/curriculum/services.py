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


PAGE_NUMBER_RE = re.compile(r"^\s*\d+\s*[|l]\s*P\s*a\s*g\s*e\b", re.I)
PAGE_FOOTER_RE = re.compile(
    r"r\s*e\s*-\s*i\s*n\s*v\s*e\s*n\s*t\s*i\s*n\s*g\s*c\s*b\s*c", re.I
)
PAGE_NUMBER_ONLY_RE = re.compile(r"^\s*[-\u2013\u2014]?\s*\d{1,3}\s*[-\u2013\u2014]?\s*$")
LETTERED_HEADING_RE = re.compile(r"^\(?[a-z][.)]\s+\S")
LETTER_CAPTURE_RE = re.compile(r"^\s*\(?([a-z])[.)]\s+\S")
ROMAN_ITEM_RE = re.compile(r"^\((?:i|ii|iii|iv|v|vi|vii|viii|ix|x)+\)\s", re.I)
NUMBERED_HEADING_RE = re.compile(r"^\d+(\.\d+)+\s+\S")
STRAND_HEADING_RE = re.compile(r"^strand\b", re.I)
# "STRAND ONE", "THEME 2", "UNIT THREE" are booklet labels, not names: the
# real topics are the lettered headings underneath them. A heading that adds
# words after the label ("STRAND ONE: FOOD NUTRIENTS") does carry a name.
GENERIC_LABEL_RE = re.compile(
    r"^(?:strand|theme|unit|section|part|block)\s*"
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s*[:.\-\u2013\u2014]?\s*$",
    re.I,
)


def _is_running_header(line):
    """Page numbers and printed footers carry no curriculum content."""
    text = (line or "").strip()
    if not text:
        return True
    if PAGE_NUMBER_RE.match(text) or PAGE_FOOTER_RE.search(text):
        return True
    return bool(PAGE_NUMBER_ONLY_RE.match(text))


def _normalise_line(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def _looks_like_heading(text, limit=90, max_words=12, allow_lowercase=False):
    """Short, unpunctuated lines are the only heading candidates.

    A wrapped prose line can also be short and punctuation-free, so a line
    that contains a sentence break or starts with a lower-case word is body
    text, never a heading.
    """
    text = (text or "").strip()
    if not text or len(text) > limit:
        return False
    if text.endswith((".", ",", ";", "-", "=")):
        return False
    if ". " in text:
        return False
    if len(text.split()) > max_words:
        return False
    if not allow_lowercase and text.split()[0][:1].islower():
        return False
    return True


def _is_caps_heading(text):
    letters = [character for character in text if character.isalpha()]
    if len(letters) < 5:
        return False
    if not all(character.isupper() for character in letters):
        return False
    return _looks_like_heading(text) and len(text.split()) >= 2


def _list_intro_heading(text, upcoming):
    """True for a line that introduces a roman-numbered (i)/(ii) list."""
    if not _looks_like_heading(text, limit=90, max_words=12):
        return False
    if _is_caps_heading(text):
        return False
    if (
        ROMAN_ITEM_RE.match(text)
        or LETTERED_HEADING_RE.match(text)
        or NUMBERED_HEADING_RE.match(text)
    ):
        return False
    following = (upcoming[0] if upcoming else "").strip()
    return bool(ROMAN_ITEM_RE.match(following))


def _heading_kind(line, upcoming):
    """Heading type of a line, or None when the line is body text.

    Typed curriculum headings (STRAND, SUB-STRAND, LEARNING OUTCOME,
    ACTIVITIES, ASSESSMENT …) are recognised first. Teacher lesson notes use
    their own conventions, so the parser also understands ``STRAND ONE`` /
    ``STRAND 1.0 NUMBERS``, ALL-CAPS topic headings, lettered sub-strands
    (``a. Food Nutrients``) and numbered sub-strands (``1.2 Integers``). An
    ALL-CAPS line followed by lettered sub-strands is a major section; any
    other ALL-CAPS line is a sub-strand/topic.
    """
    text = (line or "").strip()
    if not text:
        return None
    if GENERIC_LABEL_RE.match(text):
        # A bare "STRAND ONE" groups the named topics that follow it; it is
        # never printed in a scheme as if it were a strand name.
        return "container"
    if _looks_like_heading(text):
        typed = _classify_heading(text)
        if typed != "content":
            return typed
    if STRAND_HEADING_RE.match(text):
        return "strand"
    if _is_caps_heading(text):
        # A section title is immediately followed by its lettered topics
        # ("CONSUMER EDUCATION" / "a. Buying goods and services"); a topic
        # heading is followed by prose or numbered points.
        if upcoming and LETTERED_HEADING_RE.match(upcoming[0]):
            return "strand"
        return "sub_strand"
    # "(i) Use of scientific knowledge …" / "(ii) …" are numbered points in
    # a paragraph, not sub-strands.
    if ROMAN_ITEM_RE.match(text):
        return None
    if LETTERED_HEADING_RE.match(text) and _looks_like_heading(
        re.sub(r"^\(?[a-z0-9]+[.)]\s+", "", text), 70, 9
    ):
        return "sub_strand"
    if NUMBERED_HEADING_RE.match(text) and _looks_like_heading(
        re.sub(r"^\d+(\.\d+)+\s+", "", text), 80, 10
    ):
        return "sub_strand"
    # A short, unpunctuated line that introduces a (i)/(ii) list is a
    # sub-heading — notes often print subtopics in sentence case
    # ("Role of Home science in contemporary life").
    if _list_intro_heading(text, upcoming):
        return "sub_strand"
    return None


def _content_flow(page_lines):
    """(line, page_number) flow with running headers/footers removed."""
    total = len(page_lines)
    counts = {}
    for lines in page_lines:
        for line in {_normalise_line(item) for item in lines}:
            counts[line] = counts.get(line, 0) + 1
    threshold = max(3, int(total * 0.5) + 1)
    repeated = {
        line for line, count in counts.items()
        if count >= threshold and len(line) < 120
    }
    flow = []
    for page_number, lines in enumerate(page_lines, start=1):
        for line in lines:
            normalised = _normalise_line(line)
            if _is_running_header(line) or normalised in repeated:
                continue
            flow.append((line, page_number))
    return flow


def _structure_sections(flow):
    """Group the extracted text flow into typed, hierarchical sections.

    Body text is merged under the heading that introduced it, so one
    sub-strand owns all of its notes instead of being shredded into
    page-sized fragments. ``parent`` links express strand -> sub-strand ->
    evidence, which is what lesson-by-lesson generation walks. Cover matter
    before the first strand (document title blocks) is discarded.
    """
    sections = []
    buffer = []
    current = None
    strand_section = None
    sub_section = None
    all_lines = [line for line, _ in flow]
    # A bare "STRAND ONE" label opens a group of named topics; inside it the
    # lettered headings are the strands, in a./b./c. order.
    container_open = False
    expected_letter = "a"

    def flush():
        nonlocal current, buffer
        if current is not None:
            body = "\n".join(buffer).strip()
            current["content"] = body or current["title"]
            sections.append(current)
        current = None
        buffer = []

    for position, (line, page) in enumerate(flow):
        kind = _heading_kind(line, all_lines[position + 1:position + 5])
        lettered = LETTER_CAPTURE_RE.match(line or "")
        if kind == "container":
            flush()
            strand_section = sub_section = None
            container_open = True
            expected_letter = "a"
            continue
        if kind == "sub_strand" and lettered:
            letter = lettered.group(1).lower()
            starts_topic_run = (
                container_open
                and (strand_section is None or letter == expected_letter)
            )
            if starts_topic_run:
                kind = "strand"
                expected_letter = chr(ord(letter) + 1)
            elif kind == "strand":
                kind = "sub_strand"
        elif kind == "strand" and not lettered:
            # A named strand ("CONSUMER EDUCATION") closes the bare label.
            container_open = False
        if kind:
            flush()
            parent = None
            if kind == "sub_strand":
                parent = strand_section
            elif kind != "strand":
                parent = sub_section or strand_section
            current = {
                "type": kind, "title": line[:300], "page": page,
                "parent_ref": parent,
            }
            if kind == "strand":
                strand_section, sub_section = current, None
            elif kind == "sub_strand":
                sub_section = current
        elif current is None:
            current = {
                "type": _classify_heading(line), "title": line[:300],
                "page": page, "parent_ref": None,
            }
        else:
            buffer.append(line)
    flush()

    first_strand = next(
        (index for index, item in enumerate(sections) if item["type"] == "strand"),
        None,
    )
    if first_strand:
        for index, item in enumerate(sections):
            if index < first_strand and item["type"] in {"content", "sub_strand"}:
                item["dropped"] = True
        sections = [item for item in sections if not item.get("dropped")]
    # A cover block ("HOME SCIENCE / LESSON NOTES") can look like a strand.
    # A real strand owns sub-strands or carries prose; drop a leading empty
    # strand that owns nothing when real strands follow it.
    strands = [item for item in sections if item["type"] == "strand"]
    if len(strands) > 1:
        candidate = strands[0]
        owns_sections = any(
            item.get("parent_ref") is candidate for item in sections
        )
        has_prose = any(
            len(line) > 60 for line in (candidate["title"] + "\n" + candidate["content"]).splitlines()
        )
        if not owns_sections and not has_prose:
            candidate["dropped"] = True
            sections = [item for item in sections if item is not candidate]
    for index, item in enumerate(sections):
        item["key"] = index
    for item in sections:
        parent = item.get("parent_ref")
        item["parent"] = (
            parent["key"] if parent is not None and not parent.get("dropped")
            else None
        )
    return sections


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
            page_texts = []
            page_lines = []
            for page in reader.pages:
                text = (page.extract_text() or "").strip()
                page_texts.append(text)
                page_lines.append(
                    [line.strip() for line in text.splitlines() if line.strip()]
                )
            extracted_text = "\n\n".join(page_texts)
            # Heading-aware structuring: teacher notes (STRAND ONE / a. Food
            # Nutrients / CONSERVATION OF NUTRIENTS …) and KICD designs both
            # produce clean typed sections instead of page-sized fragments.
            parsed = _structure_sections(_content_flow(page_lines))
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
            resolved = {}  # parsed key -> saved section, for parent links
            for block_order, item in enumerate(parsed):
                section_type = item["type"]
                title = item["title"]
                content = item["content"]
                page_number = item["page"]
                parent = resolved.get(item["parent"])
                signature = _content_signature(section_type, title, content)
                candidates = existing_by_signature.get(signature)
                if candidates:
                    section = candidates.pop(0)
                    keep_ids.append(section.pk)
                    update_fields = []
                    if (section.page_number != page_number
                            or section.order != block_order):
                        section.page_number = page_number
                        section.order = block_order
                        update_fields += ["page_number", "order"]
                    if section.parent_id != (parent.pk if parent else None):
                        section.parent = parent
                        update_fields.append("parent")
                    if update_fields:
                        section.save(update_fields=update_fields)
                    resolved[item["key"]] = section
                    continue
                section = CurriculumSection(
                    document=document,
                    section_type=section_type,
                    title=title,
                    content=content,
                    page_number=page_number,
                    order=block_order,
                    parent=parent,
                    # Extraction provenance: which extractor produced this
                    # block and when, for the review queue and audits.
                    metadata={
                        "extractor": "pypdf-heading-v1",
                        "extracted_at": extracted_at,
                    },
                )
                section.save()
                keep_ids.append(section.pk)
                created.append(section)
                resolved[item["key"]] = section
            if keep_ids:
                document.sections.exclude(pk__in=keep_ids).delete()
            else:
                document.sections.all().delete()
            if created:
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


def scheme_slots(scheme):
    """Ordered teaching slots calculated from the calendar and lesson counts.

    Break weeks and override counts of zero produce no lesson slots. Each slot
    carries its week and its 1-based LSN inside that week. The list is the
    single source of truth for generation, previews and safe regeneration.
    """
    weeks = list(
        scheme.calendar.weeks.order_by("number")
        if scheme.calendar_id else AcademicWeek.objects.none()
    )
    slots = []
    for week in weeks:
        if week.is_break:
            continue
        for lesson_sequence in range(1, scheme.lesson_count_for_week(week.number) + 1):
            slots.append({
                "week": week,
                "lesson_sequence": lesson_sequence,
                "index": len(slots),
            })
    return slots


def _slot_key(week_number, lesson_sequence):
    return (int(week_number), int(lesson_sequence))


def _plan_key(lesson):
    return _slot_key(lesson["week_number"], lesson["lesson_sequence"])


SUBJECT_VERBS = {
    "mathematics": ("perform", "work out", "apply"),
    "science": ("identify", "explain", "demonstrate"),
    "language": ("identify", "use", "apply"),
    "social": ("identify", "explain", "apply"),
    "technical": ("identify", "demonstrate", "apply"),
    "default": ("identify", "explain", "apply"),
}

PRACTICAL_SUBJECT_KEYS = (
    "home", "science", "agricultur", "biology", "chemistry", "physics",
    "technical", "health", "practical",
)


def _subject_family(name):
    """Broad learning-area family used to phrase outcomes and activities."""
    lowered = (name or "").lower()
    if any(key in lowered for key in ("math", "algebra", "geometry")):
        return "mathematics"
    if any(
        key in lowered
        for key in ("english", "kiswahili", "language", "literacy", "fasihi", "insha")
    ):
        return "language"
    if any(key in lowered for key in PRACTICAL_SUBJECT_KEYS):
        return "science"
    if any(
        key in lowered
        for key in ("social", "history", "geography", "civic", "cre", "ire", "hre")
    ):
        return "social"
    if any(key in lowered for key in ("business", "computer", "ict")):
        return "technical"
    return "default"


def _lower_first(text):
    """Lower-case a topic for use inside a sentence without mangling names."""
    text = (text or "").strip()
    if not text:
        return ""
    words = text.split()
    if text.isupper() or all(
        word[:1].isupper() or not word[:1].isalpha() for word in words
    ):
        return text.lower()
    return text[0].lower() + text[1:]


def _clean_topic(title):
    """'a. Food Nutrients' -> 'Food Nutrients' (printed topic name)."""
    text = _normalise_line(title or "")
    text = re.sub(r"^\(?[a-z0-9]+[.)]\s+", "", text)
    text = re.sub(
        r"^(?:strand|theme|unit|section|part|block)\s*"
        r"(?:one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s*[:.\-\u2013\u2014]\s*",
        "",
        text,
        flags=re.I,
    )
    return text.strip()


ACRONYMS = ("CBC", "KICD", "ICT", "TSC", "HIV", "AIDS", "STEM")


def _sentence_case(text):
    """Printed topic name in normal reading case.

    Notes print most subtopics in CAPITALS ("CONSERVATION OF NUTRIENTS …");
    a scheme reads them as "Conservation of nutrients …". Only the case
    changes — never the words.
    """
    text = _normalise_line(text or "")
    if not text:
        return ""
    letters = [character for character in text if character.isalpha()]
    if not letters or not all(character.isupper() for character in letters):
        return text
    lowered = text.lower()
    for acronym in ACRONYMS:
        lowered = re.sub(rf"\b{acronym.lower()}\b", acronym, lowered)
    return lowered[:1].upper() + lowered[1:]


def _lesson_stage(lesson_sequence):
    """1 introduce -> 2 develop -> 3 apply -> 4 assess, repeated."""
    try:
        return ((int(lesson_sequence or 1) - 1) % 4) + 1
    except (TypeError, ValueError):
        return 1


def _derive_outcomes(topic, subject_name, stage):
    """Measurable outcomes for a lesson whose source has no outcome rows.

    Only the approved topic name is used, so nothing about the curriculum is
    invented; the verbs follow the learning area and the lesson's position
    (introduce / develop / apply / assess).
    """
    verbs = SUBJECT_VERBS[_subject_family(subject_name)]
    focus = _lower_first(topic) or "the lesson content"
    first, second = {
        1: (verbs[0], verbs[1]),
        2: (verbs[1], verbs[2]),
        3: (verbs[2], verbs[1]),
        4: (verbs[2], verbs[0]),
    }[stage]
    return (
        "By the end of the lesson, the learner should be able to:\n"
        f"1. {first} {focus} in different situations,\n"
        f"2. {second} {focus} in real-life situations,\n"
        f"3. appreciate the importance of {focus} in day-to-day life."
    )


def _derive_activities(topic, body, subject_name, stage):
    """Learner experiences that move the lesson from talk to application."""
    focus = _lower_first(topic) or "the lesson content"
    practical = _subject_family(subject_name) in {"science", "technical"}
    has_procedure = bool(
        re.search(r"(^|\n)\s*(\d+[.)]|step\s*\d|[-\u2022]\s)", body or "")
    )
    actions = []
    if has_procedure:
        actions.append(
            f"follow the procedure for {focus} set out in the approved notes"
        )
    if stage == 1:
        actions += [
            f"discuss {focus} in pairs and record the key points",
            f"identify examples of {focus} from the local environment",
        ]
    elif stage == 2:
        actions += [
            f"explain {focus} to peers using the notes, charts and realia",
            f"practise {focus} in small groups while the teacher guides",
        ]
    elif stage == 3:
        actions += [
            f"carry out a guided activity on {focus} and record the results",
            f"apply {focus} to a task set by the teacher",
        ]
    else:
        actions += [
            f"complete an assessment task on {focus}",
            "discuss the answers in groups and correct misconceptions",
        ]
    if practical and stage in (2, 3):
        actions.append("handle the materials safely and clean up after the activity")
    lines = [f"- {action}," for action in actions[:-1]] + [f"- {actions[-1]}."]
    return "The learner is guided to:\n" + "\n".join(lines)


def _derive_inquiry(topic, body):
    """Prefer real questions from the approved notes; else ask about the topic."""
    questions = []
    for match in re.findall(r"[^.?!\n]{5,160}\?", body or ""):
        question = re.sub(r"^[\s\-\u2013\u2014\u2022\u25a0\u25aa\u25e6*\u2023]+", "", match)
        question = question.strip()
        if len(question.split()) < 3 or question in questions:
            continue
        questions.append(question)
        if len(questions) == 2:
            break
    if questions:
        return "\n".join(
            f"{index}. {question}" for index, question in enumerate(questions, 1)
        )
    focus = _lower_first(topic) or "the lesson content"
    return f"How do we apply {focus} in day-to-day life?"


def _default_assessment(subject_name):
    methods = ["Oral questions", "class activities", "written exercise", "homework"]
    if _subject_family(subject_name) in {"science", "technical"}:
        methods.insert(2, "practical assessment")
    return ", ".join(methods) + "."


def _topic_sections(sections):
    """Teaching topics in the curriculum document's own order.

    Sub-strands are the lesson topics. A strand that owns no sub-strand still
    teaches as one lesson of its own (otherwise its content would silently
    vanish from the scheme). Documents with neither fall back to their
    untyped notes. The document order — never retrieval relevance — decides
    the teaching sequence.
    """
    sub_strands = [s for s in sections if s.section_type == "sub_strand"]
    if sub_strands:
        parents = {s.parent_id for s in sub_strands if s.parent_id}
        topics = sub_strands + [
            s for s in sections
            if s.section_type == "strand" and s.pk not in parents
        ]
        return sorted(
            topics, key=lambda s: (s.document_id, s.order, s.pk)
        )
    topics = []
    for section_types in (("strand",), ("notes", "content")):
        topics = [
            section for section in sections if section.section_type in section_types
        ]
        if topics:
            break
    if not topics:
        topics = list(sections)
    return sorted(
        topics, key=lambda section: (section.document_id, section.order, section.pk)
    )


def _topic_bank(related, key, topic):
    return "\n".join(
        section.content for section in related
        if section.section_type == key and section.pk != topic.pk
    ).strip()


def _global_bank(typed, key, limit=2):
    return "\n".join(
        section.content for section in typed.get(key, [])[:limit]
    ).strip()


def _lesson_row(scheme, slot, topic, related, typed, citation):
    """One scheme-of-work lesson built from one approved topic."""
    subject_name = scheme.subject.name if scheme.subject_id else ""
    stage = _lesson_stage(slot.get("lesson_sequence", 1))
    title = _clean_topic(topic.title) if topic is not None else subject_name
    body = ""
    if topic is not None and (topic.content or "").strip() != (topic.title or "").strip():
        body = topic.content or ""

    strand_section = next(
        (section for section in related if section.section_type == "strand"), None
    )
    if strand_section is None and topic is not None and topic.section_type == "strand":
        strand_section = topic
    strand_title = _clean_topic(strand_section.title) if strand_section else ""
    if not strand_title or GENERIC_LABEL_RE.match(strand_title):
        strand_title = title or subject_name
    # Strand = topic, sub-strand = the subtopic under it. Strands print in
    # capitals like the printed scheme; subtopics read in normal case.
    strand_title = strand_title.upper()
    sub_strand_title = _sentence_case(title) or strand_title

    outcomes = _topic_bank(related, "outcome", topic) or _global_bank(typed, "outcome")
    if not outcomes:
        outcomes = _derive_outcomes(title, subject_name, stage)
    inquiry = _topic_bank(related, "inquiry", topic) or _global_bank(typed, "inquiry")
    if not inquiry:
        inquiry = _derive_inquiry(title, body)
    activities = (
        _topic_bank(related, "activity", topic) or _global_bank(typed, "activity")
    )
    if not activities:
        activities = _derive_activities(title, body, subject_name, stage)
    resources = _topic_bank(related, "resource", topic) or _global_bank(typed, "resource")
    assessment = (
        _topic_bank(related, "assessment", topic) or _global_bank(typed, "assessment")
    )
    if not assessment:
        assessment = _default_assessment(subject_name)

    used_sections = [section for section in related if section is not None]
    for key in (
        "outcome", "inquiry", "activity", "resource", "assessment",
        "competency", "value", "pci",
    ):
        if not any(section.section_type == key for section in used_sections):
            bank = typed.get(key) or []
            if bank:
                used_sections.append(bank[0])
    source_ids = list(dict.fromkeys(section.pk for section in used_sections))
    week = slot.get("week")
    return {
        "week_number": week.number if week is not None else 0,
        "lesson_sequence": slot["lesson_sequence"],
        "strand": strand_title,
        "sub_strand": sub_strand_title,
        "learning_outcomes": outcomes,
        "key_inquiry": inquiry,
        "activities": activities,
        "resources": resources,
        "reference": citation,
        "assessment": assessment,
        "reflection": "",
        "competencies": (
            _topic_bank(related, "competency", topic)
            or _global_bank(typed, "competency")
        ),
        "values": _topic_bank(related, "value", topic) or _global_bank(typed, "value"),
        "pcis": _topic_bank(related, "pci", topic) or _global_bank(typed, "pci"),
        "source_section_ids": source_ids,
    }


def _topics_for_slots(topics, count):
    """Assign a topic to every teaching slot, in document order.

    A topic that needs more than one lesson is taught in consecutive lessons
    (as printed schemes do — two lessons on the same sub-strand), never
    repeated weeks later out of sequence, and no topic is skipped when the
    calendar has fewer slots than the document has topics.
    """
    total = len(topics)
    if not total or count <= 0:
        return []
    if count <= total:
        return list(topics[:count])
    plan = []
    for index, topic in enumerate(topics):
        start = round(index * count / total)
        end = round((index + 1) * count / total)
        plan.extend([topic] * max(1, end - start))
    while len(plan) > count:
        plan.pop()
    while len(plan) < count:
        plan.append(topics[-1])
    return plan


def _lesson_evidence(scheme, slots):
    """Approved topic + citations behind every teaching slot.

    Topics follow the curriculum document's teaching order, and each slot
    carries one approved book excerpt (round-robin across books) so every
    lesson has a real, traceable citation and no single book dominates.
    """
    sections = retrieve_sections(
        scheme.grade, scheme.subject.name, limit=max(60, len(slots) * 6),
        school=scheme.school,
    )
    if not sections:
        raise ValueError(
            "No approved curriculum content matches this grade and subject. "
            "Upload a curriculum document, approve its sections, then generate."
        )
    chunks = retrieve_resource_chunks(
        scheme.grade, scheme.subject.name, limit=max(120, len(slots) * 4),
    )
    topics = _topic_sections(sections)
    typed = {}
    for section in sections:
        typed.setdefault(section.section_type, []).append(section)
    by_pk = {section.pk: section for section in sections}
    evidence = []
    slot_topics = _topics_for_slots(topics, len(slots))
    for index, slot in enumerate(slots):
        topic = slot_topics[index]
        related = [topic]
        parent = by_pk.get(topic.parent_id) if topic.parent_id else None
        if parent is not None:
            related.append(parent)
        related.extend(
            section for section in sections
            if section.parent_id == topic.pk and section.pk != topic.pk
        )
        slot_chunks = [chunks[index % len(chunks)]] if chunks else []
        evidence.append({
            "slot": slot,
            "topic": topic,
            "sections": related,
            "typed": typed,
            "chunks": slot_chunks,
            "citation": resource_citations(slot_chunks),
        })
    return sections, chunks, evidence


def _fallback_plan(scheme, evidence):
    """Deterministic lesson rows from approved evidence.

    Every teaching slot becomes a complete lesson: the topic comes from the
    approved curriculum, typed outcome/activity/assessment sections are used
    when the document supplies them, and otherwise the lesson is phrased from
    the topic itself. Reflections are always left for the teacher.
    """
    return [
        _lesson_row(
            scheme, item["slot"], item["topic"], item["sections"],
            item["typed"], item["citation"],
        )
        for item in evidence
    ]


def build_scheme_plan(scheme, user=None, week_number=None):
    """Build one validated lesson plan per configured teaching slot.

    AI is attempted first. If it is unavailable or returns an invalid shape,
    the approved-evidence fallback produces the same number of lessons.
    ``week_number`` limits retrieval and generation to that week so a
    single-week regeneration never rebuilds the whole term.
    Nothing is written until ``apply_scheme_plan`` is called.
    """
    slots = scheme_slots(scheme)
    if week_number is not None:
        slots = [
            slot for slot in slots
            if slot["week"].number == int(week_number)
        ]
    if not slots:
        raise ValueError(
            "The selected calendar has no teachable lesson slots. Check the "
            "calendar and the lessons-per-week configuration."
        )
    sections, chunks, evidence = _lesson_evidence(scheme, slots)
    method = "keyword"
    notes = "Deterministic fallback from approved curriculum and resources."
    lessons = None
    if ai.ai_enabled():
        lessons = ai.generate_scheme_with_ai(
            scheme, sections, slots, school=scheme.school, user=user,
            resource_chunks=chunks, slot_evidence=evidence,
        )
        if lessons:
            method = "ai"
            notes = "AI-generated from approved curriculum and textbooks."
    if not lessons:
        lessons = _fallback_plan(scheme, evidence)
    evidence_by_key = {
        _slot_key(item["slot"]["week"].number, item["slot"]["lesson_sequence"]): item
        for item in evidence
    }
    valid_section_ids = {section.pk for section in sections}
    for lesson in lessons:
        item = evidence_by_key[_plan_key(lesson)]
        lesson["reference"] = item["citation"]
        materials = (lesson.get("resources") or "").strip()
        if item["citation"] and item["citation"] not in materials:
            materials = "\n".join(
                part for part in (materials, item["citation"]) if part
            )
        lesson["resources"] = materials
        ids = [
            int(pk) for pk in lesson.get("source_section_ids", [])
            if str(pk).isdigit() and int(pk) in valid_section_ids
        ]
        lesson["source_section_ids"] = ids or [
            section.pk for section in item["sections"]
        ]
        lesson["reflection"] = ""
    return {"lessons": lessons, "method": method, "notes": notes, "slots": slots}


def _entry_is_protected(entry):
    return bool(
        entry.manually_edited
        or (entry.reflection or "").strip()
        or entry.lesson_plans.exists()
    )


def apply_scheme_plan(scheme, plan, *, preserve_protected=True, week_number=None):
    """Write a lesson plan without destroying protected teacher work.

    ``week_number`` limits the operation to one week. Existing unprotected
    rows for a planned slot are updated in place; protected rows are kept.
    Rows that no longer have a slot are deleted only when unprotected.
    """
    lessons = list(plan["lessons"])
    if week_number is not None:
        lessons = [
            lesson for lesson in lessons
            if int(lesson["week_number"]) == int(week_number)
        ]
    existing = list(
        scheme.entries.select_related("week")
        .prefetch_related("lesson_plans")
        .order_by("sequence")
    )
    by_key = {}
    for entry in existing:
        if entry.week_id and entry.lesson_sequence:
            by_key[(entry.week.number, entry.lesson_sequence)] = entry
    max_sequence = max((entry.sequence for entry in existing), default=0)
    created = updated = preserved = deleted = 0
    planned_keys = set()

    def apply_fields(entry, lesson):
        entry.strand = lesson.get("strand", "")
        entry.sub_strand = lesson.get("sub_strand", "")
        entry.learning_outcomes = lesson.get("learning_outcomes", "")
        entry.key_inquiry = lesson.get("key_inquiry", "")
        entry.activities = lesson.get("activities", "")
        entry.resources = lesson.get("resources", "")
        entry.reference = lesson.get("reference", "")
        entry.assessment = lesson.get("assessment", "")
        entry.reflection = lesson.get("reflection", "")
        entry.competencies = lesson.get("competencies", "")
        entry.values = lesson.get("values", "")
        entry.pcis = lesson.get("pcis", "")
        entry.manually_edited = False
        entry.save()
        entry.source_sections.set(lesson.get("source_section_ids", []))

    for lesson in lessons:
        week_no = int(lesson["week_number"])
        lesson_no = int(lesson["lesson_sequence"])
        key = (week_no, lesson_no)
        planned_keys.add(key)
        entry = by_key.get(key)
        if entry is not None and preserve_protected and _entry_is_protected(entry):
            preserved += 1
            continue
        if entry is None:
            week = scheme.calendar.weeks.filter(number=week_no).first()
            max_sequence += 1
            entry = SchemeEntry(
                scheme=scheme, week=week, sequence=max_sequence,
                lesson_sequence=lesson_no,
            )
            apply_fields(entry, lesson)
            created += 1
        else:
            apply_fields(entry, lesson)
            updated += 1

    if week_number is None:
        stale = [
            entry for entry in existing
            if not entry.week_id
            or (entry.week.number, entry.lesson_sequence) not in planned_keys
        ]
    else:
        stale = [
            entry for entry in existing
            if entry.week_id and entry.week.number == int(week_number)
            and (entry.week.number, entry.lesson_sequence) not in planned_keys
        ]
    for entry in stale:
        if preserve_protected and _entry_is_protected(entry):
            preserved += 1
            continue
        entry.delete()
        deleted += 1
    scheme.generation_method = plan["method"]
    scheme.generation_notes = plan["notes"]
    scheme.save(update_fields=[
        "generation_method", "generation_notes", "updated_at",
    ])
    return {
        "created": created, "updated": updated,
        "preserved": preserved, "deleted": deleted,
        "total": scheme.entries.count(),
    }


@transaction.atomic
def generate_scheme_entries(scheme, user=None):
    """Initial generation for a newly created scheme."""
    if scheme.entries.exists():
        raise ValueError(
            "This scheme already has lesson rows. Use the regeneration "
            "preview so existing teacher work is protected."
        )
    plan = build_scheme_plan(scheme, user=user)
    apply_scheme_plan(scheme, plan, preserve_protected=True)
    return scheme.entries.count()


@transaction.atomic
def regenerate_scheme_safely(scheme, user=None, week_number=None):
    """Whole-scheme or one-week regeneration with protection for edits."""
    plan = build_scheme_plan(scheme, user=user, week_number=week_number)
    return apply_scheme_plan(
        scheme, plan, preserve_protected=True, week_number=week_number,
    )


def scheme_regeneration_preview(scheme, week_number=None):
    """Counts shown before any regeneration is confirmed."""
    slots = scheme_slots(scheme)
    if week_number is not None:
        slots = [
            slot for slot in slots
            if slot["week"].number == int(week_number)
        ]
    existing = list(
        scheme.entries.select_related("week").prefetch_related("lesson_plans")
    )
    if week_number is not None:
        existing = [
            entry for entry in existing
            if entry.week_id and entry.week.number == int(week_number)
        ]
    planned_keys = {
        (slot["week"].number, slot["lesson_sequence"]) for slot in slots
    }
    protected = [entry for entry in existing if _entry_is_protected(entry)]
    replace = [
        entry for entry in existing
        if not _entry_is_protected(entry)
        and (entry.week_id, entry.lesson_sequence) not in {
            (slot["week"].pk, slot["lesson_sequence"]) for slot in slots
        }
    ]
    missing = [
        key for key in planned_keys
        if key not in {
            (entry.week.number, entry.lesson_sequence)
            for entry in existing if entry.week_id
        }
    ]
    return {
        "planned_lessons": len(slots),
        "existing_lessons": len(existing),
        "protected_lessons": len(protected),
        "will_create": len(missing),
        "will_replace": len(replace),
        "week_number": week_number,
    }


def scheme_quality_checks(scheme):
    """Human-review warnings; never claims official curriculum approval."""
    entries = list(
        scheme.entries.select_related("week")
        .prefetch_related("source_sections")
        .order_by("sequence")
    )
    warnings = []
    seen_content = {}
    seen_activities = {}
    # Only warn about competencies/values when the approved curriculum
    # evidence used by this scheme actually supplies them.
    has_competency_evidence = any(
        (entry.competencies or "").strip() for entry in entries
    )
    has_value_evidence = any((entry.values or "").strip() for entry in entries)
    for entry in entries:
        label = (
            f"Week {entry.week.number} LSN {entry.lesson_sequence}"
            if entry.week else f"Row {entry.sequence}"
        )
        if entry.week is None or entry.week.is_break:
            warnings.append({"code": "invalid_week", "label": label,
                             "message": "Lesson is not attached to a teachable week."})
        if not (entry.learning_outcomes or "").strip():
            warnings.append({"code": "missing_outcomes", "label": label,
                             "message": "Specific learning outcomes are missing."})
        if not (entry.activities or "").strip():
            warnings.append({"code": "missing_activities", "label": label,
                             "message": "Learning experiences are missing."})
        if not (entry.assessment or "").strip():
            warnings.append({"code": "missing_assessment", "label": label,
                             "message": "Assessment methods are missing."})
        if not (entry.resources or entry.reference or "").strip():
            warnings.append({"code": "missing_resources", "label": label,
                             "message": "No learning resources or verified book citation."})
        elif not (entry.reference or "").strip():
            warnings.append({"code": "missing_textbook", "label": label,
                             "message": "No verified approved-textbook citation is linked."})
        if has_competency_evidence and not (entry.competencies or "").strip():
            warnings.append({"code": "missing_competencies", "label": label,
                             "message": "Core competencies are missing for this lesson."})
        if has_value_evidence and not (entry.values or "").strip():
            warnings.append({"code": "missing_values", "label": label,
                             "message": "Values are missing for this lesson."})
        if not entry.source_sections.exists():
            warnings.append({"code": "missing_evidence", "label": label,
                             "message": "No approved curriculum evidence is linked."})
        signature = " ".join(
            (entry.learning_outcomes or "").lower().split()
        )
        if signature:
            seen_content.setdefault(signature, []).append(label)
        activity_signature = " ".join(
            (entry.activities or "").lower().split()
        )
        if activity_signature:
            seen_activities.setdefault(activity_signature, []).append(label)
    for labels in seen_content.values():
        if len(labels) > 1:
            warnings.append({"code": "repeated_outcomes", "label": labels[0],
                             "message": "The same learning outcome appears in "
                                        f"{len(labels)} lessons."})
    for labels in seen_activities.values():
        if len(labels) > 1:
            warnings.append({"code": "repeated_activities", "label": labels[0],
                             "message": "The same learning experiences appear in "
                                        f"{len(labels)} lessons."})
    if scheme.calendar_id:
        slots = scheme_slots(scheme)
        if len(entries) < len(slots):
            warnings.append({
                "code": "missing_lessons", "label": "Scheme coverage",
                "message": f"{len(slots) - len(entries)} planned lesson slot(s) "
                           "have no row.",
            })
        elif len(entries) > len(slots):
            warnings.append({
                "code": "extra_lessons", "label": "Scheme coverage",
                "message": f"{len(entries) - len(slots)} row(s) exceed the "
                           "configured lesson slots.",
            })
    return warnings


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


def _label_strand_runs(rows):
    """Print a strand name only on the first lesson of its run.

    Printed KICD schemes fill the strand cell once and leave it blank until
    the next strand starts, so ``strand_label`` repeats the entry's strand
    only when it differs from the lesson printed above it. Stored rows keep
    their strand; break weeks do not interrupt a run.
    """
    current = None
    for row in rows:
        entry = row.get("entry")
        if entry is None:
            continue
        strand = (entry.strand or "").strip()
        key = strand.casefold()
        row["strand_label"] = "" if key == current else strand
        current = key
    return rows


def scheme_rows(scheme):
    """Grid rows for a scheme, aligned 1:1 with the calendar's weeks.

    Returns a list of {"kind": "lesson" | "break", "week": AcademicWeek|None,
    "entry": SchemeEntry|None}. Break weeks (half-term, holiday, exams,
    closing) always appear at their calendar position so the printed scheme
    lines up with the uploaded calendar; lesson rows carry the entry for that
    week. Schemes without a calendar fall back to a plain entry list.
    """
    weeks = list(scheme.calendar.weeks.order_by("number")) if scheme.calendar_id else []
    entries = list(
        scheme.entries.select_related("week")
        .prefetch_related("source_sections")
        .order_by("week__number", "lesson_sequence", "sequence")
    )
    if not weeks:
        return _label_strand_runs([
            {"kind": "lesson", "week": entry.week, "entry": entry}
            for entry in entries
        ])
    entries_by_week = {}
    for entry in entries:
        if entry.week_id:
            entries_by_week.setdefault(entry.week_id, []).append(entry)
    rows = []
    for week in weeks:
        if week.is_break:
            rows.append({"kind": "break", "week": week, "entry": None})
            continue
        for entry in entries_by_week.get(week.pk, []):
            rows.append({"kind": "lesson", "week": week, "entry": entry})
    used = {row["entry"].pk for row in rows if row["entry"]}
    for entry in entries:  # entries not bound to this calendar (safety net)
        if entry.pk not in used:
            rows.append({"kind": "lesson", "week": entry.week, "entry": entry})
    return _label_strand_runs(rows)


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
    lesson.key_inquiry = entry.key_inquiry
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
    lesson.competencies = entry.competencies
    lesson.values = entry.values
    lesson.pcis = entry.pcis
    lesson.homework = f"Reinforce the learning outcomes for {entry.sub_strand or entry.strand}."
    # Reflections belong to the teacher after delivery; never generate them.
    lesson.reflection = ""
    lesson.remedial_activities = "Re-teach unmet outcomes using concrete examples and guided practice."
    lesson.extension_activities = "Apply the concept in a new context or learner-led project."
    lesson.save()
    return lesson


def docx_masthead(document, school, subtitle=""):
    """Client-branded masthead for Word exports: logo (when the school has
    one), client name and document type, centred above the document title.

    Used by every curriculum download so a scheme, lesson plan and calendar
    open with the same header a printed school document would carry.
    """
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt, RGBColor

    logo = getattr(school, "logo", None) if school is not None else None
    if logo:
        try:
            document.add_picture(logo.path, height=Cm(1.5))
            document.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        except Exception:  # pragma: no cover - branding is best effort
            pass

    name = document.add_paragraph()
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = name.add_run(school.name if school is not None else "EduData Hub")
    run.bold = True
    run.font.size = Pt(14)

    if subtitle:
        line = document.add_paragraph()
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        label = line.add_run(subtitle)
        label.font.size = Pt(9)
        label.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)


def scheme_docx(scheme, tsc_number=""):
    """Official KICD scheme-of-work layout (landscape).

    Header: NAME / TSC NO. / SCHOOL box, then the
    SCHOOL | GRADE | LEARNING AREA | TERM | YEAR strip, then the
    10-column scheme grid matching the printed template.
    """
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    from docx.enum.section import WD_ORIENT

    document = Document()
    section = document.sections[0]
    section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = section.page_height, section.page_width
    section.left_margin = section.right_margin = Cm(1.27)

    docx_masthead(document, scheme.school, "Scheme of Work")

    title = document.add_paragraph(style="Title")
    run = title.add_run(
        f"{scheme.subject.name.upper()} SCHEME OF WORK "
        f"{scheme.grade.name.upper()} {scheme.term.name.upper()}"
    )
    run.bold = True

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

    info = document.add_table(rows=2, cols=6)
    info.style = "Table Grid"
    info.alignment = WD_TABLE_ALIGNMENT.CENTER
    for cell, label in zip(info.rows[0].cells, (
        "SCHOOL", "GRADE", "LEARNING AREA", "TERM", "YEAR", "LESSONS/WEEK",
    )):
        cell.text = label
        if cell.paragraphs[0].runs:
            cell.paragraphs[0].runs[0].bold = True
            cell.paragraphs[0].runs[0].font.size = Pt(8)
    for cell, value in zip(info.rows[1].cells, (
        scheme.school.name if scheme.school else "All schools",
        scheme.grade.name, scheme.subject.name, scheme.term.name,
        scheme.academic_year.name, str(scheme.lessons_per_week),
    )):
        cell.text = value
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.size = Pt(8)

    document.add_paragraph()

    def shade(cell, fill):
        properties = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:fill"), fill)
        properties.append(shd)

    grid = document.add_table(rows=1, cols=10)
    grid.style = "Table Grid"
    grid.autofit = False
    headers = (
        "Wk", "LSN", "Strand", "Sub-strand",
        "Specific Learning Outcomes", "Key Inquiry Question(s)",
        "Learning Experiences", "Learning Resources",
        "Assessment Methods", "Reflection",
    )
    # Proportions mirror the printed KICD grid: the outcome, experience and
    # resource columns carry the text, Wk/LSN/Reflection only need a number.
    widths = [0.9, 0.9, 2.8, 2.5, 4.1, 2.9, 4.2, 4.6, 2.5, 1.8]
    header_row = grid.rows[0]
    tr_pr = header_row._tr.get_or_add_trPr()
    repeat_header = OxmlElement("w:tblHeader")
    repeat_header.set(qn("w:val"), "true")
    tr_pr.append(repeat_header)
    for cell, label, width in zip(header_row.cells, headers, widths):
        cell.text = label
        cell.width = Cm(width)
        shade(cell, "1F4E79")
        for paragraph in cell.paragraphs:
            for run in paragraph.runs:
                run.font.bold = True
                run.font.size = Pt(7.5)
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    lesson_index = 0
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
            shade(merged, "E8EDF3")
            for paragraph in merged.paragraphs:
                for run in paragraph.runs:
                    run.font.bold = True
                    run.font.size = Pt(8)
            continue
        week = row_data["week"]
        entry = row_data["entry"]
        week_no = week.number if week else entry.sequence
        resources = entry.resources or ""
        if entry.reference and entry.reference not in resources:
            resources = (resources + "\n" + entry.reference).strip()
        outcomes = entry.learning_outcomes or ""
        if outcomes and not outcomes.lstrip().lower().startswith("by the end"):
            outcomes = (
                "By the end of the lesson the learner should be able to:\n"
                + outcomes
            )
        values = (
            str(week_no), str(entry.lesson_sequence),
            row_data.get("strand_label", entry.strand),
            entry.sub_strand, outcomes, entry.key_inquiry, entry.activities,
            resources, entry.assessment, entry.reflection,
        )
        row = grid.add_row()
        for cell, value, width in zip(row.cells, values, widths):
            cell.text = value or ""
            cell.width = Cm(width)
            if lesson_index % 2:
                shade(cell, "F5F8FB")
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(7.5)
        lesson_index += 1

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("Page ")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)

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
    docx_masthead(document, lesson.school, "Lesson Plan")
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
        ("Key inquiry question(s)", lesson.key_inquiry),
        ("Introduction / prior learning", lesson.introduction),
        ("Teacher activities", lesson.teacher_activities),
        ("Learner activities", lesson.learner_activities),
        ("Differentiated learning", lesson.differentiated_learning),
        ("Teaching and learning resources", lesson.resources),
        ("Assessment for learning", lesson.assessment),
        ("Core competencies", lesson.competencies),
        ("Values", lesson.values),
        ("Pertinent and contemporary issues", lesson.pcis),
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
    # Rebuild this one row from the topic it already teaches, keeping the
    # same strand/sub-strand position and the lesson's stage in the term.
    topics = _topic_sections(sections)
    focus = (entry.sub_strand or entry.strand or "").strip().lower()
    topic = next(
        (item for item in topics
         if focus and _clean_topic(item.title).lower() == focus),
        None,
    ) or next(
        (item for item in topics
         if focus and focus in _clean_topic(item.title).lower()),
        topics[0],
    )
    by_pk = {section.pk: section for section in sections}
    related = [topic]
    parent = by_pk.get(topic.parent_id) if topic.parent_id else None
    if parent is not None:
        related.append(parent)
    related.extend(
        section for section in sections
        if section.parent_id == topic.pk and section.pk != topic.pk
    )
    typed = {}
    for section in sections:
        typed.setdefault(section.section_type, []).append(section)
    chunks = retrieve_resource_chunks(
        scheme.grade, scheme.subject.name, limit=24
    )
    lesson = _lesson_row(
        scheme,
        {"week": entry.week, "lesson_sequence": entry.lesson_sequence},
        topic, related, typed, resource_citations(chunks),
    )
    for field in (
        "strand", "sub_strand", "learning_outcomes", "key_inquiry",
        "activities", "resources", "reference", "assessment",
        "competencies", "values", "pcis",
    ):
        setattr(entry, field, lesson[field])
    entry.reflection = entry.reflection or ""
    entry.source_sections.set(lesson["source_section_ids"])
    entry.manually_edited = True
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
    docx_masthead(document, draft.school, "Academic Calendar")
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
