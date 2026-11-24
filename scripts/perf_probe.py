"""Phase-0 performance probe: queries, server time and delivered assets.

Run it against the local database with a preview-style environment:

    DJANGO_SECRET_KEY=dev-preview-key-not-for-production \
    DJANGO_DEBUG=0 DJANGO_SETTINGS_MODULE=srms.settings \
    DJANGO_ALLOWED_HOSTS=testserver DJANGO_SECURE_SSL_REDIRECT=0 \
    .venv/bin/python scripts/perf_probe.py

It signs in as an existing school admin and an existing CEO, requests each
dashboard five times and prints Markdown. Times are the local dev server, not
the real host: use them to compare before/after, never as TTFB.
"""

import gzip
import os
import re
import statistics
import sys
import time

import django

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.contrib.staticfiles import finders  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402

from results.models import User  # noqa: E402

PAGES = [
    ("School admin dashboard", "/school-admin/dashboard/", "Cynthia"),
    ("Analytics", "/analytics/", "Cynthia"),
    ("Control Tower", "/ceo-dashboard/", "evanceo"),
    ("Admissions overview", "/admissions/", "Cynthia"),
    ("Student register", "/students/", "Cynthia"),
    ("Payroll Centre", "/hr/payroll-runs/", "Cynthia"),
]

ASSET_RE = re.compile(r'(?:src|href)="([^"]+)"')
REPEAT_RE = re.compile(r"\s+")
RUNS = 5


def gz(data):
    return len(gzip.compress(data if isinstance(data, bytes) else data.encode()))


def asset_size(url):
    """Bytes on disk for a rendered static/media URL (hashed or source)."""
    from django.conf import settings

    path = url.split("?")[0]
    candidates = []
    if "/static/" in path:
        name = path.split("/static/", 1)[1]
        candidates = [finders.find(name), str(settings.STATIC_ROOT / name)]
    elif "/media/" in path:
        name = path.split("/media/", 1)[1]
        candidates = [str(settings.MEDIA_ROOT / name)]
    for found in candidates:
        if found and os.path.isfile(found):
            try:
                return os.path.getsize(found)
            except OSError:
                pass
    return None


def normalise(sql):
    return REPEAT_RE.sub(" ", sql)[:90]


def probe(client, path):
    times = []
    response = None
    context = None
    for _ in range(RUNS):
        start = time.perf_counter()
        with CaptureQueriesContext(connection) as ctx:
            response = client.get(path)
        times.append((time.perf_counter() - start) * 1000)
        context = ctx
    body = response.content
    html = body.decode("utf-8", "replace")
    assets = {"css": [], "js": [], "img": [], "font": []}
    for url in ASSET_RE.findall(html):
        if url.startswith("data:") or url.startswith("#"):
            continue
        lower = url.lower()
        if lower.endswith(".css") or "stylesheet" in lower:
            assets["css"].append(url)
        elif lower.endswith(".js"):
            assets["js"].append(url)
        elif lower.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif")):
            assets["img"].append(url)
        elif lower.endswith((".woff", ".woff2", ".ttf", ".otf")):
            assets["font"].append(url)

    sql_counts = {}
    for query in context.captured_queries:
        key = normalise(query["sql"])
        sql_counts[key] = sql_counts.get(key, 0) + 1
    repeated = sorted(sql_counts.items(), key=lambda item: -item[1])[:3]

    return {
        "status": response.status_code,
        "queries": len(context.captured_queries),
        "median_ms": statistics.median(times),
        "best_ms": min(times),
        "html_bytes": len(body),
        "html_gzip": gz(body),
        "assets": assets,
        "asset_bytes": {
            kind: sum(filter(None, (asset_size(u) for u in urls)))
            for kind, urls in assets.items()
        },
        "repeated": repeated,
    }


def main():
    clients = {}
    for _, _, username in PAGES:
        if username in clients:
            continue
        user = User.objects.filter(username=username).first()
        if user is None:
            user = User.objects.filter(is_superuser=True).first()
        if user is None:
            sys.exit(f"No user {username!r} found")
        client = Client()
        client.force_login(user)
        clients[username] = client

    print("| Page | Status | Queries | Server ms (median) | HTML KB | HTML gzip KB "
          "| CSS | JS | Images | Fonts | Transfer KB (static) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    details = []
    for label, path, username in PAGES:
        data = probe(clients[username], path)
        sizes = data["asset_bytes"]
        transfer = sum(sizes.values()) / 1024
        print(
            f"| {label} (`{path}`) | {data['status']} | {data['queries']} "
            f"| {data['median_ms']:.0f} | {data['html_bytes'] / 1024:.1f} "
            f"| {data['html_gzip'] / 1024:.1f} "
            f"| {len(data['assets']['css'])} ({sizes['css'] / 1024:.1f} KB) "
            f"| {len(data['assets']['js'])} ({sizes['js'] / 1024:.1f} KB) "
            f"| {len(data['assets']['img'])} ({sizes['img'] / 1024:.1f} KB) "
            f"| {len(data['assets']['font'])} ({sizes['font'] / 1024:.1f} KB) "
            f"| {transfer:.1f} |"
        )
        details.append((label, path, data))

    heaviest = []
    seen = set()
    for label, path, data in details:
        for kind, urls in data["assets"].items():
            for url in urls:
                size = asset_size(url)
                if size and url not in seen:
                    seen.add(url)
                    heaviest.append((size, kind, url, label))
    print("\n### Ten heaviest delivered files\n")
    print("| File | Type | Size KB | Page |")
    print("|---|---|---|---|")
    for size, kind, url, label in sorted(heaviest, reverse=True)[:10]:
        print(f"| `{url.split('/')[-1]}` | {kind} | {size / 1024:.1f} | {label} |")

    print("\n### Most repeated queries\n")
    for label, path, data in details:
        print(f"**{label}** — {data['queries']} queries")
        for sql, count in data["repeated"]:
            print(f"- ×{count} `{sql[:90]}`")
        print()


if __name__ == "__main__":
    main()
