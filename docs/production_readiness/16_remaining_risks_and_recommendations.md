# 16 — Remaining Risks and Recommendations

Prioritised for remediation before or immediately after launch. Nothing here is hidden behind a “passed” claim: each item states what is unverified.

## Priority 0 — before launch

| # | Risk | Why it matters | Action |
|---|---|---|---|
| 1 | Five failing tests on `main` (subscription banner ×2, report dialog hidden state, defaulters N+1, sidebar permission map) | They indicate real UI/permission/performance drift; a red suite hides future regressions | Fix the underlying behaviour (doc 11, BUG-06…10); do not relax assertions |
| 2 | No staging load test | Capacity and saturation point are unknown | Execute doc 14 plan on production-like staging |
| 3 | Backup restore never proven | A backup that cannot be restored is not a backup | Run a restore drill into a disposable database and record timings |
| 4 | Production uses SQLite if `DATABASE_URL` is missing | Data would be written to ephemeral containers and lost | Fail fast when `DEBUG=False` and no `DATABASE_URL`; add a preview-only override |
| 5 | Production `SECRET_KEY` strength not enforced | Weak key undermines sessions, reset tokens and fallback encryption | Validate length/entropy at startup |
| 6 | Email/GPS webhooks fail open without tokens | Forged events and GPS positions | Set tokens, then fail closed |

## Priority 1 — first 30 days

| # | Risk | Action |
|---|---|---|
| 7 | Login throttle is per-process without Redis | Set `REDIS_URL`; monitor lockout rate |
| 8 | Payment callbacks unsigned | Verify settlement via provider status query; add alerting on mismatches |
| 9 | Remaining private media prefixes session-only | Extend `results/media_access.py`; force safe content types on document downloads |
| 10 | No upload malware scanning | Add asynchronous scanning before files become downloadable |
| 11 | Retention and erasure workflows absent | Implement per-record retention commands and a verified data-subject request workflow |
| 12 | No APM/error monitoring | Add Sentry (or equivalent), uptime checks and alerting |
| 13 | Health endpoint ignores dependencies | Add `/readyz` checking DB and cache |
| 14 | Outbox processing in request thread | Move to scheduled command/worker with retries and circuit breaker |

## Priority 2 — engineering health

| # | Risk | Action |
|---|---|---|
| 15 | 18k-line `views.py` with intentional duplicate overrides | Split by domain; remove dead first definitions |
| 16 | 300 KB dashboard HTML | Paginate/lazy-load secondary panels; re-measure LCP on Android |
| 17 | Teacher dashboard 73 queries | Profile per template include; reduce to < 50 with prefetch/aggregation |
| 18 | Defaulters page over query budget | Remove the N+1 and keep the budget test |
| 19 | Audit/presence table growth | Retention policy + scheduled pruning with audit approval |
| 20 | No dependency CVE scanning | `pip-audit`/OSV in CI, plus Django security release watch |
| 21 | Admin surface exposed | Restrict `/admin/` with Cloudflare Access/IP allow-list |
| 22 | SQLite in CI | Add a PostgreSQL CI job to catch backend-specific issues |

## Priority 3 — privacy and governance

| # | Risk | Action |
|---|---|---|
| 23 | No DPO/legal sign-off | Review notices, lawful basis, processor contracts, cross-border transfers |
| 24 | No breach runbook | Document detection, containment, ODPC notification timelines |
| 25 | Stale `SchoolAdmin.school` rows | Audit and correct with a data migration; always use `user.school` |
| 26 | Health and payroll data access breadth | Review capability separation; consider stricter roles and access logging |

## Suggested Continuous Monitoring (Control Tower)

The brief asks for three lightweight capabilities. The platform already has an audit model, presence tracking and a health command (`system_health_check`), so these should be **extensions, not duplicate systems**:

### A. System Health Monitor
- Extend `/healthz` into `/readyz` (DB, cache, disk, queue depth) and store samples.
- Reuse `manage.py system_health_check` output; add latency and 5xx counters from logs.
- Surface scheduled-command success/failure (backups, reminders, billing periodic).

### B. Security & Privacy Centre
- Aggregate existing `AuditLog` events: failed logins (now counted), permission changes, repeated 403/404 on tenant IDs, cross-tenant media denials.
- Alert on spikes; retain only counts and identifiers, not payloads.
- Restrict to `ceo`/`super_admin`/superuser.

### C. Error & Incident Centre
- Ingest `django.request` ERROR logs and integration failures; deduplicate by fingerprint.
- Fields: portal, module, severity, first/last seen, affected tenant count, assigned engineer, resolution.
- Avoid storing personal data or full request bodies.

All three should be read-only views over existing tables/logs, with no new personal-data collection.
