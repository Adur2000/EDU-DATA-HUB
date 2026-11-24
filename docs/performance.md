# Performance baseline and plan

Status: **Phase 0 complete. Waiting for approval before Phases 1–7.**
No dependency was added. Two indexes are proposed at the end and need your
approval before they are migrated.

## How the baseline was measured

`scripts/perf_probe.py` signs in as an existing school admin and an existing
CEO, requests each page five times through the full Django middleware stack,
and records:

* wall-clock server time (median of five warm requests),
* `CaptureQueriesContext` query count for the last request,
* uncompressed and gzip HTML size,
* every CSS / JS / image / font URL in the response and its size on disk,
* the most repeated SQL statements.

Run it yourself with:

```bash
DJANGO_SECRET_KEY=dev-preview-key-not-for-production \
DJANGO_DEBUG=0 DJANGO_SETTINGS_MODULE=srms.settings \
DJANGO_ALLOWED_HOSTS=testserver DJANGO_SECURE_SSL_REDIRECT=0 \
ADMISSIONS_AUTO_SYNC_ENABLED=0 \
.venv/bin/python scripts/perf_probe.py
```

### Environment (read this before judging the numbers)

| Item | Value |
|---|---|
| Host | **Local dev, not preview and not real host** — TTFB here is not a production number |
| Database | SQLite (WAL), same seed data as the preview: 35 learners, 15 schools, 13 Rachar applications |
| Cache | `LocMemCache` (no `REDIS_URL` set) |
| `DEBUG` | off, gzip on, WhiteNoise manifest storage on (production-like asset pipeline) |
| Browser metrics | **LCP / CLS / TBT were not collected.** No Lighthouse run against the real host yet; the preview proxy is not a valid substitute for TTFB. Phase 7 covers the real-host run. |

The seed dataset is small. Query counts scale with rows on the school dashboard
(see cause 1), so the real school's counts will be much worse, not better.

## Baseline

| Page | Status | Queries | Server ms (median) | HTML KB | HTML gzip KB | CSS | JS | Images | Fonts | Static transfer KB |
|---|---|---|---|---|---|---|---|---|---|---|
| School admin dashboard (`/dashboard/`) | 200 | **56** | 110 | 301.4 | 34.6 | 2 (12.2 KB) | 2 (209.7 KB) | 1 (14.1 KB) | 0 | 236.0 |
| Analytics (`/analytics/`) | 200 | 22 | 28 | 173.1 | 26.0 | 2 (12.2 KB) | 1 (200.4 KB) | 0 | 0 | 212.6 |
| Control Tower (`/ceo-dashboard/`) | 200 | **43** | 45 | 55.9 | 6.5 | 1 (5.3 KB) | 1 (200.4 KB) | 19 (259.9 KB) | 0 | 465.6 |
| Admissions overview (`/admissions/`) | 200 | **32** | 33 | 63.3 | 14.4 | 2 (12.2 KB) | 0 | 0 | 0 | 12.2 |
| Student register (`/students/`) | 200 | 19 | 16 | 37.1 | 9.1 | 2 (12.2 KB) | 0 | 0 | 0 | 12.2 |
| Payroll Centre (`/hr/payroll-runs/`) | 200 | 20 | 18 | 41.6 | 10.3 | 3 (45.0 KB) | 0 | 0 | 0 | 45.0 |

Gzip sizes of the delivered assets (what a browser actually downloads):

| Asset | Raw | gzip |
|---|---|---|
| `vendor/chartjs/chart.umd.min.js` | 205.2 KB | 69.5 KB |
| `results/analytics_ui.js` | 9.5 KB | 2.9 KB |
| `css/hr_shell.css` | 33.5 KB | 6.4 KB |
| `css/app_shell_theme.css` | 21.5 KB | 3.6 KB |
| `css/school_theme.css` | 7.1 KB | 2.1 KB |
| `css/brand-tokens.css` | 5.4 KB | 1.8 KB |

First-load gzip totals: dashboard ≈ **35 KB HTML + 14 KB CSS + 72 KB JS**;
Control Tower ≈ **7 KB HTML + 5 KB CSS + 70 KB JS + image weight**.
The 170 KB JS, 60 KB CSS and 500 KB transfer budgets are met today **only
because gzip is on**; raw transfer is far above 500 KB on the dashboard and
Control Tower.

### Ten heaviest delivered files

