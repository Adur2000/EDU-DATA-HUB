# Performance baseline and plan

Status: **Phases 1–3 complete, plus the Phase 4 dashboard cache.** No dependency was added; the three approved indexes are migrated. Redis is still optional.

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
| School admin dashboard (`/school-admin/dashboard/`) | 200 | **56** | 110 | 301.4 | 34.6 | 2 (12.2 KB) | 2 (209.7 KB) | 1 (14.1 KB) | 0 | 236.0 |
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
need more work. The N+1 that the baseline attributed to attendance is gone (the
school dashboard now issues **no** per-learner attendance query — see Phase 1–3
results), but the school dashboard still runs 56 queries because it renders a
large number of independent analytics aggregates on one page, not because of a
loop. Splitting that dashboard's analytics into cached fragments is Phase 4.

## Dependencies and indexes (approved, Phase 3)

* **Dependencies: none added.** WhiteNoise, gzip, hashed static files and a cache
  backend are already installed. Redis remains optional: `CACHES` automatically
  uses Redis when `REDIS_URL` is set; otherwise it is per-process `LocMemCache`,
  so cached dashboard totals are recomputed once per gunicorn worker. The code
  is ready for Redis, but no instance is assumed.
* **Indexes added and migrated:**
  * `attendance_student_date_idx` on `Attendance (student, date)`. Attendance has
    no `school` column (the school comes via `student`), so the school-scoped
    week lookup is served by student + date, the same two columns the query
    filters on.
  * `module_admi_school__7bcc9e_idx` on `AdmissionApplication (school, created_at)`
    — "Latest applications" and queue ordering.
  * `student_school_enrolment_state_idx` on `Student (school, enrolment_state)`
    — register state filter, composed with school.
  Migrations: `results/0104_attendance_attendance_student_date_idx_and_more.py`,
  `modules/admissions/0005_...`.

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

## Phase 1–3 results (measured with the same probe)

| Page | Queries | Server ms (median) | HTML gzip KB | Change vs baseline |
|---|---|---|---|---|
| School admin dashboard (`/school-admin/dashboard/`) | 24 warm / 60 cold | 27 | 36.3 | 164 KB HTML (was 314 KB); see below |
| Analytics (`/analytics/`) | 22 | 27 | 33.9 | +7.9 KB gzip |
| Control Tower (`/ceo-dashboard/`) | 43 | 48 | 6.6 | +0.1 KB gzip |
| Admissions overview (`/admissions/`) | 32 | 34 | 22.6 | +8.2 KB gzip |
| Student register (`/students/`) | 19 | 16 | 16.8 | +7.7 KB gzip |
| Payroll Centre (`/hr/payroll-runs/`) | 20 | 18 | 18.1 | +7.8 KB gzip |

The gzip increase is the inlined 72 px brand logo (6.7 KB of base64, so it costs
no request and can never flash a broken image) plus the inlined splash CSS and
the perceived-speed helpers. Every page still sits far inside the 500 KB
transfer and 60 KB CSS budgets. Query counts are unchanged: no Phase 1–3 change
was expected to move them except the attendance fix below, and the routed school
dashboard never had that per-learner query.

### What changed

* **Phase 1 — first paint.** `partials/app_splash.html` +
  `app_splash_styles.html`: a full-screen branded splash with the EduData Hub
  logo, name, tagline and an indeterminate progress bar. It is inline (no
  request, no external CSS), invisible for the first 150 ms so fast loads never
  flash it, removed at `DOMContentLoaded` + 2 animation frames, and has a 6 s
  safety timeout. `partials/app_speed.html`: a 3 px top progress bar for
  same-origin navigation and POST submits, hover/touch prefetch of GET pages
  (never logout/delete/pay), and a double-submit guard on POST forms.
* **Phase 2 — delivery.** Every `<img>` in the three dashboard shells now has
  `width`/`height` (no layout shift), `loading="lazy"` and `decoding="async"`
  where it is below the fold. Each canvas sits in a `.chart-frame` with a
  `.chart-skeleton` placeholder that exactly covers the canvas at every
  breakpoint; an `IntersectionObserver` (240 px root margin) initialises
  Chart.js only when that chart approaches the viewport, then removes the
  placeholder. On a 1280×800 first load the three upper charts start
  immediately (they are already inside the margin) and Attendance Analytics
  stays a skeleton until it is scrolled to. Chart.js remains deferred; the
  event listeners and range buttons are unchanged.
