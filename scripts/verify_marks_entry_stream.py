"""Live verification: Stream filter on Marks Entry (admin + teacher).

Run with:  DJANGO_DEBUG=True .venv/bin/python scripts/verify_marks_entry_stream.py
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client  # noqa: E402
from django.urls import reverse  # noqa: E402

from results.models import School, SchoolClass, Stream, User  # noqa: E402

failures = []


def check(label, cond):
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        failures.append(label)


def class_option_ids(body):
    """Ids appearing as option values inside the class dropdown only."""
    m = re.search(r'id="classSel".*?</select>', body, re.S)
    if not m:
        return set()
    return set(re.findall(r'<option value="(\d+)"', m.group(0)))


def class_labels(body):
    """The class dropdown HTML block (option labels included)."""
    m = re.search(r'id="classSel".*?</select>', body, re.S)
    return m.group(0) if m else ""


school = School.objects.first()
admin = User.objects.filter(role="admin", school=school).first() or User.objects.filter(
    is_superuser=True
).first()
check("admin user available", admin is not None)

streams = list(Stream.objects.filter(school=school).order_by("name"))
classes = list(
    SchoolClass.objects.filter(school=school).exclude(stream=None).order_by("pk")
)
check("school has streams with classes", bool(streams) and bool(classes))

c = Client()
c.force_login(admin)

# ── 1. Admin marks entry: base page renders and includes the stream filter ──
url = reverse("admin_marks_entry")
r = c.get(url)
check("admin marks entry renders 200", r.status_code == 200)
body = r.content.decode()
check("admin page has Stream selector", 'name="stream"' in body)
check("admin page has All streams option", "All streams" in body)

# ── 2. Stream filter narrows the class dropdown server-side ──
stream = streams[0] if streams else None
if stream is not None:
    r = c.get(url + f"?stream={stream.pk}")
    shown = class_option_ids(r.content.decode())
    in_stream = {
        str(i)
        for i in SchoolClass.objects.filter(school=school, stream=stream).values_list(
            "id", flat=True
        )
    }
    check("stream filter narrows admin class list", shown == in_stream)
    check(
        "admin class options show stream suffix",
        (f"· {stream.name}" in class_labels(r.content.decode())) if in_stream else True,
    )

# ── 3. Teacher marks entry: same filter, scoped to their assignments ──
teacher_user = (
    User.objects.filter(role="teacher", school=school)
    .exclude(teacher__isnull=True)
    .select_related("teacher")
    .first()
    or User.objects.filter(teacher__isnull=False, school=school).first()
)
if teacher_user is None:
    teacher_user = admin
    print("note no real teacher account — using admin for the teacher view check")

turl = reverse("teacher_marks_entry")
c.force_login(teacher_user)
r = c.get(turl)
check("teacher marks entry renders 200", r.status_code == 200)
body = r.content.decode()
check("teacher page has Stream selector", 'name="stream"' in body)
check("teacher page has All streams option", "All streams" in body)

if stream is not None:
    r = c.get(turl + f"?stream={stream.pk}")
    check("teacher stream-filtered page renders 200", r.status_code == 200)
    # The class dropdown must never contain an out-of-stream class id.
    shown = class_option_ids(r.content.decode())
    outside = {
        str(i)
        for i in SchoolClass.objects.filter(school=school)
        .exclude(stream=stream)
        .values_list("id", flat=True)
    }
    check("teacher stream filter never shows out-of-stream classes", not (shown & outside))

# ── 4. Class labels display their stream ──
r = c.get(turl)
labels = class_labels(r.content.decode())
shown_ids = class_option_ids(r.content.decode())
suffix_shown = any(
    f"· {k.stream.name}" in labels
    for k in classes
    if k.stream and str(k.id) in shown_ids
)
check("class options display stream suffix", suffix_shown)

print("\nRESULT:", "ALL OK" if not failures else f"{len(failures)} FAILURES")
sys.exit(1 if failures else 0)
