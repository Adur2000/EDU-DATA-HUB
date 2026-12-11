"""Sidebar icon set — one outline family (Lucide geometry), inline SVG.

The portal sidebar used mixed-colour emoji, which cannot share a stroke
weight, size or colour. Nav items now carry a slug (``"home"``,
``"bell"``…) and this tag renders it as an inline SVG that inherits
``currentColor``, so active/hover/locked states colour themselves.

Unknown slugs fall back to the raw glyph, so a nav item added before its
icon exists still renders something readable instead of a blank square.
"""

from django import template
from django.utils.safestring import mark_safe

register = template.Library()

_SVG = (
    '<svg class="ps-ic" viewBox="0 0 24 24" width="20" height="20" fill="none" '
    'stroke="currentColor" stroke-width="1.75" stroke-linecap="round" '
    'stroke-linejoin="round" aria-hidden="true" focusable="false">{}</svg>'
)

ICONS = {
    # FunZone staff recreation
    "gamepad": '<path d="M6 11h4M8 9v4M15 11h.01M18 13h.01"/>'
               '<path d="M17.3 5H6.7A4.7 4.7 0 0 0 2 9.7v4.6A4.7 4.7 0 0 0 '
               '6.7 19h10.6a4.7 4.7 0 0 0 4.7-4.7V9.7A4.7 4.7 0 0 0 17.3 5z"/>',
    # Overview
    "home": '<path d="M3 10.6 12 3l9 7.6"/><path d="M5.5 9.6V21h13V9.6"/>'
            '<path d="M9.8 21v-6h4.4v6"/>',
    # Store desk — goods leaving the store, not a glyph fallback.
    "upload": '<path d="M12 16.5V4.2"/><path d="m7.2 8.8 4.8-4.6 4.8 4.6"/>'
              '<path d="M4.5 15.5v3.3a1.7 1.7 0 0 0 1.7 1.7h11.6a1.7 1.7 0 0 0 1.7-1.7v-3.3"/>',
    "bell": '<path d="M18 8.5a6 6 0 1 0-12 0c0 6.5-2.6 6.5-2.6 8.5h17.2c0-2-2.6-2-2.6-8.5"/>'
            '<path d="M10.2 20.4a2 2 0 0 0 3.6 0"/>',
    # Academics
    "users": '<path d="M16.5 21v-1.8a3.7 3.7 0 0 0-3.7-3.7H6.2A3.7 3.7 0 0 0 2.5 19.2V21"/>'
             '<circle cx="9.5" cy="7.5" r="3.7"/>'
             '<path d="M21.5 21v-1.8a3.7 3.7 0 0 0-2.8-3.6"/>'
             '<path d="M15.6 3.9a3.7 3.7 0 0 1 0 7.2"/>',
    "pencil": '<path d="M12 20.5h8.5"/><path d="M16.9 3.6a2.2 2.2 0 0 1 3.1 3.1L7.4 19.3 '
              '3.5 20.4l1.1-3.9Z"/>',
    "chart": '<path d="M3.5 3.5v17h17"/><path d="M7.5 16.5v3"/><path d="M12 10.5v9"/>'
             '<path d="M16.5 6.5v13"/>',
    "file": '<path d="M14.2 2.8H6.8a2 2 0 0 0-2 2v14.4a2 2 0 0 0 2 2h10.4a2 2 0 0 0 2-2V7.6Z"/>'
            '<path d="M14.2 2.8v4.8h4.8"/><path d="M8.6 13h6.8"/><path d="M8.6 16.8h4.4"/>',
    "clipboard": '<rect x="8" y="2.8" width="8" height="3.6" rx="1.2"/>'
                 '<path d="M16 4.6h2a1.8 1.8 0 0 1 1.8 1.8v13.2a1.8 1.8 0 0 1-1.8 1.8H6'
                 'a1.8 1.8 0 0 1-1.8-1.8V6.4A1.8 1.8 0 0 1 6 4.6h2"/>'
                 '<path d="M9 12h6"/><path d="M9 16h6"/>',
    "calendar": '<rect x="3.2" y="4.6" width="17.6" height="16.6" rx="2"/>'
                '<path d="M16 2.8v3.6"/><path d="M8 2.8v3.6"/><path d="M3.2 10.2h17.6"/>',
    "book": '<path d="M2.8 3.6h5.4a3.6 3.6 0 0 1 3.6 3.6v13.2a2.7 2.7 0 0 0-2.7-2.7H2.8Z"/>'
            '<path d="M21.2 3.6h-5.4a3.6 3.6 0 0 0-3.6 3.6v13.2a2.7 2.7 0 0 1 2.7-2.7h6.3Z"/>',
    "trending": '<path d="m3.2 16.8 5.6-5.6 4 4 7.6-7.6"/><path d="M16.6 7.6h4.2v4.2"/>',
    # Attendance
    "check-circle": '<path d="M21.6 11.3v.9a9.6 9.6 0 1 1-5.7-8.8"/>'
                    '<path d="m8.6 11.3 3 3 9-9"/>',
    # School life
    "mail": '<rect x="2.6" y="4.6" width="18.8" height="14.8" rx="2"/>'
            '<path d="m21.4 6.8-9.4 5.8-9.4-5.8"/>',
    "news": '<path d="M4.3 21.2h14.4a2 2 0 0 0 2-2V3.6a1.8 1.8 0 0 0-1.8-1.8H8.1'
            'a1.8 1.8 0 0 0-1.8 1.8v16.2a1.8 1.8 0 0 1-3.6 0V9.2h3.6"/>'
            '<path d="M18 14.4h-7.2"/><path d="M15 18h-4.2"/><path d="M10.8 6h7.2v4.2h-7.2Z"/>',
    "heart": '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8Z"/>',
    "bed": '<path d="M2.8 20.4V9.2h18.4v11.2"/><path d="M2.8 14.4h18.4"/><path d="M6.4 9.2V6.4a2 2 0 0 1 2-2h7.2a2 2 0 0 1 2 2v2.8"/>'
           '<path d="M2.8 20.4v-2"/><path d="M21.2 20.4v-2"/>',
    "factory": '<path d="M3 21V9l5 3V9l5 3V9l5 3V3h3v18Z"/><path d="M3 21h18"/><path d="M7 17h2"/><path d="M12 17h2"/><path d="M17 17h2"/>',
    "trophy": '<path d="M7 4.4h10v5.2a5 5 0 0 1-10 0Z"/>'
              '<path d="M7 6.2H4.8a2.4 2.4 0 0 0 0 4.8H7"/>'
              '<path d="M17 6.2h2.2a2.4 2.4 0 0 1 0 4.8H17"/>'
              '<path d="M12 14.6v4.2"/><path d="M8.6 21h6.8"/>',
    "scale": '<path d="M12 3.2v17.4"/><path d="M5.2 6.4h13.6"/>'
             '<path d="m5.2 6.4-2.6 6.2h5.2Z"/><path d="m18.8 6.4-2.6 6.2h5.2Z"/>',
    "library": '<path d="M4.2 19.4a2.4 2.4 0 0 1 2.4-2.4h13"/>'
               '<path d="M6.6 3.2h13v18h-13a2.4 2.4 0 0 1-2.4-2.4V5.6a2.4 2.4 0 0 1 2.4-2.4Z"/>'
               '<path d="M9.4 7.2h7.2"/>',
    # Staff and account
    "briefcase": '<rect x="2.6" y="7.2" width="18.8" height="13.2" rx="2"/>'
                 '<path d="M15.6 7.2V5.4a1.8 1.8 0 0 0-1.8-1.8h-3.6a1.8 1.8 0 0 0-1.8 1.8v1.8"/>'
                 '<path d="M2.6 12.4h18.8"/>',
    "settings": '<path d="M4 20.4v-6.8"/><path d="M4 9.6V3.6"/><path d="M12 20.4v-8.8"/>'
                '<path d="M12 7.6V3.6"/><path d="M20 20.4v-4.8"/><path d="M20 11.6V3.6"/>'
                '<path d="M1.6 13.6H6.4"/><path d="M9.6 7.6h4.8"/><path d="M17.6 15.6h4.8"/>',
    # Transport
    "bus": '<rect x="3.2" y="4.2" width="17.6" height="12.6" rx="2"/>'
           '<path d="M3.2 11h17.6"/><path d="M7 16.8v3"/><path d="M17 16.8v3"/>'
           '<circle cx="7.6" cy="13.8" r=".9"/><circle cx="16.4" cy="13.8" r=".9"/>',
    "menu": '<path d="M4 6.5h16"/><path d="M4 12h16"/><path d="M4 17.5h16"/>',
    "lock": '<rect x="4.6" y="10.4" width="14.8" height="10.2" rx="2"/>'
            '<path d="M8.2 10.4V7.6a3.8 3.8 0 0 1 7.6 0v2.8"/>',
    # Fees / account
    "wallet": '<rect x="3.2" y="6.2" width="17.6" height="13.6" rx="2.4"/>'
              '<path d="M3.2 10.6h17.6"/><path d="M16.2 15.4h2.4"/>',
    "user": '<circle cx="12" cy="8" r="3.8"/>'
            '<path d="M4.8 20.6a7.2 7.2 0 0 1 14.4 0"/>',
}


@register.simple_tag
def nav_icon(name):
    """Inline SVG for a nav slug, or the raw glyph for un-migrated items."""
    key = (name or "").strip()
    if key in ICONS:
        return mark_safe(_SVG.format(ICONS[key]))
    if not key:
        return ""
    return mark_safe(f'<span class="ps-emoji" aria-hidden="true">{key}</span>')
