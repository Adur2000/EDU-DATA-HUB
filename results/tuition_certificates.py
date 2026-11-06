"""Certificate engine for Tuition Management.

Everything the certificate surfaces share lives here so the views, the HTML
preview and the PDF can never drift apart:

* tenant branding (``School.logo`` + ``TuitionCertificateBranding``),
* the validation-safe serial allocator (``select_for_update`` per tenant/year),
* unguessable QR verification references,
* inline data-URI helpers (media is access-controlled, so certificate pages
  embed their images instead of linking them),
* the print-ready A4-landscape PDF renderer.

Nothing here trusts a request parameter: callers pass the tenant they already
resolved server-side.
"""

import base64
import re
import secrets
from io import BytesIO

from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone

from .models import (
    TuitionCertificate,
    TuitionCertificateBranding,
    TuitionCertificateSequence,
    TuitionCertificateType,
)

#: Created for every tenant the first time certificates are used.
DEFAULT_CERTIFICATE_TYPES = (
    "Certificate of Achievement",
    "Certificate of Completion",
    "Certificate of Participation",
    "Certificate of Excellence",
    "Certificate of Merit",
)

DEFAULT_STATEMENT = (
    "and has demonstrated outstanding performance, commitment and "
    "dedication throughout the programme."
)

MAX_INLINE_BYTES = 2_000_000  # 2 MB per embedded image


# ── branding ────────────────────────────────────────────────────────────────

#: Printed under each signature rule when the centre has not renamed the role.
DEFAULT_SIGNATORY_DESIGNATIONS = ("Head of Tuition", "Programme Director")


def get_branding(school):
    """The tenant's certificate branding row (created on first use)."""
    branding, _ = TuitionCertificateBranding.objects.get_or_create(school=school)
    changed = []
    for index, default in enumerate(DEFAULT_SIGNATORY_DESIGNATIONS, start=1):
        field = f"signatory{index}_designation"
        if not getattr(branding, field):
            setattr(branding, field, default)
            changed.append(field)
    if changed:
        branding.save(update_fields=changed)
    return branding


def build_signatories(snap, asset_uri=None):
    """Both signature blocks, always printable.

    The reference certificate always carries two ruled signatures — Head of
    Tuition on the left and Programme Director on the right. When a centre has
    not filled in a person's name the role itself is printed in bold (never a
    blank block), and the smaller line reads "Authorised signatory".
    """
    asset_uri = asset_uri or asset_data_uri
    rows = []
    for index, default in enumerate(DEFAULT_SIGNATORY_DESIGNATIONS, start=1):
        name = (snap.get(f"signatory{index}_name") or "").strip()
        designation = (snap.get(f"signatory{index}_designation") or "").strip() or default
        rows.append({
            "name": name,
            "designation": designation,
            # What the two printed lines say, in order.
            "label": name or designation,
            "role": designation if name else "Authorised signatory",
            "signature_uri": asset_uri(snap.get(f"signatory{index}_signature") or ""),
        })
    return rows


def ensure_certificate_types(school):
    """Seed the five standard types for a tenant, once."""
    existing = set(
        TuitionCertificateType.objects.filter(school=school)
        .values_list("name", flat=True)
    )
    missing = [
        TuitionCertificateType(school=school, name=name)
        for name in DEFAULT_CERTIFICATE_TYPES
        if name not in existing
    ]
    if missing:
        TuitionCertificateType.objects.bulk_create(missing, ignore_conflicts=True)
    return TuitionCertificateType.objects.filter(school=school, is_active=True)


def certificate_prefix(school):
    """Tenant serial prefix: configured value, else initials of the name."""
    branding = TuitionCertificateBranding.objects.filter(school=school).first()
    if branding and branding.certificate_prefix.strip():
        cleaned = re.sub(r"[^A-Z0-9]", "", branding.certificate_prefix.upper())
        if cleaned:
            return cleaned[:12]
    words = [w for w in re.split(r"[^A-Za-z0-9]+", school.name or "") if w]
    prefix = "".join(w[0] for w in words[:3]).upper()
    return prefix or "CERT"


# ── serials & references ────────────────────────────────────────────────────

