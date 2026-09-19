"""Markdown rendering for documentation articles.

Renders trusted Control Tower content with the full Markdown feature set,
then strips dangerous tags (script/iframe/object, on* handlers, javascript:
URLs) as defence-in-depth — the same editor is shared by admins, so nothing
raw ever reaches school users unescaped.
"""
import markdown
from django.utils.safestring import mark_safe

_ALLOWED_TAGS = [
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "a", "b", "strong", "i", "em",
    "ul", "ol", "li", "blockquote", "code", "pre", "hr", "br", "img", "span",
    "div", "table", "thead", "tbody", "tr", "th", "td", "sup", "sub",
]
_ALLOWED_ATTRS = {
    "a": ["href", "title"],
    "img": ["src", "alt", "title"],
    "th": ["align"],
    "td": ["align"],
}


def _sanitize(html):
    try:
        import bleach

        return bleach.clean(
            html, tags=_ALLOWED_TAGS, attributes=_ALLOWED_ATTRS, strip=True
        )
    except ImportError:
        # bleach is optional; fall back to removing the clearly dangerous bits.
        import re

        html = re.sub(r"<\s*(script|iframe|object|embed|form)[^>]*>.*?<\s*/\s*\1\s*>",
                      "", html, flags=re.IGNORECASE | re.DOTALL)
        html = re.sub(r"\son\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", html,
                      flags=re.IGNORECASE)
        html = re.sub(r"(href|src)\s*=\s*(\"|')\s*javascript:[^\"']*\2", r"\1=\"#\"",
                      html, flags=re.IGNORECASE)
        return html


def render_markdown(text):
    """Markdown -> safe HTML with tables, code fences and TOC support."""
    md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "nl2br"])
    html = md.convert(text or "")
    return mark_safe(_sanitize(html))


def extract_headings(text):
    """Return [(level, title)] for the TOC sidebar."""
    import re

    headings = []
    for line in (text or "").splitlines():
        match = re.match(r"^(#{1,4})\s+(.+?)\s*#*$", line.strip())
        if match:
            headings.append((len(match.group(1)), match.group(2).strip()))
    return headings
