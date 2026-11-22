# 16 — Remaining Risks and Recommendations

## 1. Blocking before launch (must close)

| # | Risk | Evidence | Owner action |
|---|---|---|---|
| B1 | Tenant isolation unproven for EduSport, Tuition, HR/payroll and parent/student portals | Only student/teacher/staff CRUD probed (`08_…`); one critical leak was found in the small sample audited | Write tenant-isolation tests per module with synthetic schools, run them in CI |
| B2 | Payment callback integrity unverified (signature, idempotency, activation trust boundary) | No gateway sandbox or reachable callback (`10_…`) | Staging replay tests before accepting real money |
| B3 | Full regression suite not completed; five pre-existing failures unresolved | Five-minute tool limit; failures listed in `13_…` | Run in CI with Postgres/Redis services; triage failures |
| B4 | Private documents may be publicly served if `/media/` is routed publicly in production | `09_…` | Verify production media ACLs; move to private storage with signed URLs |
| B5 | No load/concurrency evidence | `14_…` | Staging load + soak test with synthetic data |

## 2. High-priority hardening

1. Add rate limiting / lockout on `/login/`, `/portal-login/` and payslip verification.
2. Add dependency scanning (`pip-audit` in CI, Dependabot) and pin with hashes (`pip-compile --generate-hashes`).
3. Reduce dashboard query counts: `/accountant/` (104), `/timetable/` (76), `/examinations/`-style aggregates. Verify with `assertNumQueries` tests.
4. Add pagination to student, staff, finance and export tables.
5. Set `REDIS_URL` in production so feature-access cache and sessions/limits agree across workers.
6. Centralise upload validation (extension + MIME + size) and add malware scanning.
7. Document retention schedules and build data-subject request (access/erasure/export) workflows; write the DPIA and breach runbook. This needs DPO/legal input, not just engineering.
8. Remove the nine duplicate route registrations during a dedicated URL review with redirects where needed.
9. Add a strict CSP after moving inline scripts to external/nonce-tagged files.

## 3. Continuous monitoring — three lightweight Control Tower capabilities

Recommended implementation: reuse the existing `AuditMiddleware`/activity log, the `system_health_check` management command and the `LOGGING` config. Do **not** build a second logging stack.

### A. EduData System Health Monitor
- Request rate, error rate (4xx/5xx), P50/P95 latency by portal; DB connection count and slow-query count; cache backend reachability; worker restarts; cron job last-run/last-success; disk and media storage growth; external service probes (M-Pesa, SMS, email) with timeouts.
- Suggested source: a small `/control-tower/health/` page reading a periodically written metrics row (no personal data), plus alerts from the hosting provider.

### B. EduData Security & Privacy Centre
- Failed logins per IP/account, privilege changes (`TeacherPermission`/`StaffPermission` updates), repeated access-denied events, cross-tenant 404 spikes on object URLs, admin actions on sensitive records (deletions, exports, payroll).
- Suggested source: existing audit log plus a `SecurityEvent` row type; store ids, route names and outcomes — never payloads, documents, or full personal records.

### C. EduData Error & Incident Centre
- Aggregate `LOGGING` errors into incident rows: exception type, route, portal, severity, first/last seen, count, assignee, resolution status, related deploy.
- Redact student names, emails, phone numbers and tokens before storage; keep stack traces internal only.

All three must be restricted to Control Tower roles (`superuser`/`ceo`) and audited themselves.

## 4. Accepted non-critical items (if the business accepts them)

- Remaining duplicate URL registrations (no behavioural effect today).
- Large HTML payloads and inline CSS/JS (performance/maintenance debt).
- LocMemCache in single-worker deployments (acceptable only while one worker is used).
- `W009` warnings when `DJANGO_SECRET_KEY` is present in production (does not occur there).

## 5. Standing recommendation

Re-run this audit's measurement scripts (route walk, anonymous sweep, query-count baseline) after any release that touches URLs, middleware or permissions. They are cheap and caught four real defects in this pass.