def allocate_certificate_serial(school, year=None):
    """Draw the next serial for a tenant, safely under concurrency.

    ``TuitionCertificateSequence`` is locked with ``select_for_update`` so two
    simultaneous issuances serialise; the unique constraint on
    ``TuitionCertificate.serial`` is the last line of defence and the loop
    steps past any number that already exists (e.g. rows from an older
    numbering scheme).
    """
    year = year or timezone.localdate().year
    with transaction.atomic():
        TuitionCertificateSequence.objects.get_or_create(
            school=school, year=year, defaults={"last_value": 0})
        seq = (TuitionCertificateSequence.objects
               .select_for_update().get(school=school, year=year))
        prefix = certificate_prefix(school)
        while True:
            seq.last_value += 1
            seq.save(update_fields=["last_value"])
            serial = f"{prefix}-{year}-{seq.last_value:06d}"
            if not TuitionCertificate.objects.filter(serial=serial).exists():
                return serial


def new_verification_ref():
    """Unguessable public reference. Serial numbers are never enough alone."""
    return secrets.token_urlsafe(24)


# ── branding snapshot ───────────────────────────────────────────────────────

def branding_snapshot(school):
    """Freeze the tenant's branding onto a certificate at issuance."""
    branding = get_branding(school)
    return {
        "institution_name": school.name,
        "logo": school.logo.name if school.logo else "",
        "tagline": branding.tagline,
        "location": branding.location or (school.address or ""),
        "address": school.address or "",
        "email": school.email or "",
        "phone": school.phone or "",
        "signatory1_name": branding.signatory1_name,
        "signatory1_designation": branding.signatory1_designation,
        "signatory1_signature": (
            branding.signature1.name if branding.signature1 else ""),
        "signatory2_name": branding.signatory2_name,
        "signatory2_designation": branding.signatory2_designation,
        "signatory2_signature": (
            branding.signature2.name if branding.signature2 else ""),
        "seal": branding.seal.name if branding.seal else "",
    }


# ── images (media is access-controlled → embed as data URIs) ────────────────

def _mime_for(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def asset_bytes(name):
    """Raw bytes for a stored media name, or ``b""`` (never raises)."""
    if not name:
        return b""
    try:
        with default_storage.open(name, "rb") as fh:
            data = fh.read(MAX_INLINE_BYTES + 1)
    except Exception:
        return b""
    return data if 0 < len(data) <= MAX_INLINE_BYTES else b""


def asset_data_uri(name):
    data = asset_bytes(name)
    mime = _mime_for(data) if data else ""
    if not mime:
        return ""
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


# ── QR codes ────────────────────────────────────────────────────────────────

def qr_png_bytes(text, box_size=6):
    """QR PNG bytes for a verification URL."""
    import qrcode

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=box_size,
        border=2,
    )
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def qr_data_uri(text):
    data = qr_png_bytes(text)
    return "data:image/png;base64," + base64.b64encode(data).decode()


# ── shared render context ───────────────────────────────────────────────────

def certificate_context(cert, verify_url=""):
    """Everything the HTML certificate needs — snapshot first, live branding
    only as a fallback for pre-snapshot rows."""
    snap = cert.branding_snapshot or {}
    school = cert.school
    if not snap:
        snap = branding_snapshot(school)
    logo_name = snap.get("logo") or ""
    seal_name = snap.get("seal") or ""
    return {
        "institution_name": snap.get("institution_name") or school.name,
        "tagline": snap.get("tagline") or "",
        "location": snap.get("location") or "",
        "logo_uri": asset_data_uri(logo_name),
        "seal_uri": asset_data_uri(seal_name),
        "serial": cert.serial,
        "type_name": cert.certificate_type_name,
        "student_name": cert.student_name,
        "subject_name": cert.subject_name,
        "statement": cert.achievement_statement or DEFAULT_STATEMENT,
        "award_date": cert.award_date,
        "status": cert.status,
        "signatories": build_signatories(snap),
        "verify_url": verify_url,
        "qr_uri": qr_data_uri(verify_url) if verify_url else "",
    }


# ── PDF (A4 landscape, print-ready) ─────────────────────────────────────────

NAVY = "#0F2A4A"
BLUE = "#155EEF"
GREEN = "#087F5B"
GOLD = "#C9A227"
INK = "#1B2430"
MUTED = "#556070"
PAPER = "#FFFDF7"


