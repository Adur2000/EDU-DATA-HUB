"""Measure what actually makes a page slow on the running preview.

Unlike ``perf_probe.py`` (which uses Django's test client and therefore skips
the HTTP/socket path), this probe talks to the live preview server over a real
socket and reports, per page:

* TTFB over HTTP (warm, median + p90),
* the bytes the browser must fetch (HTML + every referenced CSS/JS/image),
* rows written per page load by AuditMiddleware / ActiveUserMiddleware,
* the cost of a SQLite write,
* how much of the request is template loading, by repeating the same request
  with Django's cached template loader enabled.

Run against a preview already listening on 127.0.0.1:

    DJANGO_DEBUG=1 .venv/bin/python scripts/load_probe.py [--port 3000]
"""

import argparse
import gzip
import http.client
import os
import re
import statistics
import sys
import time
from urllib.parse import urljoin, urlparse

import django

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.staticfiles import finders  # noqa: E402
from django.db import connection  # noqa: E402
from django.template import engines  # noqa: E402
from django.test import Client, override_settings  # noqa: E402

from results.models import ActiveSession, AuditLog, User  # noqa: E402

PAGES = [
    ("School admin dashboard", "/school-admin/dashboard/"),
    ("Analytics", "/analytics/"),
    ("Student register", "/students/"),
    ("Payroll Centre", "/hr/payroll-runs/"),
    ("Admissions overview", "/admissions/"),
    ("Control Tower", "/ceo-dashboard/"),
]

ASSET_RE = re.compile(r'(?:src|href)="([^"]+)"')
RUNS = 6
TEMPLATE_NAMES = (
    "results/school_admin_dashboard.html",
    "results/students.html",
    "results/base.html",
    "website/base_public.html",
)


def median(values):
    return statistics.median(values) if values else 0.0


def p90(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(len(ordered) * 0.9)) - 1)]


def asset_disk_size(url):
    path = url.split("?")[0]
    if "/static/" in path:
        name = path.split("/static/", 1)[1]
        for found in (finders.find(name), str(settings.STATIC_ROOT / name)):
            if found and os.path.isfile(found):
                return os.path.getsize(found)
    elif "/media/" in path:
        name = path.split("/media/", 1)[1]
        candidate = str(settings.MEDIA_ROOT / name)
        if os.path.isfile(candidate):
            return os.path.getsize(candidate)
    return None


def http_get(port, path, cookie, host="127.0.0.1"):
    """One real HTTP request; returns (status, body bytes, seconds, headers)."""
    start = time.perf_counter()
    conn = http.client.HTTPConnection(host, port, timeout=120)
    conn.request("GET", path, headers={
        "Host": f"{host}:{port}",
        "Cookie": cookie,
        "Accept-Encoding": "gzip",
        "User-Agent": "load-probe",
    })
    response = conn.getresponse()
    body = response.read()
    headers = dict(response.getheaders())
    conn.close()
    elapsed = time.perf_counter() - start
    if headers.get("Content-Encoding") == "gzip" and body:
        try:
            body = gzip.decompress(body)
        except OSError:
            pass
    return response.status, body, elapsed, headers


def build_cookie(username):
    user = User.objects.filter(username=username).first()
    if user is None:
        user = User.objects.filter(is_superuser=True).order_by("id").first()
    if user is None:
        sys.exit(f"No user for {username!r} and no superuser in the database")
    client = Client()
    client.force_login(user)
    return f"sessionid={client.cookies['sessionid'].value}", user


def measure_http(port, pages, cookie_by_page):
    rows = []
    for label, path in pages:
        cookie = cookie_by_page[path]
        times, body, final_headers = [], b"", {}
        for _ in range(RUNS):
            status, body, elapsed, final_headers = http_get(port, path, cookie)
            times.append(elapsed * 1000)
        html = body.decode("utf-8", "replace")
        assets = []
        seen = set()
        for url in ASSET_RE.findall(html):
            if url.startswith(("data:", "#", "javascript:")):
                continue
            absolute = urljoin(f"http://127.0.0.1:{port}{path}", url)
            parsed = urlparse(absolute)
            if parsed.netloc not in (f"127.0.0.1:{port}",):
                continue
            if not parsed.path.startswith(("/static/", "/media/")):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)
            size = asset_disk_size(absolute)
            assets.append((parsed.path, size or 0))
        payload = len(body) + sum(size for _, size in assets)
        rows.append({
            "label": label,
            "path": path,
            "status": status,
            "median_ms": median(times),
            "p90_ms": p90(times),
            "html": len(body),
            "html_gzip": len(gzip.compress(body)) if body else 0,
            "assets": assets,
            "payload": payload,
            "cache_control": final_headers.get("Cache-Control", ""),
            "encoding": final_headers.get("Content-Encoding", "-"),
        })
    return rows


def measure_writes(paths, cookie_client):
    results = []
    for label, path in paths:
        before = (
            AuditLog.objects.count(),
            ActiveSession.objects.count(),
        )
        start = time.perf_counter()
        cookie_client.get(path)
        elapsed = (time.perf_counter() - start) * 1000
        after = (
            AuditLog.objects.count(),
            ActiveSession.objects.count(),
        )
        results.append({
            "label": label,
            "path": path,
            "audit": after[0] - before[0],
            "sessions": after[1] - before[1],
            "ms": elapsed,
        })
    return results


