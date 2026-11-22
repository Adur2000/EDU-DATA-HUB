# 03 — Performance Baseline

## 1. Environment and method

| Item | Value |
|---|---|
| Date | 22 November 2026 |
| Host | Freebuff cloud workspace (shared VM, local disk) |
| Python / Django | 3.12.3 / 6.0.10 |
| Database | SQLite (WAL) — **not** production PostgreSQL |
| Data volume | 18 schools, 35 students, 1 active offer campaign, local demo data |
| Client | Django test client (in-process, no network, no TLS, no Cloudflare) |
| Template caching | `DJANGO_CACHE_TEMPLATES` default (disabled because `DEBUG=0`? — set per settings: cached when not DEBUG), one warm-up request before each measurement |
| Tool | `scripts/perf_probe.py` with `CaptureQueriesContext` |

Timings are **single-sample wall-clock measurements** of server-side rendering. They exclude network, TLS, browser parsing and asset loading. They are useful for relative comparison and query counts, not as production SLO evidence.

## 2. Measured backend latency and query counts

| Page | Latency (ms) | Queries | Response |
|---|---:|---:|---:|
| School Admin dashboard | 86.1 | 56 | 300 KB |
| Control Tower dashboard | 83.6 | 56 | 301 KB |
| Teacher dashboard | 45.0 | 73 | 59 KB |
| Activity log | 37.8 | 22 | 54 KB |
| HR dashboard | 37.2 | 42 | 87 KB |
| Student dashboard | 35.4 | 62 | 52 KB |
| Parent dashboard | 30.3 | 52 | 49 KB |
| Staff dashboard | 26.8 | 34 | 46 KB |
| Parent results | 24.3 | 36 | 53 KB |
| Control Tower users | 22.1 | 38 | 61 KB |
| Teacher attendance | 19.9 | 32 | 45 KB |
| Student fees | 19.9 | 39 | 47 KB |
| Student results | 19.6 | 31 | 52 KB |
| Teacher marks entry | 19.0 | 33 | 43 KB |
| HR workspace | 18.0 | 28 | 54 KB |
| Teacher report cards | 17.4 | 30 | 40 KB |
| Academic hub | 17.4 | 24 | 48 KB |
| Teachers & staff | 16.1 | 30 | 43 KB |
| Fees report | 15.8 | 33 | 3.5 KB |
| Parent fees | 15.3 | 21 | 48 KB |
| Discipline | 14.4 | 22 | 36 KB |
| Payroll runs | 12.9 | 20 | 42 KB |
| Students list | 12.7 | 19 | 37 KB |
| Teacher workload | 12.3 | 18 | 39 KB |
| School control (CEO) | 10.7 | 12 | 26 KB |
| Exams manage | 9.9 | 16 | 31 KB |

**Range:** 9.9–86.1 ms server time; 12–73 SQL queries; 3.5–301 KB HTML.

## 3. Comparison to targets

| Metric | Target | Measured | Verdict |
|---|---:|---:|---|
| Dashboard backend P95 | < 500 ms | Max sampled 86.1 ms locally | **Indicatively within target locally**, not verified in production |
| API P95 | < 300 ms | Not measured (no API load test) | **Not verified** |
| LCP | ≤ 2.5 s | Not measured (no browser/network trace) | **Not verified** |
| INP | ≤ 200 ms | Not measured | **Not verified** |
| CLS | ≤ 0.1 | Not measured | **Not verified** |

No P50/P95/P99 distribution was computed: one sample per route is insufficient. A production or staging run with ≥100 samples per route is required before quoting percentiles.

## 4. Existing performance guards in the codebase

`results/tests_performance.py` already enforces SQL-query budgets on hot pages. Running the suite produced these measured values:

| Page | Queries | Budget |
|---|---:|---:|
| Control Tower dashboard (12 schools) | 46 | 90 |
| School admin dashboard | 51 | 80 |
| HR dashboard | 41 | 45 |
| Tuition dashboard | 37 | 40 |
| Tuition students | 32 | 35 |
| Tuition finance | 32 | 35 |
| Tuition analytics | 39 | 45 |
| Tuition attendance | 27 | 30 |
| Tuition assessment | 28 | 35 |
| Tuition admin room | 28 | 30 |
| Payroll runs | 22 | 25 |
| Payroll reports | 19 | 25 |

One pre-existing failure: `test_defaulters_page_uses_bulk_queries_not_n_plus_one` measured **32 queries against a budget of 30**, indicating a small N+1 regression on the defaulters page. It is recorded in the bug register (doc 11) and was not changed in this audit.

## 5. Frontend weight indicators

- Collected static assets: **10 MB**.
- Largest third-party assets: Django admin vendor jQuery 285 KB and xregexp 325 KB (admin only); Chart.js 205 KB (`staticfiles/vendor/chartjs/chart.umd.min.js`).
- Bootstrap CSS 233 KB, Bootstrap Icons CSS 86 KB — vendored locally (no third-party origin on first paint).
- The two dashboards emit ~300 KB of HTML each. With GZip enabled this compresses substantially, but the DOM is large for low-end Android devices.
- Chart.js is loaded only on pages that draw charts, guarded by an existing test (`AssetBudgetTests`).

## 6. Observations and opportunities

1. **Teacher dashboard has the highest query count (73)** despite already using grouped aggregates in `results/portal.py`; the remainder likely comes from middleware/context processors and secondary cards. Profiling with `django-silk` or `connection.queries` per template include would identify the distribution. Not changed: no measurable single fix was proven.
2. **Dashboards ship ~300 KB HTML.** Server-side pagination/collapse of secondary panels would reduce parse time on Android. Not changed: it alters UI and requires product approval.
3. **Conditional GET and GZip are already enabled**, and static files are fingerprinted with a one-year cache.
4. **The `AuditMiddleware` and `ActiveUserMiddleware` run on every request**, including pages that do not need presence updates. Their write frequency should be measured in production; batching presence writes is a candidate optimisation.
5. **`/healthz` is DB-independent**; monitoring will not catch a database outage.

## 7. What would be required for a defensible production baseline

- Deploy to staging with production-like PostgreSQL and ≥10,000 students/300 staff.
- Run k6/Locust at 10 → 50 → 100 concurrent users for 10 minutes per step, capturing P50/P95/P99, error rate, CPU, memory, DB connections.
- Capture Lighthouse (mobile, throttled 4G) and WebPageTest traces for each portal's landing page.
- Enable APM (Sentry Performance, OpenTelemetry or equivalent) and PostgreSQL `pg_stat_statements`.
- Repeat `EXPLAIN (ANALYZE, BUFFERS)` for the top 20 queries.

None of these could be performed in this environment; see doc 14.
