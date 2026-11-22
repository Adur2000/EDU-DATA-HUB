# 14 — Load and Concurrency Test Results

## 1. Status: NOT PERFORMED

No load, stress, soak or concurrency test was executed. There is no staging environment, no load generator (k6/Locust/JMeter) installed, and no safe non-production target to point one at. Reporting "requests per second" or "maximum concurrent users" from this workspace would be fabrication, so none is reported.

## 2. What was measured instead

- Single-client backend medians and query counts for eight pages (`03_performance_baseline.md`).
- Stable query counts across repeated requests, which rules out per-request accumulation but says nothing about concurrency.

## 3. Why concurrency risk is real here

- SQLite (development) serialises writes; the production PostgreSQL path has persistent connections (`conn_max_age=600`) but no evidence of pool sizing or worker/connection budgeting (`CONN_MAX_AGE` × Gunicorn workers must stay below the database connection limit).
- `ActiveUserMiddleware` and `AuditMiddleware` write on every authenticated request, so write throughput scales with user activity, not just with page views.
- LocMemCache keeps one cache per worker unless `REDIS_URL` is configured; feature-flag consistency under multiple workers is unverified.
- Several exports build whole PDFs/XLSX files in memory, so concurrent exports are the most likely memory spike.

## 4. Minimum plan before launch (staging, synthetic data)

1. Seed ≥ 20 schools, ≥ 5 000 learners, ≥ 300 staff, 1 term of attendance and results.
2. Run k6 with ramping VUs (10 → 100 → 300) for 30 minutes against: admin dashboard, students list, teachers & staff, marks entry, parent portal, fee statement, two exports.
3. Record RPS, P50/P95/P99, error rate, DB connections, CPU, RSS per worker, and query latency; watch for 5xx and timeouts.
4. Soak 2 hours at 100 VUs to expose leaks (`05_backend_and_resource_leak_audit.md`).
5. Fix the top bottleneck found (likely query count on `/accountant/` and `/timetable/`), then re-run the same script and compare — measurement before and after, not inspection.
6. Derive capacity from measured saturation, never from this document.

## 5. Safety rules for that run

- Staging only, synthetic tenants only; never point load tools at production.
- Abort if error rate exceeds 5 % or the database approaches its connection limit.
- Keep payment/SMS integrations in sandbox mode so load does not send real messages or move money.