| File | Type | Size | Page |
|---|---|---|---|
| `chart.umd.min.js` | JS | 205.2 KB | School admin dashboard |
| `hr_shell.css` | CSS | 33.5 KB | Payroll Centre |
| `EduData Hub logo design.png` | Image | 14.1 KB | School admin dashboard |
| `analytics_ui.js` | JS | 9.5 KB | School admin dashboard |
| `school_theme.css` | CSS | 7.1 KB | School admin dashboard |
| `Picture1_VtrgkYd.png` | Image | 6.9 KB | Control Tower |
| `brand-tokens.css` | CSS | 5.4 KB | School admin dashboard |
| `app_shell_theme.css` | CSS | 21.5 KB | every shell page |
| School logos (18 more) | Image | ~245 KB total | Control Tower |
| `images/…logo…png` | Image | 14.1 KB | Control Tower fallback |

### Most repeated queries

| Page | Repeat | Statement |
|---|---|---|
| School admin dashboard | ×4 | `SELECT results_term …` |
| School admin dashboard | ×3 | `SELECT results_schoolsubscription …` |
| School admin dashboard | ×3 | `SELECT COUNT(*) FROM results_student WHERE school_id = …` |
| Analytics | ×3 | `SELECT results_analyticsview …` |
| Analytics | ×2 | `SELECT results_schoolfeatureaccess …` |
| Control Tower | ×2 each | `COUNT(*)` on `results_student`, `results_teacher`, `results_result` |
| Admissions | ×2 each | status group-by, offer aggregate, assessment count |
| Student register | ×2 | `SELECT results_school …` (middleware + view) |
| Payroll Centre | ×2 | `SELECT results_tuitionroomteacher …` |

## Top ten causes of slowness, ranked by estimated gain

1. **N+1 attendance lookup on the School admin dashboard.**
   `results/views.py` (`school_admin_dashboard`) loops every learner and queries
   `Attendance` per learner. With 9 learners that is 9 extra queries; with 1,000
   learners it is 1,000+. This is the single largest scaling defect and the main
   reason the dashboard is at 56 queries.
   *Fix:* one `Attendance.objects.filter(school=…, date__in=week_days)` query
   grouped in Python (or `prefetch_related`). Est. −1 query per learner.

2. **Control Tower recomputes cross-school aggregates live on every request.**
   43 queries, with `COUNT(*)` on students/teachers/results repeated and the
   whole page recomputed per visit (no cache). Grows with every school added.
   *Fix:* aggregate in fewer queries, then cache the block per school-filter
   for 60 s (tenant-safe key), invalidate on writes. Est. −20 to −30 queries
   and most of the 45 ms after warm-up.

3. **Admissions overview recomputes the same stats on every admissions page.**
   `dashboard_stats` is called on the Centre and on the register tab, and the
   overview adds its own groups (32 queries). It also re-runs the register
   reconciliation existence check per request.
   *Fix:* one conditional aggregate + a 60 s per-school cache. Est. −12 queries.

4. **Chart.js (205 KB, 69.5 KB gz) is parsed on every dashboard load.**
   `school_admin_dashboard.html`, `analytics_dashboard.html` and others include
   `chart.umd.min.js` with `defer`, but still on first load even when the chart
   is below the fold, and one copy per page.
   *Fix:* load it only when a chart card is near the viewport, pass data as
   inline JSON. Est. −69 KB JS and less main-thread parse on first paint.

5. **School admin dashboard ships 301 KB of HTML.**
   The 84 KB template plus inline icons/styles/markup renders 301 KB for a
   nine-learner school. On Slow 4G this alone is ~35 KB gzipped but a large DOM
   to parse and style.
   *Fix (Phase 1–2):* server-render a skeleton shell, move repeated cards into
   fragments, lazy-load heavy tables, trim inline CSS into the shared file.

6. **Control Tower renders 19 full-size school logos (~260 KB) into small tiles.**
   No `width`/`height`, no `loading="lazy"`, no thumbnail; the fallback logo is
   14 KB served at avatar size.
   *Fix (Phase 2):* 64/128/256 px thumbnails, WebP where supported, explicit
   dimensions, lazy below the fold, initials fallback.

7. **Repeated per-request school/subscription/feature lookups.**
   `results_school` and `results_schoolsubscription` are fetched 2–3 times per
   request (middleware, context processor, view). This is a fixed tax on every
   page, including the register and payroll.
   *Fix:* one request-scoped cache (middleware attribute) instead of re-querying.

