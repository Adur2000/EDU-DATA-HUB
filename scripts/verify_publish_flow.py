"""Smoke-test the changed surfaces with the Django test client.

Run: python manage.py shell < scripts/verify_publish_flow.py
(or) .venv/bin/python scripts/verify_publish_flow.py
"""
import os
import sys

if "DJANGO_SETTINGS_MODULE" not in os.environ:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django  # noqa: E402

django.setup()

from django.test import Client  # noqa: E402

from results.models import User  # noqa: E402


def main() -> int:
    admin = (
        User.objects.filter(role="admin").first()
        or User.objects.filter(is_superuser=True).first()
    )
    if admin is None:
        print("No admin user in DB — skipping smoke test")
        return 0

    c = Client()
    c.force_login(admin)
    failures = 0

    # 1) School admin dashboard: new rank lists render, old canvas JS gone
    r = c.get("/dashboard/")
    body = r.content.decode()
    checks = [
        ("dashboard 200", r.status_code == 200),
        ("topStudentsList present", 'id="topStudentsList"' in body),
        ("renderRankList present", "renderRankList" in body),
        ("old canvas JS removed", "topStudentsChart" not in body),
    ]

    # 2) Upload marks (dashboard main): compact card + stream selector
    r = c.get("/school-admin/upload-marks/")
    body = r.content.decode()
    checks += [
        ("upload-marks 200", r.status_code == 200),
        ("stream selector present", 'name="stream_id"' in body),
        ("class selector present", 'name="class_id"' in body),
        ("posts to upload_marks", "/school-admin/upload-marks/" in body),
    ]

    # 3) Academic hub upload tab: same stream selector
    r = c.get("/academic-hub/?tab=upload")
    body = r.content.decode()
    checks += [
        ("hub upload 200", r.status_code == 200),
        ("hub stream selector", 'name="stream_id"' in body),
    ]

    # 4) Publish results page loads
    r = c.get("/school-admin/publish-results/")
    checks.append(("publish-results 200", r.status_code == 200))

    for label, ok in checks:
        print(("PASS  " if ok else "FAIL  ") + label)
        failures += 0 if ok else 1
    return failures


if __name__ in ("__main__", "__script__"):
    sys.exit(main())