def measure_write_cost():
    start = time.perf_counter()
    for index in range(20):
        AuditLog.objects.create(
            action=f"probe-write-{index}", action_type="view", module="core",
            model_name="probe", action_details="load probe write cost",
        )
    write_ms = (time.perf_counter() - start) * 1000 / 20
    AuditLog.objects.filter(action__startswith="probe-write-").delete()
    return write_ms


def measure_templates(pages, client_by_page):
    """Same requests with the stock (uncached) loader vs the cached loader."""
    cached = [
        {
            **settings.TEMPLATES[0],
            "OPTIONS": {
                **settings.TEMPLATES[0]["OPTIONS"],
                "loaders": [
                    ("django.template.loaders.cached.Loader", [
                        "django.template.loaders.filesystem.Loader",
                        "django.template.loaders.app_directories.Loader",
                    ]),
                ],
            },
        }
    ]
    cached[0].pop("APP_DIRS", None)

    rows = []
    for label, path in pages:
        client = client_by_page[path]
        # Uncached, exactly as the preview runs today (DEBUG=1).
        plain = []
        for _ in range(3):
            start = time.perf_counter()
            client.get(path)
            plain.append((time.perf_counter() - start) * 1000)
        cold_first = plain[0]

        with override_settings(TEMPLATES=cached):
            warm = []
            for _ in range(3):
                start = time.perf_counter()
                client.get(path)
                warm.append((time.perf_counter() - start) * 1000)
        rows.append({
            "label": label,
            "path": path,
            "plain_ms": median(plain),
            "plain_first_ms": cold_first,
            "cached_ms": median(warm),
        })
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=3000)
    args = parser.parse_args()

    cookie_by_page = {}
    client_by_page = {}
    for _, path in PAGES:
        username = "evanceo" if path.startswith("/ceo-dashboard") else "Cynthia"
        cookie, user = build_cookie(username)
        cookie_by_page[path] = cookie
        client = Client()
        client.force_login(user)
        client_by_page[path] = client

    print(f"# Load probe against http://127.0.0.1:{args.port}/ "
          f"(DEBUG={settings.DEBUG}, cached templates="
          f"{getattr(settings, 'TEMPLATES')[0].get('OPTIONS', {}).get('loaders') is not None})")
    print()

    http_rows = measure_http(args.port, PAGES, cookie_by_page)
    print("## Real HTTP page loads (warm, {} runs)\n".format(RUNS))
    print("| Page | Status | Median ms | p90 ms | HTML KB | gzip KB | Assets | Asset KB | Payload KB | Cache-Control |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for row in http_rows:
        print(
            f"| {row['label']} | {row['status']} | {row['median_ms']:.0f} "
            f"| {row['p90_ms']:.0f} | {row['html'] / 1024:.1f} "
            f"| {row['html_gzip'] / 1024:.1f} | {len(row['assets'])} "
            f"| {sum(s for _, s in row['assets']) / 1024:.1f} "
            f"| {row['payload'] / 1024:.1f} | `{row['cache_control'] or '-'}` |"
        )

    print("\n### Heaviest assets per page\n")
    for row in http_rows:
        top = sorted(row["assets"], key=lambda item: -item[1])[:5]
        print(f"**{row['label']}**")
        for path, size in top:
            print(f"- `{path}` — {size / 1024:.1f} KB")
        print()

    write_rows = measure_writes(PAGES, client_by_page[PAGES[0][1]])
    print("## Rows written per page load\n")
    print("| Page | AuditLog rows | ActiveSession rows | In-process ms |")
    print("|---|---|---|---|")
    for row in write_rows:
        print(f"| {row['label']} | {row['audit']} | {row['sessions']} | {row['ms']:.0f} |")

    write_ms = measure_write_cost()
    print(f"\nSingle AuditLog INSERT+commit on SQLite: **{write_ms:.2f} ms**")

    template_rows = measure_templates(PAGES, client_by_page)
    print("\n## Template loader cost (same request, in-process)\n")
    print("| Page | Uncached first ms | Uncached median ms | Cached loader median ms | Saved |")
    print("|---|---|---|---|---|")
    for row in template_rows:
        saved = row["plain_ms"] - row["cached_ms"]
        print(
            f"| {row['label']} | {row['plain_first_ms']:.0f} | {row['plain_ms']:.0f} "
            f"| {row['cached_ms']:.0f} | {saved:+.0f} ms |"
        )

    print("\n## Template compile cost per file (cold)\n")
    for name in TEMPLATE_NAMES:
        start = time.perf_counter()
        try:
            for engine in engines.all():
                engine.get_template(name)
            elapsed = (time.perf_counter() - start) * 1000
            print(f"- `{name}` — {elapsed:.1f} ms")
        except Exception as exc:  # template may not exist in this checkout
            print(f"- `{name}` — not found ({exc.__class__.__name__})")


if __name__ == "__main__":
    main()