def _fit_size(text, font, size, max_width, minimum=12):
    """Shrink a single line until it fits ``max_width``."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    while size > minimum and stringWidth(text, font, size) > max_width:
        size -= 0.5
    return size


def _ordinal(day):
    """1st, 2nd, 3rd, 4th … 30th — never '30th April 2026' as '30 April'."""
    if 10 <= day % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def _draw_default_crest(c, top, navy, gold, gold_light, white, mm):
    """The built-in crest used when the centre has not uploaded a logo.

    Mirrors the HTML artwork: a navy shield with a gold outline, an open book,
    a gold star and a laurel wreath around it — so a certificate from a centre
    with no uploaded logo still looks finished.
    """
    from reportlab.lib.colors import HexColor

    # Design space: 32 mm wide × 27 mm tall, anchored at (26 mm, 11 mm from
    # the top edge) — it must finish above the ribbon, which starts at 39 mm.
    ox, oy = 26.0, 11.0

    def X(value):
        return (ox + value) * mm

    def Y(value):
        return top((oy + value) * mm)

    mid = X(16)

    # laurel wreath (beaded arcs either side of the shield)
    c.setFillColor(gold_light)
    for sign in (-1, 1):
        for step in range(5):
            c.circle(X(16 + sign * (13.0 + step * 0.3)),
                     Y(24.6 - step * 4.4), 1.1 * mm, stroke=0, fill=1)
    c.setStrokeColor(gold)
    c.setLineWidth(1.0)
    for sign in (-1, 1):
        path = c.beginPath()
        path.moveTo(X(16 + sign * 9.4), Y(26))
        path.curveTo(X(16 + sign * 15), Y(20), X(16 + sign * 15), Y(11),
                     X(16 + sign * 11.6), Y(4))
        c.drawPath(path, stroke=1, fill=0)

    # shield
    path = c.beginPath()
    path.moveTo(X(0), Y(4))
    path.lineTo(mid, Y(0.4))
    path.lineTo(X(32), Y(4))
    path.lineTo(X(32), Y(16))
    path.curveTo(X(32), Y(22), X(24), Y(25.4), mid, Y(27))
    path.curveTo(X(8), Y(25.4), X(0), Y(22), X(0), Y(16))
    path.close()
    c.setFillColor(navy)
    c.setStrokeColor(gold)
    c.setLineWidth(1.7)
    c.drawPath(path, stroke=1, fill=1)

    path = c.beginPath()
    path.moveTo(X(2.2), Y(5.6))
    path.lineTo(mid, Y(2.2))
    path.lineTo(X(29.8), Y(5.6))
    path.lineTo(X(29.8), Y(15.6))
    path.curveTo(X(29.8), Y(20.8), X(23.4), Y(24), mid, Y(25.2))
    path.curveTo(X(8.6), Y(24), X(2.2), Y(20.8), X(2.2), Y(15.6))
    path.close()
    c.setStrokeColor(gold_light)
    c.setLineWidth(0.6)
    c.drawPath(path, stroke=1, fill=0)

    # star
    import math
    c.setFillColor(HexColor("#E7C766"))
    star = c.beginPath()
    for i in range(10):
        angle = -math.pi / 2 + i * math.pi / 5
        radius = 2.9 * mm if i % 2 == 0 else 1.25 * mm
        sx = mid + radius * math.cos(angle)
        sy = Y(8.4) + radius * math.sin(angle)
        star.moveTo(sx, sy) if i == 0 else star.lineTo(sx, sy)
    star.close()
    c.drawPath(star, stroke=0, fill=1)

    # open book
    c.setFillColor(white)
    for sign in (-1, 1):
        page = c.beginPath()
        page.moveTo(mid, Y(13.6))
        page.curveTo(X(16 + sign * 3.2), Y(12.2), X(16 + sign * 6.4), Y(12.2),
                     X(16 + sign * 7.4), Y(13.6))
        page.lineTo(X(16 + sign * 7.4), Y(20.2))
        page.curveTo(X(16 + sign * 6.4), Y(18.8), X(16 + sign * 3.2), Y(18.8),
                     mid, Y(20.2))
        page.close()
        c.drawPath(page, stroke=0, fill=1)
    c.setStrokeColor(navy)
    c.setLineWidth(0.8)
    c.line(mid, Y(13.6), mid, Y(20.2))

    # gold bars under the book
    c.setStrokeColor(gold)
    c.setLineWidth(1.2)
    c.line(X(12), Y(22.6), X(20), Y(22.6))
    c.line(X(13.4), Y(24.2), X(18.6), Y(24.2))


def render_certificate_pdf(cert, verify_url):
    """Return the certificate as print-ready PDF bytes (A4 landscape).

    Drawn programmatically — deterministic, no browser screenshot — and laid
    out to mirror the shared HTML artwork in ``certificates/_design.html``:
    corner waves, crest header with the serial pill, gold-trimmed ribbon
    title with laurels, the award text block, signatures around a gold seal,
    the QR verification card and the navy footer band.
    """
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader, simpleSplit
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    ctx = certificate_context(cert, verify_url)
    W, H = landscape(A4)
    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"{ctx['type_name']} — {ctx['student_name']} ({ctx['serial']})")
    c.setAuthor(ctx["institution_name"])
    c.setSubject("Tuition certificate")

    navy = HexColor("#0A2C56")
    navy_dark = HexColor("#072A57")
    blue = HexColor("#164A85")
    green = HexColor("#0E7A54")
    gold = HexColor("#C8A143")
    gold_light = HexColor("#D9B44A")
    muted = HexColor("#41536B")
    white = HexColor("#FFFFFF")
    pale = HexColor("#E8F1FB")
    pale_edge = HexColor("#B9D2EE")

    cx = W / 2.0
    snap = cert.branding_snapshot or {}

    def top(points):
        """A measurement from the top edge (already in points) → PDF y."""
        return H - points

    # ── paper ───────────────────────────────────────────────────────────
    c.setFillColor(white)
    c.rect(0, 0, W, H, stroke=0, fill=1)

    # ── corner waves (top: navy over green, bottom: green over navy) ────
    path = c.beginPath()
    path.moveTo(0, H)
    path.lineTo(175 * mm, H)
    path.curveTo(125 * mm, top(1.2), 70 * mm, top(4.8), 0, top(26.0))
    path.close()
    c.setFillColor(navy)
    c.drawPath(path, stroke=0, fill=1)

    path = c.beginPath()
    path.moveTo(0, top(26.0))
    path.curveTo(70 * mm, top(4.8), 125 * mm, top(1.2), 175 * mm, H)
    path.lineTo(185 * mm, H)
    path.curveTo(130 * mm, top(2.4), 72 * mm, top(7.5), 0, top(34.0))
    path.close()
    c.setFillColor(green)
    c.drawPath(path, stroke=0, fill=1)

    # thin gold pin-line following the top sweep (as on the signed-off artwork)
    c.setStrokeColor(gold)
    c.setLineWidth(0.8)
    pin = c.beginPath()
    pin.moveTo(178 * mm, H)
    pin.curveTo(127 * mm, top(2.4), 72 * mm, top(6.0), 0, top(28.2))
    c.drawPath(pin, stroke=1, fill=0)

    path = c.beginPath()
    path.moveTo(0, 31.2 * mm)
    path.curveTo(90 * mm, 34.4 * mm, 205 * mm, 34.4 * mm, W, 29.0 * mm)
    path.lineTo(W, 24.8 * mm)
    path.curveTo(205 * mm, 30.2 * mm, 90 * mm, 30.2 * mm, 0, 26.8 * mm)
    path.close()
    c.setFillColor(green)
    c.drawPath(path, stroke=0, fill=1)

    path = c.beginPath()
    path.moveTo(0, 26.8 * mm)
    path.curveTo(90 * mm, 30.2 * mm, 205 * mm, 30.2 * mm, W, 24.8 * mm)
    path.lineTo(W, 0)
    path.lineTo(0, 0)
    path.close()
    c.setFillColor(navy)
    c.drawPath(path, stroke=0, fill=1)

    c.setStrokeColor(gold)
    c.setLineWidth(0.8)
    pin = c.beginPath()
    pin.moveTo(0, 31.2 * mm)
    pin.curveTo(90 * mm, 34.4 * mm, 205 * mm, 34.4 * mm, W, 29.0 * mm)
    c.drawPath(pin, stroke=1, fill=0)

    # ── faint graduation cap watermark ─────────────────────────────────
    c.saveState()
    c.setFillColor(navy)
    c.setFillAlpha(0.055)
    gx, gy = 232 * mm, top(122)
    path = c.beginPath()
    path.moveTo(gx, gy + 17 * mm)
    path.lineTo(gx + 27 * mm, gy + 6 * mm)
    path.lineTo(gx, gy - 5 * mm)
    path.lineTo(gx - 27 * mm, gy + 6 * mm)
    path.close()
    c.drawPath(path, stroke=0, fill=1)
    path = c.beginPath()
    path.moveTo(gx - 13 * mm, gy + 2 * mm)
    path.lineTo(gx - 13 * mm, gy - 10 * mm)
    path.curveTo(gx - 13 * mm, gy - 18 * mm, gx + 13 * mm, gy - 18 * mm,
                 gx + 13 * mm, gy - 10 * mm)
    path.lineTo(gx + 13 * mm, gy + 2 * mm)
    path.close()
    c.drawPath(path, stroke=0, fill=1)
    c.restoreState()

    # ── header: crest, institution, serial pill ────────────────────────
    logo = asset_bytes(snap.get("logo") or "")
    text_x = 26 * mm
    if logo:
        try:
            img = ImageReader(BytesIO(logo))
            iw, ih = img.getSize()
            hh = 30 * mm
            ww = hh * (iw / float(ih)) if ih else 30 * mm
            if ww > 33 * mm:
                ww = 33 * mm
                hh = ww * (ih / float(iw))
            c.drawImage(img, 26 * mm, top(10 * mm) - hh, width=ww, height=hh,
                        preserveAspectRatio=True, mask="auto")
            text_x = 26 * mm + ww + 7 * mm
            c.setStrokeColor(HexColor("#B9C8DA"))
            c.setLineWidth(0.9)
            c.line(text_x - 4 * mm, top(12 * mm), text_x - 4 * mm, top(36 * mm))
        except Exception:
            logo = b""

    if not logo:
        # No uploaded logo: use the built-in crest and indent the name past it.
        _draw_default_crest(c, top, navy, gold, gold_light, white, mm)
        text_x = 64 * mm
        c.setStrokeColor(HexColor("#9FB6D2"))
        c.setLineWidth(0.9)
        c.line(text_x - 5 * mm, top(13 * mm), text_x - 5 * mm, top(38 * mm))

    name_size = _fit_size(ctx["institution_name"], "Times-Bold", 26,
                          205 * mm - text_x, minimum=13)
    c.setFillColor(navy)
    c.setFont("Times-Bold", name_size)
    c.drawString(text_x, top(28.5 * mm), ctx["institution_name"])
    if ctx["tagline"]:
        tag_size = _fit_size(ctx["tagline"], "Times-Italic", 10.5,
                             205 * mm - text_x, minimum=7)
        c.setFillColor(muted)
        c.setFont("Times-Italic", tag_size)
        c.drawString(text_x, top(35.5 * mm), ctx["tagline"])

    label = "Serial No: "
    label_w = stringWidth(label, "Helvetica", 8.5)
    serial_w = stringWidth(ctx["serial"], "Helvetica-Bold", 10)
    pill_w = label_w + serial_w + 12 * mm
    pill_h = 13 * mm
    pill_top = 11.5 * mm
    pill_x = 283 * mm - pill_w
    c.setFillColor(white)
    c.setStrokeColor(HexColor("#A7B6C9"))
    c.setLineWidth(0.9)
    c.roundRect(pill_x, top(pill_top + pill_h), pill_w, pill_h, 2.4 * mm,
                stroke=1, fill=1)
    baseline = top(pill_top + pill_h / 2) - 3.0
    c.setFillColor(muted)
    c.setFont("Helvetica", 8.5)
    c.drawString(pill_x + 6 * mm, baseline, label)
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(pill_x + 6 * mm + label_w, baseline, ctx["serial"])

    # ── ribbon title with gold trim and laurels ────────────────────────
    band_l, band_r = 50 * mm, 247 * mm
    band_top = top(42 * mm)
    band_h = 23 * mm
    notch = 5 * mm
    band_ctr = (band_l + band_r) / 2.0

    path = c.beginPath()
    path.moveTo(band_l + notch, band_top)
    path.lineTo(band_r - notch, band_top)
    path.lineTo(band_r, band_top - band_h / 2)
    path.lineTo(band_r - notch, band_top - band_h)
    path.lineTo(band_l + notch, band_top - band_h)
    path.lineTo(band_l, band_top - band_h / 2)
    path.close()
    c.saveState()
    c.clipPath(path, stroke=0, fill=0)
    c.linearGradient(band_l, band_top, band_l, band_top - band_h,
                     (blue, HexColor("#0B3268"), navy_dark),
                     (0, 0.42, 1), extend=True)
    c.restoreState()
    c.setStrokeColor(gold)
    c.setLineWidth(1.1)
    c.drawPath(path, stroke=1, fill=0)
    c.setStrokeColor(gold_light)
    c.setLineWidth(1.0)
    c.line(band_l + notch + 2.5 * mm, band_top - 2.2 * mm,
           band_r - notch - 2.5 * mm, band_top - 2.2 * mm)
    c.line(band_l + notch + 2.5 * mm, band_top - band_h + 2.2 * mm,
           band_r - notch - 2.5 * mm, band_top - band_h + 2.2 * mm)

    # folded ribbon tails behind both ends of the band
    for sign, edge in ((-1, band_l), (1, band_r)):
        outer = edge + sign * 15 * mm
        tail = c.beginPath()
        tail.moveTo(edge, band_top - 0.5 * mm)
        tail.lineTo(outer, band_top - 5 * mm)
        tail.lineTo(outer - sign * 6 * mm, band_top - band_h / 2)
        tail.lineTo(outer, band_top - band_h - 3 * mm)
        tail.lineTo(edge, band_top - band_h + 1 * mm)
        tail.close()
        c.setFillColor(navy_dark)
        c.drawPath(tail, stroke=0, fill=1)

    title_size = _fit_size(ctx["type_name"], "Times-BoldItalic", 34,
                           (band_r - band_l) - 26 * mm, minimum=14)
    c.setFillColor(white)
    c.setFont("Times-BoldItalic", title_size)
    c.drawCentredString(band_ctr, band_top - band_h / 2 - title_size * 0.34,
                        ctx["type_name"])

    def draw_laurel(anchor_x, flip=False):
        c.saveState()
        c.translate(anchor_x, 0)
        if flip:
            c.scale(-1, 1)
        c.setStrokeColor(gold)
        c.setLineWidth(1.5)
        stem = c.beginPath()
        stem.moveTo(-2 * mm, top(66 * mm))
        stem.curveTo(-8 * mm, top(60 * mm), -9 * mm, top(49 * mm),
                     -4 * mm, top(40 * mm))
        c.drawPath(stem, stroke=1, fill=0)
        c.setFillColor(gold_light)
        for lx, ly, angle in ((-6, 62, -30), (-9.5, 57, -55), (-10.5, 51, -80),
                              (-9, 45, -105), (-5.5, 41, -130)):
            c.saveState()
            c.translate(lx * mm, top(ly))
            c.rotate(angle)
            c.ellipse(-3.4 * mm, -1.3 * mm, 3.4 * mm, 1.3 * mm,
                      stroke=0, fill=1)
            c.restoreState()
        c.restoreState()

    draw_laurel(band_l - 1 * mm)
    draw_laurel(band_r + 1 * mm, True)

    # ── award text ─────────────────────────────────────────────────────
    c.setFillColor(navy)
    c.setFont("Times-Roman", 16.5)
    c.drawCentredString(cx, top(76 * mm), "This is to certify that")

    name_size = _fit_size(ctx["student_name"], "Times-BoldItalic", 38,
                          245 * mm, minimum=18)
    c.setFont("Times-BoldItalic", name_size)
    c.drawCentredString(cx, top(89.5 * mm), ctx["student_name"])

    rule_y = top(97 * mm)
    c.setStrokeColor(gold)
    c.setLineWidth(0.9)
    c.line(cx - 95 * mm, rule_y, cx - 4 * mm, rule_y)
    c.line(cx + 4 * mm, rule_y, cx + 95 * mm, rule_y)
    diamond = 2.6 * mm
    path = c.beginPath()
    path.moveTo(cx, rule_y + diamond)
    path.lineTo(cx + diamond, rule_y)
    path.lineTo(cx, rule_y - diamond)
    path.lineTo(cx - diamond, rule_y)
    path.close()
    c.setFillColor(gold)
    c.drawPath(path, stroke=0, fill=1)

    c.setFillColor(navy)
    c.setFont("Times-Roman", 15)
    c.drawCentredString(cx, top(105.5 * mm),
                        "has successfully completed the tuition programme in")

    subject_size = _fit_size(ctx["subject_name"], "Times-Bold", 26,
                             225 * mm, minimum=12)
    c.setFont("Times-Bold", subject_size)
    c.drawCentredString(cx, top(116 * mm), ctx["subject_name"])

    statement = " ".join((ctx["statement"] or "").split())
    lines = simpleSplit(statement, "Times-Italic", 12.5, 235 * mm)[:2]
    c.setFillColor(muted)
    c.setFont("Times-Italic", 12.5)
    line_y = top(126.5 * mm)
    for line in lines:
        c.drawCentredString(cx, line_y, line)
        line_y -= 5.6 * mm

    # awarded-on pill
    award_date = ctx["award_date"]
    label = "Awarded on: "
    value = f"{_ordinal(award_date.day)} {award_date.strftime('%B %Y')}"
    label_w = stringWidth(label, "Times-Roman", 12)
    value_w = stringWidth(value, "Times-Bold", 12)
    pill_w = label_w + value_w + 20 * mm
    pill_h = 9.6 * mm
    pill_bottom = top(141 * mm)
    c.setFillColor(pale)
    c.setStrokeColor(pale_edge)
    c.setLineWidth(0.8)
    c.roundRect(cx - pill_w / 2, pill_bottom, pill_w, pill_h, 1.8 * mm,
                stroke=1, fill=1)
    text_x = cx - (label_w + value_w) / 2
    text_y = pill_bottom + pill_h / 2 - 3.4
    c.setFillColor(navy)
    c.setFont("Times-Roman", 12)
    c.drawString(text_x, text_y, label)
    c.setFont("Times-Bold", 12)
    c.drawString(text_x + label_w, text_y, value)

    # ── signatures: Head of Tuition (left) · Programme Director (right) ─
    line_y = top(160 * mm)
    for idx, sig_x in ((0, 64 * mm), (1, 218 * mm)):
        sig = ctx["signatories"][idx]
        if sig["signature_uri"]:
            try:
                raw = base64.b64decode(sig["signature_uri"].split(",", 1)[1])
                img = ImageReader(BytesIO(raw))
                iw, ih = img.getSize()
                hh = 12 * mm
                ww = min(hh * (iw / float(ih)) if ih else 32 * mm, 38 * mm)
                c.drawImage(img, sig_x - ww / 2, line_y + 2.2 * mm,
                            width=ww, height=hh, preserveAspectRatio=True,
                            mask="auto")
            except Exception:
                pass
        c.setStrokeColor(navy)
        c.setLineWidth(1.1)
        c.line(sig_x - 27 * mm, line_y, sig_x + 27 * mm, line_y)
        label_size = _fit_size(sig["label"], "Times-Bold", 11.4, 56 * mm,
                               minimum=8)
        c.setFillColor(navy)
        c.setFont("Times-Bold", label_size)
        c.drawCentredString(sig_x, top(167 * mm), sig["label"])
        if sig["role"]:
            role_size = _fit_size(sig["role"], "Times-Roman", 9.6, 56 * mm,
                                  minimum=7.5)
            c.setFillColor(HexColor("#2F4459"))
            c.setFont("Times-Roman", role_size)
            c.drawCentredString(sig_x, top(172.4 * mm), sig["role"])

    # ── gold seal (uploaded seal wins, otherwise the drawn crest) ───────
    seal_cx, seal_cy = cx, top(164.5 * mm)
    seal_r = 13 * mm
    seal = asset_bytes(snap.get("seal") or "")
    if seal:
        try:
            img = ImageReader(BytesIO(seal))
            c.drawImage(img, seal_cx - seal_r, seal_cy - seal_r,
                        width=2 * seal_r, height=2 * seal_r,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            seal = b""
    if not seal:
        c.setFillColor(navy_dark)
        for sign in (-1, 1):
            ribbon = c.beginPath()
            ribbon.moveTo(seal_cx + sign * 6 * mm, seal_cy - 10 * mm)
            ribbon.lineTo(seal_cx + sign * 16 * mm, 28 * mm)
            ribbon.lineTo(seal_cx + sign * 4 * mm, 32 * mm)
            ribbon.lineTo(seal_cx + sign * 1 * mm, seal_cy - 9 * mm)
            ribbon.close()
            c.drawPath(ribbon, stroke=0, fill=1)

        c.saveState()
        disc = c.beginPath()
        disc.circle(seal_cx, seal_cy, seal_r)
        c.clipPath(disc, stroke=0, fill=0)
        c.linearGradient(seal_cx - seal_r, seal_cy + seal_r,
                         seal_cx - seal_r, seal_cy - seal_r,
                         (HexColor("#F3DE9A"), gold_light,
                          HexColor("#B8862A")), (0, 0.38, 1), extend=True)
        c.restoreState()
        c.setStrokeColor(HexColor("#A97B22"))
        c.setLineWidth(1.8)
        c.circle(seal_cx, seal_cy, seal_r, stroke=1, fill=0)
        c.setStrokeColor(HexColor("#FFF3C9"))
        c.setLineWidth(0.8)
        c.setDash(1.2, 1.6)
        c.circle(seal_cx, seal_cy, seal_r * 0.84, stroke=1, fill=0)
        c.setDash()

        glyph = HexColor("#6B4A0F")
        c.setFillColor(glyph)
        cap_y = seal_cy + 5 * mm
        path = c.beginPath()
        path.moveTo(seal_cx, cap_y + 3 * mm)
        path.lineTo(seal_cx + 8 * mm, cap_y)
        path.lineTo(seal_cx, cap_y - 3 * mm)
        path.lineTo(seal_cx - 8 * mm, cap_y)
        path.close()
        c.drawPath(path, stroke=0, fill=1)
        path = c.beginPath()
        path.moveTo(seal_cx - 4.5 * mm, cap_y - 1.5 * mm)
        path.lineTo(seal_cx - 4.5 * mm, cap_y - 6 * mm)
        path.curveTo(seal_cx - 4.5 * mm, cap_y - 9 * mm,
                     seal_cx + 4.5 * mm, cap_y - 9 * mm,
                     seal_cx + 4.5 * mm, cap_y - 6 * mm)
        path.lineTo(seal_cx + 4.5 * mm, cap_y - 1.5 * mm)
        path.close()
        c.drawPath(path, stroke=0, fill=1)
        c.setStrokeColor(glyph)
        c.setLineWidth(1.2)
        c.line(seal_cx + 8 * mm, cap_y, seal_cx + 8 * mm, cap_y - 7 * mm)
        c.circle(seal_cx + 8 * mm, cap_y - 8 * mm, 1.3 * mm, stroke=0, fill=1)

    # ── QR verification card ──────────────────────────────────────────
    if ctx["verify_url"]:
        card_x, card_top = 252 * mm, 141 * mm
        card_w, card_h = 32 * mm, 40 * mm
        card_bottom = top(card_top + card_h)
        c.setFillColor(white)
        c.setStrokeColor(navy)
        c.setLineWidth(0.9)
        c.roundRect(card_x, card_bottom, card_w, card_h, 1.6 * mm,
                    stroke=1, fill=1)
        qr_size = 25 * mm
        bar_h = 10 * mm
        try:
            qimg = ImageReader(BytesIO(qr_png_bytes(ctx["verify_url"], 6)))
            c.drawImage(qimg, card_x + (card_w - qr_size) / 2,
                        card_bottom + bar_h + 2 * mm,
                        width=qr_size, height=qr_size,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            pass
        c.setFillColor(navy)
        c.roundRect(card_x, card_bottom, card_w, bar_h, 1.6 * mm,
                    stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica", 4.8)
        c.drawCentredString(card_x + card_w / 2,
                            card_bottom + bar_h - 4.0 * mm,
                            "Verify this certificate")
        c.drawCentredString(card_x + card_w / 2,
                            card_bottom + bar_h - 7.0 * mm,
                            "using the QR code")

    # ── footer band text ──────────────────────────────────────────────
    c.setFillColor(white)
    c.setFont("Times-Bold", 12)
    c.drawString(26 * mm, 17.5 * mm, ctx["institution_name"])
    if ctx["location"]:
        c.setFillColor(HexColor("#D3E1F2"))
        c.setFont("Times-Roman", 9.5)
        c.drawString(26 * mm, 11.5 * mm, ctx["location"])
    if ctx["tagline"]:
        c.setFillColor(HexColor("#E7EFF9"))
        c.setFont("Times-Italic", 9.5)
        c.drawRightString(W - 26 * mm, 15 * mm, ctx["tagline"])

    # ── revoked overlay ───────────────────────────────────────────────
    if cert.status == "revoked":
        c.saveState()
        c.translate(cx, H / 2.0)
        c.rotate(22)
        c.setFillColor(HexColor("#BE123C"))
        c.setFillAlpha(0.22)
        c.setFont("Helvetica-Bold", 92)
        c.drawCentredString(0, -30, "REVOKED")
        c.restoreState()

    c.showPage()
    c.save()
    return buf.getvalue()
