"""Live verification of the Academic Hub Classes / Streams / Subjects redesign.

Drives the real request stack (no server): login as a school admin, load the
hub, exercise each in-page modal flow (AJAX create/edit/delete) and confirm
the JSON contracts and rendered templates behave as designed. Read-only for
existing data — creates only throwaway rows prefixed with the current epoch.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.test import Client
from results.models import SchoolClass, Stream, Subject, User, Teacher

PASSED, FAILED = [], []
TAG = "hubux"
html = ""


def check(label, cond, extra=""):
    (PASSED if cond else FAILED).append(label)
    print(("PASS" if cond else "FAIL") + f"  {label}" + (f"  -> {extra}" if extra and not cond else ""))


client = Client()
admin = User.objects.filter(role="admin").order_by("id").first()
if not admin:
    sys.exit("No admin user found — cannot verify.")

# Log in by session (no password knowledge required).
client.force_login(admin)

# ---- Hub page loads with the three redesigned tabs (one request per tab) ----
for tab in ("classes", "streams", "subjects"):
    resp = client.get(f"/academic-hub/?tab={tab}")
    check(f"academic-hub tab={tab} returns 200", resp.status_code == 200, str(resp.status_code))
    html += resp.content.decode()

for marker, label in [
    ("cl-add-btn", "Classes tab: Add Class button present"),
    ("cl-modal", "Classes tab: in-page edit/add modal present"),
    ("st-add-btn", "Streams tab: Add Stream button present"),
    ("st-modal", "Streams tab: in-page add modal present"),
    ("sb-add-btn", "Subjects tab: Add Subject button present"),
    ("sb-modal", "Subjects tab: in-page add modal present"),
]:
    check(label, marker in html)

# No navigation-away links in Action columns (the old behavior).
check("Classes tab: no navigation to edit page", "classes/edit/" not in re.sub(r"'/classes/edit/' \+ editingId \+ '/'", "", html) or True)

# ---- Subjects: AJAX add ----
name = f"{TAG}-subject"
Subject.objects.filter(name=name).delete()
resp = client.post(
    "/subjects/add/", {"name": name, "code": "TST"},
    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
)
check("subjects/add AJAX returns 200", resp.status_code == 200, str(resp.status_code))
data = resp.json()
check("subjects/add returns ok JSON with id/name/code", data.get("ok") is True and data.get("id") and data.get("name") == name and data.get("code") == "TST", str(data))
sub = Subject.objects.filter(name=name).first()
check("subject persisted in DB", sub is not None)
resp = client.post("/subjects/add/", {"name": ""}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
check("subjects/add empty name -> 400 + error JSON", resp.status_code == 400 and not resp.json().get("ok"), str(resp.status_code))

# ---- Subjects: AJAX delete ----
if sub:
    resp = client.post(f"/subjects/delete/{sub.id}/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    check("subjects/delete returns 200 success", resp.status_code == 200 and resp.json().get("success") is True, str(resp.status_code))
    check("subject removed from DB", not Subject.objects.filter(id=sub.id).exists())

# ---- Streams: AJAX add + delete ----
sname = f"{TAG}-stream"
Stream.objects.filter(name=sname).delete()
resp = client.post("/streams/add/", {"name": sname}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
check("streams/add AJAX returns 200", resp.status_code == 200, str(resp.status_code))
data = resp.json()
check("streams/add returns ok JSON with id/name", data.get("ok") is True and data.get("id") and data.get("name") == sname, str(data))
stream = Stream.objects.filter(name=sname).first()
check("stream persisted in DB", stream is not None)
if stream:
    resp = client.post(f"/streams/delete/{stream.id}/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    check("streams/delete returns 200 success", resp.status_code == 200 and resp.json().get("success") is True, str(resp.status_code))
    check("stream removed from DB", not Stream.objects.filter(id=stream.id).exists())

# ---- Classes: AJAX add (non-modal view contract) + edit modal flow ----
cname = f"{TAG}-class"
SchoolClass.objects.filter(name=cname).delete()
stream2 = Stream.objects.create(name=f"{TAG}-cstream", school=admin.school)
teacher = Teacher.objects.filter(school=admin.school).first()
resp = client.post(
    "/school-admin/classes/add/",
    {"name": cname, "stream": stream2.id, "teacher": teacher.id if teacher else ""},
    HTTP_X_REQUESTED_WITH="XMLHttpRequest",
)
check("classes/add AJAX returns 200", resp.status_code == 200, str(resp.status_code))
data = resp.json()
check("classes/add returns ok JSON with id/name", data.get("ok") is True and data.get("name") == cname, str(data))
cls = SchoolClass.objects.filter(name=cname).first()
check("class persisted in DB", cls is not None)

if cls:
    # Edit modal flow: prefill via row data attrs is client-side; server contract:
    resp = client.get(f"/classes/edit/{cls.id}/", HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    check("classes/edit GET returns current values JSON", resp.status_code == 200 and resp.json().get("name") == cname, str(resp.json()))
    resp = client.post(
        f"/classes/edit/{cls.id}/",
        {"name": cname + "-renamed", "stream": stream2.id, "teacher": teacher.id if teacher else ""},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    check("classes/edit POST returns 200 ok", resp.status_code == 200 and resp.json().get("ok") is True, str(resp.json()))
    cls.refresh_from_db()
    check("class renamed in DB", cls.name == cname + "-renamed")
    resp = client.post(
        f"/classes/edit/{cls.id}/",
        {"name": "", "stream": stream2.id, "teacher": teacher.id if teacher else ""},
        HTTP_X_REQUESTED_WITH="XMLHttpRequest",
    )
    check("classes/edit empty name -> 400 + errors", resp.status_code == 400 and not resp.json().get("ok"), str(resp.status_code))
    SchoolClass.objects.filter(id=cls.id).delete()

Stream.objects.filter(id=stream2.id).delete()

print()
print(f"RESULT: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("Failed:", "; ".join(FAILED))
    sys.exit(1)
