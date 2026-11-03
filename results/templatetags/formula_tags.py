"""Small, dependency-free formula renderer for assessment text.

Tutors write maths and chemistry the way they would on paper, and the
template turns it into real sub/superscripts instead of showing the raw
markers. Everything is HTML-escaped *first*, so nothing a tutor types can
inject markup.

Notation
--------
``H_2O``          → H₂O            (digit subscripts anywhere)
``x^2``           → x²             (digit superscripts anywhere)
``_{...}``/``^{...}`` → explicit sub/superscript for anything else
``\\frac{a}{b}``   → a proper stacked fraction
``\\sqrt{x}``      → √(x)
``->``            → →

Only digits are auto-converted for bare ``_``/``^`` so ordinary words like
``student_name`` are left alone; anything more complex uses braces.
"""

import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

_FRAC = re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}")
_SQRT = re.compile(r"\\sqrt\{([^{}]*)\}")
# Braced form first, then a single digit for the shorthand.
_SUP = re.compile(r"\^\{([^{}]*)\}|\^(\d)")
_SUB = re.compile(r"_\{([^{}]*)\}|_(\d)")


def render_formula(value):
    """Escape and convert one piece of tutor-authored text."""
    text = escape(str(value or ""))
    text = _FRAC.sub(
        r'<span class="frm-frac"><span class="frm-num">\1</span>'
        r'<span class="frm-den">\2</span></span>',
        text,
    )
    text = _SQRT.sub(r"√(\1)", text)
    text = _SUP.sub(lambda m: f"<sup>{m.group(1) or m.group(2)}</sup>", text)
    text = _SUB.sub(lambda m: f"<sub>{m.group(1) or m.group(2)}</sub>", text)
    # '>' is escaped to &gt; before this point; the reversible arrow goes
    # first so the plain arrow cannot eat it.
    text = text.replace("&lt;-&gt;", "↔").replace("-&gt;", "→")
    text = text.replace("\r\n", "\n").replace("\n", "<br>")
    return mark_safe(text)


@register.filter(name="formula")
def formula(value):
    return render_formula(value)
