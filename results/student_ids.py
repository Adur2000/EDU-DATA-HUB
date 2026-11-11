"""School-configurable student (admission) numbers.

A school's admission numbers are built from ordered *blocks* — fixed text, the
school code, the year, the class level, a running number, random characters
and an optional check digit — so every school can keep its own convention
(``2026/0001``, ``SA/2026/0001``, ``RCS-00123``, …).

The format is stored once per school on :class:`results.models.StudentIdFormat`
and both the school admin page and the Control Tower tab edit that same row.
:func:`generate_student_id` is the only place a number is issued at admission,
which keeps the counter, the "restart every year" rule and the uniqueness
checks in one spot.
"""

import copy
import json
import re
import secrets
import string

from django.db import transaction
from django.utils import timezone

#: Length the editor warns beyond (the reference UI shows "of 20").
MAX_LENGTH = 20
#: Hard limit imposed by ``Student.student_id``.
FIELD_MAX = 30
#: Characters a hand-typed ID may contain.
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9/_-]+$")
_UNSAFE_RE = re.compile(r"[^A-Za-z0-9/_-]")
_ALNUM = string.ascii_uppercase + string.digits

BLOCK_TYPES = [
    ("text", "Text"),
    ("school_code", "School code"),
    ("year", "Year (YYYY or YY)"),
    ("level", "Level code"),
    ("number", "Number"),
    ("random", "Random characters"),
    ("check", "Check digit"),
]
BLOCK_LABELS = dict(BLOCK_TYPES)

PRESETS = [
    {
        "key": "digits_only",
        "label": "Digits only",
        "sample": "20260001",
        "blocks": [
            {"type": "year", "format": "YYYY"},
            {"type": "number", "digits": 4},
        ],
    },
    {
        "key": "year_number",
        "label": "Year and number",
        "sample": "2026/0001",
        "blocks": [
            {"type": "year", "format": "YYYY"},
            {"type": "text", "value": "/"},
            {"type": "number", "digits": 4},
        ],
    },
    {
        "key": "prefix_year_number",
        "label": "Prefix, year, number",
        "sample": "SA/2026/0001",
        "blocks": [
            {"type": "text", "value": "SA"},
            {"type": "text", "value": "/"},
            {"type": "year", "format": "YYYY"},
            {"type": "text", "value": "/"},
            {"type": "number", "digits": 4},
        ],
    },
    {
        "key": "school_code_number",
        "label": "School code and number",
        "sample": "RCS-00123",
        "blocks": [
            {"type": "school_code"},
            {"type": "text", "value": "-"},
            {"type": "number", "digits": 5},
        ],
    },
    {
        "key": "random",
        "label": "Random letters and digits",
        "sample": "STU63551461",
        "blocks": [
            {"type": "text", "value": "STU"},
            {"type": "random", "length": 8},
        ],
    },
    {
        "key": "blank",
        "label": "Build from scratch",
        "sample": "blank",
        "blocks": [],
    },
]
PRESETS_BY_KEY = {p["key"]: p for p in PRESETS}


# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def _as_int(value, default, low, high):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clean_block(raw):
    """One validated block, or ``None`` when it carries no usable content."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("type")
    if kind not in BLOCK_LABELS:
        return None
    if kind == "text":
        value = _UNSAFE_RE.sub("", str(raw.get("value") or ""))[:10]
        return {"type": "text", "value": value}
    if kind == "year":
        fmt = "YY" if str(raw.get("format") or "").upper() == "YY" else "YYYY"
        return {"type": "year", "format": fmt}
    if kind == "number":
        return {"type": "number",
                "digits": _as_int(raw.get("digits"), 4, 1, 6)}
    if kind == "random":
        return {"type": "random",
                "length": _as_int(raw.get("length"), 6, 2, 10)}
    return {"type": kind}


def clean_config(raw):
    """Normalise any stored or posted config into a safe, usable dict.

    Guarantees at least one block that can make IDs unique (a running number or
    random characters), a single running number, and sane bounds on every
    rule. Invalid input falls back to the default format instead of raising so
    a stale/legacy row can never break admissions.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = None
    if not isinstance(raw, dict):
        raw = {}

    preset = str(raw.get("preset") or "").strip()
    blocks, seen_number, seen_check = [], False, False
    for item in raw.get("blocks") or []:
        block = _clean_block(item)
        if block is None:
            continue
        if block["type"] == "number":
            if seen_number:
                continue
            seen_number = True
        if block["type"] == "check":
            if seen_check:
                continue
            seen_check = True
        if block["type"] == "text" and not block.get("value"):
            continue
        blocks.append(block)
        if len(blocks) >= 8:
            break

    if not any(b["type"] in ("number", "random") for b in blocks):
        blocks.append({"type": "number", "digits": 4})

    restart = "never" if str(raw.get("restart")) == "never" else "year"
    letter_case = str(raw.get("letter_case"))
    if letter_case not in ("upper", "lower", "as_typed"):
        letter_case = "upper"

    config = {
        "preset": preset if preset in PRESETS_BY_KEY else "custom",
        "blocks": blocks,
        "start_number": _as_int(raw.get("start_number"), 1, 1, 999999),
        "restart": restart,
        "letter_case": letter_case,
        "check_digit": bool(raw.get("check_digit")),
        "allow_manual": True if raw.get("allow_manual") is None
                        else bool(raw.get("allow_manual")),
    }
    return config


