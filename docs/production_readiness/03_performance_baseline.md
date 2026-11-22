# 03 — Performance Baseline

**Environment:** development checkout, SQLite (WAL), `DEBUG=True` request probing, single Python process, Django test client, school 1 (“Rachar Comprehensive School”, 9 learners, 26 staff, 2 exams). Playback warm (3 runs per page, median reported). This is a **relative backend baseline**, not a production benchmark.

**Why `DEBUG=True` for measurement:** with `DEBUG=False` and no TLS terminator in this workspace, `SECURE_SSL_REDIRECT` turns every request into a 301 before the view runs. The first baseline attempt produced `301 / 0 queries` and was discarded. Production runs with TLS; this limitation is recorded rather than hidden.

## 1. Measured backend baseline

| Page | Status | DB queries | Median response (ms) | HTML |
|---|---:|---:|---:|---:|
| School Admin dashboard | 200 | 53 | 81 | 300 KB |
| Admissions register (`student_list`) | 200 | 56 | 40 | 135 KB |
| Teachers & Staff | 200 | 42 | 44 | 172 KB |
| Academic Hub | 200 | 26 | 13 | 51 KB |
| Admissions overview | 200 | 32 | 27 | 45 KB |
| Analytics | 200 | 19 | 20 | 173 KB |
| Timetable grid | 200 | 76 | 44 | 170 KB |
| Accountant dashboard | 200 | **104** | 74 | 130 KB |

Target reference: dashboard backend P95 under 500 ms / API P95 under 300 ms. All sampled pages are far below the target **on this dataset**; query counts, not milliseconds, are the scaling risk.

## 2. What the numbers mean

- Sample pages perform 19–104 SQL round-trips per request. On SQLite with 9 learners this is invisible; on PostgreSQL across a WAN, 104 round-trips at 2–5 ms each is 0.2–0.5 s of pure latency before rendering. The accountant dashboard and timetable grid are the first candidates for query reduction.
- Page weight is large (45–300 KB of HTML): the school dashboard ships 300 KB and analytics 173 KB. `GZipMiddleware` is enabled, so wire size will be much smaller, but parsing and layout cost remains.
- Template caching is on outside `DEBUG`, which removes repeated template parsing.

## 3. Verified improvements delivered by this audit

| Change | Effect | Evidence |
|---|---|---|
| `fee_defaulters_pdf` rewritten with two correlated subqueries + one filtered query | Endpoint previously raised `FieldError` (0 successful responses); now renders a PDF in 3 queries regardless of learner count instead of 2 aggregates per learner | regression test renders a real PDF (HTTP 200, `application/pdf`) |
| `/teachers-and-staff/` metrics | 8 aggregate counts computed in SQL instead of Python loops over full tables | 42 queries for 26 staff; page renders 200 |
| `/academic-hub/` metrics | 5 `COUNT` queries in one context build | 26 queries, 13 ms |

## 4. Not measured (explicit limitations)

- **No Core Web Vitals** (FCP, LCP, INP, CLS), TTFB from a real network, JS execution time, or mobile measurements: this workspace has no browser automation budget for a full load run and no Lighthouse/CrUX data. The frontend section therefore reports code facts, not field metrics.
- **No P95/P99**: three samples per page is a median only. Percentiles require sustained traffic or a load generator, which is unavailable here.
- **No load/concurrency numbers**: single-process test client, no k6/Locust/JMeter, and no staging environment to load safely.
- **No production profiling**: no APM, no `django-debug-toolbar` capture, no PostgreSQL `EXPLAIN ANALYZE` (SQLite only).

## 5. Recommended next measurements (before launch)

1. Run the same probe against staging PostgreSQL with production-shaped data (≥ 5 000 learners) and record P50/P95/P99 from real HTTP.
2. Capture `EXPLAIN (ANALYZE, BUFFERS)` for the accountant dashboard, timetable grid and analytics queries.
3. Add browser field metrics (web-vitals) for the five busiest portals.
4. Re-run after query reduction to prove improvement by measurement, not inspection.
