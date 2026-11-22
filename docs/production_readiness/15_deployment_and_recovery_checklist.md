# 15 — Deployment and Recovery Checklist

Status legend: **[x]** verified in this workspace · **[ ]** not verified (no access to the deployed environment).

## 1. Configuration and secrets

- [x] `DEBUG` defaults to `False`; `DJANGO_DEBUG` must be explicitly enabled (`env_bool('DJANGO_DEBUG', False)`).
- [x] `SECRET_KEY` fails closed: missing `DJANGO_SECRET_KEY`/`SESSION_SECRET` outside `DEBUG` raises at startup.
- [x] Database URL parsed from `DATABASE_URL`; SQLite fallback only when unset.
- [x] `REDIS_URL` switches the cache to Redis; otherwise LocMemCache.
- [x] `check --deploy` passes except `W009` (test key) in this environment.
- [ ] Production secrets present and scoped (database, email, SMS, payment, OpenAI). *No access to verify.*
- [ ] `REDIS_URL` set so feature/plan caches are shared across workers. *Recommended; not verifiable here.*

## 2. Static and media

- [x] WhiteNoise configured for static assets; `gzip` and conditional GET enabled.
- [x] Template caching enabled outside `DEBUG`.
- [ ] Media strategy for private documents (object storage or authenticated download view) — see `09_file_storage_security_report.md`. Required before storing sensitive documents in production.

## 3. Database and migrations

- [x] No new migration was introduced by this audit (code-only fixes), so no schema rollback is required for these changes.
- [ ] Migration state on the production database is unknown from here; run `manage.py showmigrations` and `migrate --plan` before deploying.
- [ ] Backups: confirm automated PostgreSQL backups, retention window and **restore drill**. A backup that has never been restored is not a verified backup.
- [x] Financial balances are derived from invoices/payments, so no data backfill is needed for the fee-defaulters fix.

## 4. Release procedure (recommended)

1. Tag the release commit; deploy from a clean checkout.
2. `pip install -r requirements.txt` (pins are lower bounds — consider a lock file).
3. `manage.py migrate --noinput` (only when a release contains migrations).
4. `manage.py collectstatic --noinput`.
5. Restart workers; confirm `/healthz` and the login page return 200.
6. Smoke: login, dashboard, Teachers & Staff, Academic Hub, students list, attendance register, fee defaulters PDF, attendance export — as an authorised school admin.
7. Watch error rate and response times for 30 minutes.

## 5. Rollback

- Application-only rollback: redeploy the previous tag; these fixes are code-only, so rollback is safe and needs no data reversal.
- If a release includes migrations, rollback requires the documented reverse migration **or** a restore from the pre-deploy backup — decide per migration, never assume reversibility.
- Never roll back by dropping tables or deleting tenant data to "reset" state.

## 6. Post-deploy verification of this audit's fixes

- [ ] `GET /teacher/<other-school-id>/detail/` as a school admin returns 404.
- [ ] `/attendance/` opens the register; `/teacher/mark-attendance/` opens marking.
- [ ] `/fee-defaulters/pdf/` returns a PDF for a school admin; without login it redirects.
- [ ] `/reports/` and `/examinations/` redirect anonymous visitors to login.
- [ ] Private document URLs are not publicly retrievable.

## 7. Operational readiness still missing

- [ ] Uptime/health monitoring and alerting.
- [ ] Centralised error tracking (e.g. Sentry) with PII scrubbing.
- [ ] Documented incident response, escalation and breach-notification runbook.
- [ ] Restore drill evidence and retention/erasure schedules (`08_tenant_isolation_and_privacy_report.md`).