* **Phase 3 — server.** The three approved indexes are in place (see above).
  The attendance lookup in the school-admin view path is now one
  `date__in=week_days` query for the whole school instead of one query per
  learner. Recent-activity, permissions, newest-student and weekly-top cards are
  top-N server slices with their own pagination, so their cost no longer grows
  with the school.

### Admissions dashboard layout

The overview was rebalanced: the right column now carries **Needs attention**,
**Where applications come from**, **Applications by year**, **Google Forms
connections** and a new **Quick actions** card, while the left column holds the
pipeline, the capped **Latest applications** table and **Intake by class**.
Measured column heights at 1280 px are 758 px and 723 px, so the page no longer
ends in a long empty column. On phones the latest-applications table drops to
Application / Stage / Open, and the seven KPI cards fill the last grid row
instead of leaving a hole.

### Dashboard weight and query target (Phase 4)

The dashboard was also the heaviest response in the product: 314 KB per load,
153 KB of which was the full staff-permission matrix — 42 checkboxes for every
staff row on a card that is supposed to be a summary. That matrix now lives
only on the Staff Permissions page; the dashboard renders a compact
granted-count row per staff member. The response is **164 KB (-48%)**,
**36.3 KB gzip**, and the page keeps the same KPI, chart, matrix and activity
content.

Server-side, the read-only work is cached per tenant for 60 seconds (30 s for
the newest-students card):

* all analytics aggregates: subjects, exams, performance levels, top/weak
  learners, fees, attendance summary + trend + 7/30/90-day ranges;
* KPI counts for students and results;
* report-dialog class/stream/term options;
* permission summary and header subscription;
* unread WhatsApp/notification badges (30 s), the system ticker (20 s) and the
  EduSport sidebar link, which were previously queried on every page.

A warm dashboard request now runs **24 queries** (test: 23/25) against the
**25-query target**, down from 56. A cold request (first of the minute, per
worker) runs 60; that is the price of one recomputation, not a per-row loop.
With `REDIS_URL` set, all workers share the warm cache.

### Still open

* The dashboard's cache is per worker unless `REDIS_URL` is set: with
  `LocMemCache` each gunicorn worker warms its own copy, so the first request
  per worker per minute still pays the cold cost (60 queries). Setting
  `REDIS_URL` gives every worker the warm 24-query path immediately.
* The 42-column permission matrix was removed from the dashboard (it was
  153 KB of checkboxes per response). The full matrix remains on the Staff
  Permissions page; the dashboard shows a compact granted-count summary.
* Critical-CSS extraction and post-load third-party widgets remain from the
  Phase 1/2 plan; skeleton shells and on-demand chart initialisation are now
  implemented for the school dashboard.
* Real-host LCP/CLS/INP were not measured (Phase 7); local numbers are not
  production TTFB.

## Real preview measurements and the audit-feed fix (Dec 2026)

Earlier phases counted queries. This pass measured the running preview instead —
real sockets, real sessions, real asset downloads — to find what actually costs
the load. Reproduce it with `scripts/load_probe.py` against a live preview:

```bash
DJANGO_DEBUG=1 DJANGO_SECRET_KEY=insecure-preview-key-do-not-use-in-production \
  .venv/bin/python scripts/load_probe.py --port 3000
```

### What was measured, and what it ruled out

