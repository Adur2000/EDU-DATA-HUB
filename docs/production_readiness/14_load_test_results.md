# 14 — Load and Concurrency Test Results

## Status: NOT PERFORMED

No load test was executed. This is a limitation, not a pass. The following conditions could not be met in this environment:

- No staging deployment with production-like PostgreSQL, media volume and proxy chain.
- No isolated or dedicated host: the workspace is a shared VM, and load would affect other work and produce misleading numbers.
- No synthetic multi-tenant dataset at production scale (the local database has 18 schools and 35 students).
- No locust/k6/JMeter installed, and no credential for an external load-testing service.
- No APM/monitoring to observe CPU, memory, connection pool, or database latency under load.

The single-process test-client probe (doc 03) measures server-side render cost only. It is **not** a concurrency result and must not be quoted as capacity.

## What would be measured

| Dimension | Metric |
|---|---|
| Throughput | requests/second per scenario |
| Concurrency | concurrent users sustained at an error rate < 1% |
| Latency | P50 / P95 / P99 per portal |
| Reliability | HTTP 5xx rate, timeouts, callback failures |
| Resources | CPU, RSS, DB connections, query latency, worker restarts |
| Bottlenecks | slowest queries, saturated endpoints, thread starvation |

## Proposed test plan (staging only)

1. **Data:** seed 10,000 students, 300 staff, 50 schools, 12 months of attendance/results/fees, 1,000 payment attempts.
2. **Profiles:** browse dashboard (60%), students list/search (15%), marks entry (10%), fee payment/receipt (8%), payroll report (4%), Control Tower analytics (3%).
3. **Ramp:** 10 → 25 → 50 → 100 → 200 concurrent users, 10 minutes per step, 2-minute cool-down.
4. **Scenarios:**
   - 50 schools signing in simultaneously.
   - Teachers entering marks while students/parents view results.
   - Accountants generating statements and receipts.
   - HR running payroll preview.
   - Simultaneous file uploads (photos, documents).
   - Duplicate and out-of-order payment callbacks.
   - GPS ping burst from 100 devices.
5. **Abort criteria:** 5xx > 2%, P95 > 2 s, DB connections > 80% of limit, memory > 80% of container, or shared-host degradation.
6. **Tools:** k6 or Locust against staging; `pg_stat_statements`; container metrics; Sentry Performance traces.
7. **Output:** percentile table per endpoint, saturation point, recommended worker/DB sizing, and a list of fixes ranked by measured impact.

## Interim capacity statement

Gunicorn is configured for 2 workers × 4 threads (8 concurrent request slots) with worker recycling every ~1,000 requests and a 120 s timeout. This is a reasonable starting point, but **no claim of maximum supported users is made**. Capacity must be established by the staging test above before any contractual or marketing claim.
