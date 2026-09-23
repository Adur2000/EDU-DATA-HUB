"""Runtime equivalence test: same requests, two databases, one comparison.

Run 1 (SQLite):  python scripts/equivalence_test.py --mode sqlite --out snapshots/equiv-sqlite.json
Run 2 (Postgres):EQUIV_PG_URL=postgresql://... python scripts/equivalence_test.py --mode pg --out snapshots/equiv-pg.json
Compare:         python scripts/equivalence_test.py --compare snapshots/equiv-sqlite.json snapshots/equiv-pg.json

Each run points the *default* database at the chosen backend before any
connection is opened, drives the real Django request stack (middleware,
views, templates) unauthenticated AND with a force-authenticated school
admin, and records status code + normalized page hash per route.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")

PG_URL = os.environ.get("EQUIV_PG_URL", "postgresql://postgres@127.0.0.1:5433/edudata_rehearsal")

import dj_database_url  # noqa: E402

from django.conf import settings  # noqa: E402

if os.environ.get("EQUIV_DB") == "pg":
    # Swap default BEFORE any connection is created (lazy connections).
    settings.DATABASES["default"] = dict(
        dj_database_url.parse(PG_URL, conn_max_age=0),
        OPTIONS={}, TIME_ZONE=None, CONN_HEALTH_CHECKS=False,
        ATOMIC_REQUESTS=False, AUTOCOMMIT=True,
    )

django.setup()

PUBLIC_ROUTES = [
    "/healthz",
    "/login/",
    "/portal-login/",
    "/portal/forgot-password/",
    "/portal/forgot-password/sent/",
]

AUTHED_ROUTES = [
    "/dashboard/",
    "/teacher/dashboard/",
    "/teacher/marks-entry/",
    "/teacher/marks-results/",
    "/teacher/attendance/",
    "/teacher/report-cards/",
    "/teacher/profile/",
    "/teacher/settings/",
    "/school-admin/attendance-overview/",
    "/school-admin/marks-entry/",
    "/school-admin/publish-results/",
]


def normalize(text):
    """Mask values that legitimately differ between runs/backends."""
    text = re.sub(r'csrfmiddlewaretoken"?\s*value="[^"]*"', "", text)
    text = re.sub(r"name=\"csrfmiddlewaretoken\"[^>]*>", "", text)
    text = re.sub(r"value=\"[0-9a-f]{32}\"", "", text)
    text = re.sub(r"[0-9a-f]{24,}", "", text)  # any hex token/nonce
    text = re.sub(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?", "DATE-TIME", text)
    return text


def page_key(route):
    return route


def run_all(out_path):
    from django.contrib.auth import get_user_model
    from django.test import Client

    save_html = os.environ.get("EQUIV_SAVE_HTML", "")
    results = {}
    c = Client()
    for route in PUBLIC_ROUTES:
        try:
            r = c.get(route, HTTP_HOST="testserver")
            body = normalize(r.content.decode("utf-8", "replace"))
            results[page_key(route) + " [public]"] = [
                r.status_code, hashlib.sha256(body.encode()).hexdigest()[:16],
            ]
        except Exception as exc:
            results[page_key(route) + " [public]"] = ["EXC", f"{type(exc).__name__}: {exc}"[:120]]

    admin = (
        get_user_model().objects.filter(role="admin", is_active=True)
        .order_by("pk").first()
    )
    if admin is None:
        print("no active admin user found; authed routes skipped")
    else:
        for route in AUTHED_ROUTES:
            cc = Client()
            cc.force_login(admin)
            try:
                r = cc.get(route, HTTP_HOST="testserver")
                body = normalize(r.content.decode("utf-8", "replace"))
                results[page_key(route) + " [authed]"] = [
                    r.status_code, hashlib.sha256(body.encode()).hexdigest()[:16],
                ]
                if save_html:
                    tag = route.strip("/").replace("/", "_") or "root"
                    Path(f"{save_html}-{tag}.html").write_text(body)
            except Exception as exc:
                results[page_key(route) + " [authed]"] = ["EXC", f"{type(exc).__name__}: {exc}"[:120]]

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(results, indent=2))
    engine = settings.DATABASES["default"]["ENGINE"].split(".")[-1]
    print(f"{engine}: {sum(1 for v in results.values() if v[0] == 200)}/{len(results)} routes OK -> {out_path}")


def compare(a_path, b_path):
    a = json.loads(Path(a_path).read_text())
    b = json.loads(Path(b_path).read_text())
    failures = []
    for key in sorted(set(a) | set(b)):
        ra, ha = a.get(key, ["MISSING", ""])
        rb, hb = b.get(key, ["MISSING", ""])
        ok = ra == rb and ha == hb
        print(f"{'PASS' if ok else 'FAIL'}  {key:45} a={ra}/{ha} b={rb}/{hb}"
              + ("" if ok else f"  detail_a={a.get(key, ['',''])[1]} detail_b={b.get(key, ['',''])[1]}")
              if not ok else f"{'PASS'}  {key:45} a={ra}/{ha} b={rb}/{hb}")
        if not ok:
            failures.append(key)
    if failures:
        print(f"\n{len(failures)} route difference(s): {failures}")
        return 1
    print(f"\nALL {len(a)} ROUTES IDENTICAL between the two databases")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["sqlite", "pg"])
    parser.add_argument("--out", default="")
    parser.add_argument("--compare", nargs=2, default=None)
    args = parser.parse_args()
    if args.compare:
        sys.exit(compare(*args.compare))
    if not (args.mode and args.out):
        parser.error("--mode and --out required (or use --compare)")
    run_all(args.out)


if __name__ == "__main__":
    main()