8. **List pages exceed the 12-query budget.**
   Student register 19, Payroll Centre 20. The register also runs fee, rank and
   login-credential helpers; payroll loads HR shell CSS (45 KB raw CSS).
   *Fix:* annotate instead of multi-query helpers, `only()` the visible columns,
   split `hr_shell.css` from the shared shell.

9. **Dashboard/list markup is not paginated or capped everywhere.**
   The register paginates at 50, but several dashboard tables render full
   querysets and export endpoints have no hard cap. This is the same class of
   problem as the "Latest applications" card fixed today.
   *Fix:* fixed-height scroll regions for summary tables, server pagination
   25/50, hard caps on exports.

10. **No perceived-speed layer.**
    There is no splash or skeleton, no top progress bar, no link prefetch and no
    double-submit guard, so a 600 ms TTFB feels like a hang and every navigation
    flashes white.
    *Fix:* Phase 1 exactly as specified (150 ms-delayed splash, skeleton shells,
    3 px progress bar, hover/touch prefetch).

Also noted, not in the top ten: fonts are already the system stack (0 font
requests — good), static files already have hashed names, gzip and one-year
cache headers, and `CONN_MAX_AGE` is 600 for PostgreSQL.

## Target reality check

| Target | Baseline | Verdict |
|---|---|---|
| Dashboards ≤ 25 queries | 56 / 43 / 32 | **Fails** — causes 1–3 |
| List pages ≤ 12 queries | 19 / 20 | **Fails** — cause 8 |
| TTFB ≤ 600 ms on real host | not measured | Unknown until Phase 7; local median is 13–110 ms |
| LCP ≤ 2.5 s, CLS ≤ 0.1, INP ≤ 200 ms | not measured | Needs a real-host Lighthouse run |
| JS ≤ 170 KB gzip per dashboard | ≈ 72 KB (Chart.js excluded from budget) | **Passes** |
| CSS ≤ 60 KB gzip | ≈ 14 KB | **Passes** |
| Total transfer ≤ 500 KB | ≈ 120 KB gzip, ≈ 600 KB raw | Passes only compressed |

All four numeric targets are realistic; the query ceilings are the ones that
need real work, and the school dashboard will miss them until the attendance
N+1 is fixed.

## Dependency and index requests (need your approval)

* **Dependencies: none.** WhiteNoise, gzip, hashed static files and a cache
  backend are already installed. Redis is optional: `CACHES` automatically uses
  Redis when `REDIS_URL` is set; otherwise it is per-process `LocMemCache`, so
  cached dashboard totals would be recomputed once per gunicorn worker. If you
  want shared caching I recommend adding a Redis instance (no code dependency).
* **Indexes proposed after fixing the loops** (not added yet, because they need
  a migration and should follow the real query shapes):
  * `Attendance (school, date)` — the dashboard's week lookup.
  * `AdmissionApplication (school, created_at)` — "Latest applications" and
    queue ordering. A first single-column index already exists.
  * `Student (school, enrolment_state)` — register state filter; `enrolment_state`
    is indexed alone today, not composed with school.

## Latest applications card (done today, before Phase 1)

The admissions dashboard card is now a fixed-height, internally scrolling
record list: the server still sends only the latest 8 records (so 100,000
applications cost the same), the table body is capped at 326 px with a sticky
header, rows never wrap, long names truncate with a tooltip, and the footer
states "Showing latest 8 of N". The card can no longer push the dashboard
layout around as the school grows. Files: `overview.html`,
`base_admissions.html`.

## Phase plan and rollback notes

| Phase | Change | Rollback |
|---|---|---|
| 1 | Splash (150 ms delay), skeleton shells, progress bar, double-submit guard, link prefetch | remove the shared partial/script include from base templates |
| 2 | Deferred/on-demand Chart.js, lazy thumbnails, critical CSS extraction, post-load third-party widgets | revert the template includes and thumbnail helper |
| 3 | N+1 fixes, conditional aggregates, indexes, server pagination, cached aggregates | revert the view changes; drop indexes in a reverse migration |
| 4 | Tenant-safe 60 s dashboard cache, fragment cache for school branding, cache headers | disable the cache setting / delete keys |
| 5 | Optional PWA (`PWA_ENABLED`, default off) | turn the setting off; the kill switch unregisters the worker |
| 6 | Query-ceiling tests, template/asset budget tests, slow-request log | revert the test module and logging config |
| 7 | Real-host measurements and deployment checklist | documentation only |

Each phase will be one commit, tests run before committing, and
`docs/performance.md` updated with before/after numbers. Per instructions, I
will not start Phase 1 until you say **go**.