def default_config():
    """The format used until a school chooses one: ``RCS-0001``."""
    config = copy.deepcopy(PRESETS_BY_KEY["school_code_number"])
    config = {
        "preset": "school_code_number",
        "blocks": config["blocks"],
        "start_number": 1,
        "restart": "year",
        "letter_case": "upper",
        "check_digit": False,
        "allow_manual": True,
    }
    return clean_config(config)


class FormatError(Exception):
    """A posted format cannot be saved (usually: IDs would be too long)."""


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def _apply_case(text, config):
    mode = config.get("letter_case")
    if mode == "lower":
        return text.lower()
    if mode == "as_typed":
        return text
    return text.upper()


def level_code(student=None, fallback="X"):
    """A short class code: ``Form 4`` → ``F4``, ``Grade 7`` → ``G7``."""
    cls = getattr(student, "student_class", None) if student is not None else None
    name = getattr(cls, "name", "") or ""
    if not name:
        return fallback
    letters = "".join(re.findall(r"[A-Za-z]+", name))
    digits = "".join(re.findall(r"\d+", name))
    if letters and digits:
        return (letters[0] + digits[:2]).upper()
    if digits:
        return digits[:3]
    return letters[:3].upper()


def check_char(text):
    """A single base-36 check character for ``text`` (typo detection)."""
    total = 0
    for index, char in enumerate(text):
        value = int(char, 36) if char.isalnum() else 0
        total += value * (index + 1)
    return _ALNUM[total % 36]


def _block_value(block, config, school, sequence, student, level, year):
    kind = block["type"]
    if kind == "text":
        return _apply_case(block.get("value", ""), config)
    if kind == "school_code":
        return re.sub(r"[^A-Za-z0-9]", "", getattr(school, "code", "") or "SCH")
    if kind == "year":
        return str(year) if block.get("format") != "YY" else str(year)[2:]
    if kind == "level":
        return level or "X"
    if kind == "number":
        return str(sequence).zfill(block.get("digits", 4))
    if kind == "random":
        length = block.get("length", 6)
        return _apply_case("".join(secrets.choice(_ALNUM)
                                   for _ in range(length)), config)
    return ""


def _render(config, school, sequence, student=None, level="X", year=None):
    """One ID from the pattern. Each block is evaluated once so a check digit
    always describes the random characters that actually end up in the ID."""
    year = year or timezone.localdate().year
    has_check_block = any(b["type"] == "check" for b in config["blocks"])
    values = [
        None if block["type"] == "check"
        else _block_value(block, config, school, sequence, student, level, year)
        for block in config["blocks"]
    ]
    base = "".join(value for value in values if value is not None)
    if not has_check_block and not config.get("check_digit"):
        return base

    digest = check_char(base)
    out = [digest if value is None else value for value in values]
    if not has_check_block:
        out.append(digest)
    return "".join(out)


# ---------------------------------------------------------------------------
# Persistence + numbering
# ---------------------------------------------------------------------------

def _model():
    from .models import StudentIdFormat
    return StudentIdFormat


def _students():
    from .models import Student
    return Student


def get_or_create_format(school):
    """The school's format row, created with the default pattern if missing."""
    fmt, _ = _model().objects.get_or_create(
        school=school,
        defaults={
            "config": default_config(),
            "next_number": 1,
            "counter_year": timezone.localdate().year,
        },
    )
    return fmt


