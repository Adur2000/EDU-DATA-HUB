"""Printable identity cards — front and back — for everyone in the system.

One card design (``templates/results/id_cards.html``) serves four kinds of
holder: a student, a teacher, a member of staff and a tuition tutor. Each
builder below turns model rows into plain dictionaries so the template stays
dumb, and the card is drawn in millimetres so the on-screen preview, the
printed sheet and the physical CR80 card are all the same size.

Nothing here writes to the database: generating a card is a read-only act.
"""

from django.utils import timezone

from .tuition_certificates import qr_data_uri

#: The directories the generator offers. ``role`` is printed in the card's
#: footer band, ``label`` is the tab name in the UI.
CARD_KINDS = {
    "student": {"label": "Students", "role": "STUDENT"},
    "teacher": {"label": "Teachers", "role": "TEACHER"},
    "staff": {"label": "Staff", "role": "STAFF"},
    "tutor": {"label": "Tutors", "role": "TUTOR"},
}

#: Longest value a card field prints before it is clipped with an ellipsis.
_MAX_FIELD = 34


def _clean(value, fallback="—"):
    text = ("" if value is None else str(value)).strip()
    return text or fallback


def _short(value, limit=_MAX_FIELD):
    text = _clean(value)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _initials(name):
    words = [w for w in _clean(name, "").split() if w[:1].isalnum()]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[-1][0]).upper()


def _qr_payload(card):
    """What the QR on the back encodes.

    A vCard, so scanning it with any phone shows the holder the card claims
    to be — the quickest way for a gate or an office to check that the
    plastic in front of them matches the record.
    """
    title = card["role"].title()
    if card["id_number"]:
        title = f"{title} · {card['id_number']}"
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{card['name']}",
        f"ORG:{card['school']['name']}",
        f"TITLE:{_clean(title, '')}",
    ]
    if card.get("phone"):
        lines.append(f"TEL;TYPE=CELL:{card['phone']}")
    if card.get("email"):
        lines.append(f"EMAIL:{card['email']}")
    lines.append("END:VCARD")
    return "\n".join(lines)


def _card(*, kind, school, name, id_number, photo_url, fields,
          contact_label, contact_name, contact_value_label, contact_value,
          phone="", email=""):
    """Assemble one finished card (front data + back data + QR)."""
    fmt = CARD_KINDS[kind]
    card = {
        "kind": kind,
        "role": fmt["role"],
        "name": _clean(name),
        "id_number": _clean(id_number, ""),
        "photo_url": photo_url or "",
        "fields": [(label, _short(value)) for label, value in fields],
        "contact_label": contact_label,
        "contact_name": _short(contact_name, 40),
        "contact_value_label": contact_value_label,
        "contact_value": _clean(contact_value),
        "phone": phone or "",
        "email": email or "",
        "school": {
            "name": _clean(school.name),
            "logo_url": school.logo.url if getattr(school, "logo", None) else "",
            "address": _clean(getattr(school, "address", ""), ""),
            "phone": _clean(getattr(school, "phone", ""), ""),
            "email": _clean(getattr(school, "email", ""), ""),
        },
        "year": str(timezone.localdate().year),
        "signature_label": (
            "Student signature" if kind == "student" else "Holder signature"
        ),
    }
    card["initials"] = _initials(name)
    card["qr"] = qr_data_uri(_qr_payload(card))
    return card


def _photo(obj):
    photo = getattr(obj, "photo", None)
    try:
        return photo.url if photo else ""
    except ValueError:  # a photo field with no file behind it
        return ""


def _joined(value):
    return value.strftime("%b %Y") if value else "—"


# ── Students ────────────────────────────────────────────────────────────────

def student_cards(students, school):
    cards = []
    for s in students:
        cls = s.student_class
        class_label = cls.name if cls else "—"
        if cls is not None and getattr(cls, "stream", None):
            class_label = f"{cls.name} {cls.stream.name}"
        cards.append(_card(
            kind="student",
            school=school,
            name=s.name,
            id_number=s.student_id,
            photo_url=_photo(s),
            fields=[
                ("CLASS", class_label),
                ("TYPE", getattr(s, "student_type_label", "") or s.student_type),
                ("GENDER", s.gender),
                ("DATE OF BIRTH",
                 s.date_of_birth.strftime("%d %b %Y") if s.date_of_birth else "—"),
            ],
            contact_label="PARENT / GUARDIAN",
            contact_name=s.parent_name,
            contact_value_label="EMERGENCY PHONE",
            contact_value=s.parent_phone,
            phone=s.parent_phone,
        ))
    return cards


# ── Teachers ────────────────────────────────────────────────────────────────

def teacher_cards(teachers, school):
    cards = []
    for t in teachers:
        staff = getattr(t, "staff_record", None)
        subjects = ", ".join(sub.name for sub in t.subjects.all()[:3])
        cards.append(_card(
            kind="teacher",
            school=school,
            name=t.full_name,
            id_number=t.tsc_number or f"TCH-{t.pk:04d}",
            photo_url=_photo(t),
            fields=[
                ("TSC NO.", t.tsc_number),
                ("PAYROLL NO.", staff.payroll_number if staff else None),
                ("SUBJECTS", subjects),
                ("JOINED", _joined(t.created_at)),
            ],
            contact_label="EMAIL",
            contact_name=t.email,
            contact_value_label="PHONE",
            contact_value=(staff.phone if staff else None),
            phone=getattr(staff, "phone", "") if staff else "",
            email=t.email or "",
        ))
    return cards


# ── Staff ───────────────────────────────────────────────────────────────────

def staff_cards(staff_list, school):
    cards = []
    for s in staff_list:
        cards.append(_card(
            kind="staff",
            school=school,
            name=s.name,
            id_number=s.payroll_number or s.national_id or f"STF-{s.pk:04d}",
            photo_url=_photo(s),
            fields=[
                ("ROLE", s.get_role_display()),
                ("PAYROLL NO.", s.payroll_number),
                ("NATIONAL ID", s.national_id),
                ("JOINED", _joined(s.created_at)),
            ],
            contact_label="PHONE",
            contact_name=s.phone or "—",
            contact_value_label="EMAIL",
            contact_value=s.email,
            phone=s.phone or "",
            email=s.email or "",
        ))
    return cards


# ── Tuition tutors ──────────────────────────────────────────────────────────

def tutor_cards(tutors, school):
    cards = []
    for t in tutors:
        subjects = ", ".join(
            getattr(sub, "name", "") for sub in t.subjects.all()[:3]
        )
        cards.append(_card(
            kind="tutor",
            school=school,
            name=t.name,
            id_number=f"TUT-{t.pk:04d}",
            photo_url=_photo(t),
            fields=[
                ("ROLE", "Tuition Tutor"),
                ("SUBJECTS", subjects),
                ("DAYS / WEEK", t.days_available or "—"),
                ("JOINED", _joined(t.created_at)),
            ],
            contact_label="PHONE",
            contact_name=t.phone or "—",
            contact_value_label="EMAIL",
            contact_value=t.email,
            phone=t.phone or "",
            email=t.email or "",
        ))
    return cards
