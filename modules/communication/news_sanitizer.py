"""Education News Centre — input hygiene.

Pasted copy (Mode B), external links (Mode C) and official circulars
(Mode D) are all untrusted input. Every article body passes through
``sanitize_html`` before it is stored, so templates can render ``|safe``
without opening a stored-XSS hole; headlines, summaries and tags are
reduced to plain text; source URLs are restricted to http(s).

No third-party dependency is used — the whitelist parser below is
deliberately small and conservative: unknown tags are dropped (their
text is kept), unknown attributes are dropped, and anything that can
execute (script/style/iframe/object/embed/form/svg/math) is dropped
together with everything inside it.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
from urllib.parse import urlparse

#: Tags a story may contain. Headings, structure and basic emphasis only.
ALLOWED_TAGS = frozenset({
    "p", "br", "hr",
    "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li",
    "strong", "b", "em", "i", "u", "s", "strike", "sub", "sup",
    "blockquote", "pre", "code",
    "a", "span",
    "figure", "figcaption",
})

#: Elements dropped together with everything they contain.
DROP_WITH_CONTENT = frozenset({
    "script", "style", "iframe", "object", "embed", "form", "input",
    "button", "select", "option", "textarea", "svg", "math", "template",
    "noscript", "video", "audio", "canvas", "applet", "frame", "frameset",
})

#: Per-tag attributes that survive. Everything else is discarded.
ALLOWED_ATTRS = {
    "a": ("href", "title"),
}

#: URL schemes a link may use. ``javascript:``/``data:`` never pass.
SAFE_SCHEMES = ("http", "https", "mailto")

#: Attachment policy for official circulars / reports.
ATTACHMENT_EXTENSIONS = (".pdf", ".doc", ".docx", ".xls", ".xlsx",
                         ".ppt", ".pptx", ".txt", ".csv",
                         ".png", ".jpg", ".jpeg", ".webp")
MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024  # 8 MB


def safe_href(url: str) -> str:
    """Return the URL only when it uses an allowed scheme (or is relative)."""
    raw = (url or "").strip().replace("\x00", "")
    if not raw:
        return ""
    if raw.startswith("/") or raw.startswith("#"):
        return raw
    parsed = urlparse(raw)
    if not parsed.scheme:
        # scheme-relative or bare domain → force https
        return f"https://{raw}" if "//" not in raw[:2] else f"https:{raw}"
    if parsed.scheme.lower() not in SAFE_SCHEMES:
        return ""
    if parsed.scheme.lower() == "mailto" and any(c in raw for c in (" ", "\n", "\r")):
        return ""
    return raw


def safe_source_url(url: str) -> str:
    """Public-facing validation for the 'original article URL' field."""
    raw = (url or "").strip().replace("\x00", "")
    if not raw:
        return ""
    if any(c in raw for c in ("\n", "\r", "<", ">", '"', "'")):
        return ""
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return ""
    if not parsed.netloc:
        return ""
    return raw[:500]


def plain_text(value: str, max_length: int | None = None) -> str:
    """Strip every tag and collapse whitespace — for headline/summary/tags."""
    import html as _html
    from django.utils.html import strip_tags
    result = _html.unescape(strip_tags(str(value or "")))
    result = " ".join(result.split())
    if max_length is not None:
        result = result[:max_length]
    return result


class _WhitelistCleaner(HTMLParser):
    """Rebuilds the input from an allow-list — never passes raw input through."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self.skip_depth = 0

    # ── events ────────────────────────────────────────────────────────
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag == "br":
            self.out.append("<br>")
            return
        if tag == "hr":
            self.out.append("<hr>")
            return
        if tag not in ALLOWED_TAGS:
            return
        kept = []
        for name, value in attrs:
            name = (name or "").lower()
            if name not in ALLOWED_ATTRS.get(tag, ()):
                continue
            if name == "href":
                value = safe_href(value or "")
                if not value:
                    continue
            kept.append((name, value or ""))
        attr_txt = "".join(f' {n}="{escape(v, quote=True)}"' for n, v in kept)
        if tag == "a":
            attr_txt += ' rel="noopener noreferrer" target="_blank"'
        self.out.append(f"<{tag}{attr_txt}>")
        if tag not in ("br", "hr", "img"):
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in ("br", "hr"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag not in ALLOWED_TAGS:
            return
        if tag in self.stack:
            while self.stack:
                open_tag = self.stack.pop()
                self.out.append(f"</{open_tag}>")
                if open_tag == tag:
                    break

    def handle_data(self, data):
        if self.skip_depth:
            return
        # convert_charrefs=True → entities arrive here already decoded, so
        # escaping the text re-encodes them safely.
        self.out.append(escape(data))


def sanitize_html(raw: str) -> str:
    """Allow-list clean an article body. Safe to render with ``|safe``."""
    if not raw:
        return ""
    cleaner = _WhitelistCleaner()
    try:
        cleaner.feed(str(raw))
        cleaner.close()
    except Exception:
        # A parser blow-up must never store unfiltered markup.
        from django.utils.html import strip_tags
        return f"<p>{escape(strip_tags(str(raw)))}</p>"
    while cleaner.stack:
        cleaner.out.append(f"</{cleaner.stack.pop()}>")
    return "".join(cleaner.out).strip()


def validate_attachment(uploaded) -> str | None:
    """Return an error message when the upload is not acceptable, else None."""
    if uploaded is None:
        return None
    name = (getattr(uploaded, "name", "") or "").lower()
    if not name.endswith(ATTACHMENT_EXTENSIONS):
        return "Attachment must be a PDF, Office document, text/CSV file or image."
    size = getattr(uploaded, "size", 0) or 0
    if size > MAX_ATTACHMENT_BYTES:
        return "Attachment is too large (8 MB maximum)."
    return None


def validate_featured_image(uploaded) -> str | None:
    """Reject non-images and oversized pictures before they reach MEDIA_ROOT."""
    if uploaded is None:
        return None
    name = (getattr(uploaded, "name", "") or "").lower()
    if not name.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
        return "Featured image must be a PNG, JPG, GIF or WEBP file."
    size = getattr(uploaded, "size", 0) or 0
    if size > 4 * 1024 * 1024:
        return "Featured image is too large (4 MB maximum)."
    content_type = getattr(uploaded, "content_type", "") or ""
    if content_type and not content_type.startswith("image/"):
        return "Featured image must be an image file."
    return None