def next_sequence(fmt):
    """The number the next admission will receive (preview-friendly)."""
    config = clean_config(fmt.config)
    this_year = timezone.localdate().year
    if config["restart"] == "year" and fmt.counter_year != this_year:
        return config["start_number"]
    return max(config["start_number"], fmt.next_number or config["start_number"])


def preview_level(school):
    """Class code used when previewing a ``level`` block."""
    try:
        from .models import SchoolClass
        first = SchoolClass.objects.filter(school=school).order_by("name").first()
    except Exception:
        first = None
    return level_code(first, fallback="F1") if first else "F1"


def preview_ids(school, count=3, config=None, fmt=None):
    """The next ``count`` IDs without touching the counter or the database."""
    fmt = fmt or get_or_create_format(school)
    config = clean_config(config if config is not None else fmt.config)
    start = next_sequence(fmt)
    level = preview_level(school)
    return [
        _render(config, school, start + offset, level=level)
        for offset in range(max(1, count))
    ]


def last_issued(school):
    """Most recently admitted student's ID (what the editor shows)."""
    from .models import Student
    row = Student.objects.filter(school=school).order_by("-created_at", "-id").first()
    return row.student_id if row else ""


def student_count(school):
    from .models import Student
    return Student.objects.filter(school=school).count()


def save_format(school, raw_config, user=None):
    """Validate + store a format for ``school`` and return the saved row.

    The running counter restarts at ``start_number`` when the shape of the
    pattern changes, so a school that switches from ``2026/0001`` to
    ``SA/2026/0001`` starts that new series cleanly. Uniqueness is still
    checked at issue time, so an unchanged format never loses its place.
    """
    fmt = get_or_create_format(school)
    previous = clean_config(fmt.config)

    # A partial payload (for example just toggling ``allow_manual``) keeps the
    # school's existing pattern instead of silently resetting it. An explicit
    # empty ``blocks`` list is still honoured ("build from scratch").
    if isinstance(raw_config, dict):
        raw_config = dict(raw_config)
        for key in ("blocks", "start_number", "restart", "letter_case",
                    "check_digit", "allow_manual", "preset"):
            raw_config.setdefault(key, previous[key])
    config = clean_config(raw_config)
    generated = preview_ids(school, 1, config=config)
    if generated and len(generated[0]) > FIELD_MAX:
        raise FormatError(
            "That pattern produces an ID longer than 30 characters. "
            "Shorten a text block or use fewer digits.")
    shape_changed = (
        previous["blocks"] != config["blocks"]
        or previous["start_number"] != config["start_number"]
        or previous["restart"] != config["restart"]
    )
    fmt.config = config
    if shape_changed:
        fmt.next_number = config["start_number"]
        fmt.counter_year = timezone.localdate().year
    if fmt.counter_year is None:
        fmt.counter_year = timezone.localdate().year
    if user is not None and getattr(user, "pk", None):
        fmt.updated_by = user
    fmt.save()
    return fmt


def generate_student_id(school, student=None):
    """Issue the next admission number for ``school``.

    Bumped under ``select_for_update`` so simultaneous admissions cannot take
    the same number, and retried if a hand-typed or legacy ID already occupies
    the candidate. Raises :class:`FormatError` if the pattern is too long.
    """
    fmt = get_or_create_format(school)
    this_year = timezone.localdate().year
    level = level_code(student, fallback=preview_level(school))

    for _ in range(60):
        with transaction.atomic():
            locked = _model().objects.select_for_update().get(pk=fmt.pk)
            config = clean_config(locked.config)
            if config["restart"] == "year" and locked.counter_year != this_year:
                locked.next_number = config["start_number"]
            if not locked.next_number:
                locked.next_number = config["start_number"]
            sequence = locked.next_number
            candidate = _render(config, school, sequence, student=student,
                                level=level, year=this_year)
            locked.next_number = sequence + 1
            locked.counter_year = this_year
            locked.save(update_fields=["next_number", "counter_year"])

        if len(candidate) > FIELD_MAX:
            raise FormatError(
                "The student ID format produces an ID longer than 30 "
                "characters. Update the format in Admissions → ID number "
                "format.")
        exists = _students().objects.filter(
            school=school, student_id__iexact=candidate).exists()
        if not exists:
            return candidate

    # Never block an admission: fall back to the legacy random ID.
    return f"STU{secrets.token_hex(4).upper()}"