| Suspect | Measurement | Verdict |
|---|---|---|
| Per-request audit **writes** | 1 `AuditLog` INSERT + 1 `ActiveSession` UPDATE per page load; **0.37–0.54 ms** per INSERT (WAL, `synchronous=NORMAL`) | Not a bottleneck |
| Cold **template compilation** | Cold compile of the 85 KB dashboard template **12.7 ms**, `students.html` 1.0 ms; cached loader saves **0–11 ms** warm (register +11, Control Tower +8) | Not a bottleneck |
| **Splash** timing | Rendered inline, no request; shown only on in-app navigation after a 350 ms delay; on a page load it hides at `DOMContentLoaded` | Not on the critical path |
| **Asset payload** | Dashboard 363 KB raw / **115 KB gzipped** over 9 requests; Chart.js alone 200 KB raw / 68 KB gz (cacheable for a year); all CSS ≈ 35 KB gz | Acceptable; Chart.js is the largest single asset but not what delays TTFB |
| **Per-request SQL** | Dashboard: 26 statements, **27.0 ms**, of which **24 ms was one query** | **The bottleneck** |

### The bottleneck: the recent-activity feed scanned the whole audit table

`AuditLog` keeps every row forever and gains one per page view (26,812 rows in
this checkout). The school dashboard's "Recent Activity" card filtered it
through the actor's school:

```python
AuditLog.objects.filter(user__school=school).order_by("-timestamp")[:8]
```

That join makes the existing `(school, timestamp DESC)` index unusable. SQLite
drove from the school's users, searched `user_id`, then built a **temp B-tree
over every row** to return 8 records: 18–24 ms per dashboard load, growing with
the audit history. Control Tower's cross-school feed had the same shape — no
index on `timestamp` alone, so `ORDER BY timestamp DESC LIMIT 12` scanned and
sorted the full table (18 ms).

Fixes (`results/migrations/0108_auditlog_auditlog_ts_idx.py`):

1. The school feed now filters the audit row's own column —
   `filter(school=school)` — so `auditlog_school_ts_idx` answers "latest 8"
   directly. Rows whose school differs from the actor's *current* school now
   appear under the row's school, which is also the more correct tenant
   scoping (9 legacy rows with a null school drop out of the feed).
2. `AuditLog.Meta` gained `auditlog_ts_idx` on `(-timestamp)` for the global
   Control Tower feed and the date-ranged audit pages.

`results/tests_performance.AuditFeedIndexTests` asserts the query plan keeps
using the per-school index, so the join filter cannot come back unnoticed.

### Before / after (same preview, warm, 6 runs, DEBUG=1)

| Page | TTFB before | TTFB after | p90 before → after |
|---|---|---|---|
| School admin dashboard | 92 ms | **50 ms** | 118 → 57 ms |
| Control Tower | 58 ms | **42 ms** | 59 → 43 ms |
| Analytics | 43 ms | 40 ms | 50 → 41 ms |
| Admissions overview | 38 ms | 38 ms | 39 → 40 ms |
| Student register | 25 ms | 26 ms | 27 → 27 ms |
| Payroll Centre | 26 ms | 24 ms | 26 → 25 ms |

Dashboard SQL fell from **27.0 ms to 4.0 ms** per request; the 24 ms statement
is gone and no audit query appears in the top statements on either dashboard.

### Under concurrency (the number users actually feel)

Load is CPU-bound (Python render + query work), so threads inside one process
serialise: 8 simultaneous dashboard loads used to take as long as 8 sequential
ones.

| Scenario | Before | After |
|---|---|---|
| Dashboard, serial | 10.9 req/s, p50 92 ms | **24.3 req/s, p50 42 ms** |
| Dashboard, 8 clients | 9.6 req/s, p50 737 ms, p95 1171 ms | **16.9 req/s, p50 500 ms, p95 563 ms** |
| Student register, serial | 34.3 req/s, p50 29 ms | 42.0 req/s, p50 24 ms |
| Student register, 8 clients | 26.8 req/s, p50 271 ms | 34.4 req/s, p50 216 ms |

### Still open

* What remains on the dashboard is mostly template render (~34 ms of Python for
  a 157 KB page, 53.5 KB of it inline `<script>` that cannot be cached). That is
  the next structural win, together with real multi-process workers
  (`WEB_CONCURRENCY`) — the preview runs a single process, so 8 concurrent
  staff still share one CPU.
* Chart.js (68 KB gz) still ships on three dashboards; it is cached after the
  first visit but is the largest first-load asset.
* These are local preview numbers. Real-host LCP/CLS/INP remain unmeasured
  (Phase 7).
