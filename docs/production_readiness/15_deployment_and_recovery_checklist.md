# 15 — Deployment and Recovery Checklist

## 1. Environment variables (names only — never commit values)

| Variable | Required in production | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | **Yes** (50+ random chars) | Sessions, signing, fallback encryption |
| `DJANGO_DEBUG` | Must be `False`/unset | Prevents tracebacks |
| `DJANGO_ALLOWED_HOSTS` | **Yes** | Host header validation |
| `DATABASE_URL` | **Yes** (PostgreSQL) | Otherwise silently falls back to SQLite |
| `DJANGO_DB_SSL_REQUIRE` | Recommended `True` | TLS to managed PostgreSQL |
| `REDIS_URL` | Recommended | Shared cache — required for global login throttling |
| `DJANGO_MEDIA_ROOT` | **Yes** if using a volume | Persistent uploads |
| `DJANGO_SERVE_MEDIA_FILES` | `True` until object storage | Media serving through the protected view |
| `RESEND_API_KEY` or SMTP/provider settings | For email | Otherwise console backend |
| `PAYMENT_ENCRYPTION_KEY` / `SMS_ENCRYPTION_KEY` | **Yes, stable** | Encrypted credentials become unreadable if changed |
| `EMAIL_WEBHOOK_TOKEN` | Recommended | Otherwise webhook accepts unauthenticated events |
| `GPS_DEVICE_TOKEN` | **Yes** | Otherwise GPS ingest is open |
| `WHATSAPP_APP_SECRET` | Recommended | Enables Meta signature verification |
| `PUBLIC_SITE_URL`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Yes | Canonical URLs and CSRF |
| `OPENAI_API_KEY` | Optional | Curriculum RAG |
| `LA_SUITE_MEET_*` | Optional | Self-hosted conferencing |

## 2. Pre-deploy checklist

- [ ] `python manage.py check` → 0 issues
- [ ] `python manage.py check --deploy` → no warnings with the real secret
- [ ] `python manage.py makemigrations --check --dry-run` → no changes
- [ ] `pip install -r requirements.txt` in a clean environment succeeds (verifies C2 dependency fix)
- [ ] Full test suite green (currently 5 known failures — see doc 11; resolve or formally accept)
- [ ] Static files collected (`collectstatic`) and manifest storage working
- [ ] `DJANGO_SECRET_KEY` ≥ 50 chars, unique to this environment
- [ ] `DATABASE_URL` set and reachable; `python manage.py migrate` planned
- [ ] Media volume mounted at `DJANGO_MEDIA_ROOT` and writable
- [ ] `REDIS_URL` set (cache + global login throttling)
- [ ] Email/SMS/payment credentials present and encryption keys stable
- [ ] `GPS_DEVICE_TOKEN`, `EMAIL_WEBHOOK_TOKEN`, `WHATSAPP_APP_SECRET` set
- [ ] Cloudflare SSL mode **Full (strict)**; HSTS enabled only after HTTPS verified
- [ ] `/healthz` reachable through the proxy

## 3. Database migration procedure

1. Take a verified backup (see §4) before migrating.
2. Put the app in maintenance/read-only mode if the migration is destructive (none in this audit).
3. Run `python manage.py migrate` as a one-off release command.
4. Verify `showmigrations` has no unapplied migrations.
5. Smoke-test login, dashboard, one payment callback and one media download.

**Rollback:** restore the pre-migration backup and redeploy the previous release. This audit introduced **no schema migration**, so rollback for its changes is a code revert only.

## 4. Backup and recovery

Documented commands (from `README.md`):

```bash
python manage.py backup_database --keep 30
python manage.py restore_database --list
python manage.py restore_database --file backups/db-YYYY-MM-DD-HHMM.sqlite3 --yes
```

- Backups use SQLite's online backup API with `PRAGMA integrity_check` and retain 30 daily + 12 weekly.
- Restore creates a safety backup first and swaps atomically; restart the app after restore.
- **PostgreSQL production:** the SQLite backup command is not sufficient. Use Railway/managed PostgreSQL automated backups plus `pg_dump` to independent storage, and verify retention and point-in-time recovery.

**Restore drill status: NOT PERFORMED in this audit.** The SQLite tooling was not executed against a disposable copy. A restore must be proven before launch.

## 5. Post-deploy verification

- [ ] `/healthz` → 200
- [ ] Login as each role; dashboard renders
- [ ] A student photo loads for its own school and 404s for another school
- [ ] Payment callback (sandbox) settles once, duplicate is idempotent
- [ ] Email and SMS send from configured providers
- [ ] Static assets return 200 with long cache headers and 304 on revalidation
- [ ] No 500s in the first 15 minutes of logs
- [ ] HSTS/secure cookies present in response headers
- [ ] `robots.txt`/sitemap unaffected on the public site

## 6. Rollback plan

1. Redeploy the previous release image/commit.
2. If data changed, restore the pre-release backup.
3. Invalidate cache (`REDIS_URL` flush) if settings changed.
4. Communicate status and preserve logs for the incident record.

## 7. Monitoring and alerting (recommended)

- Uptime check on `/healthz` **plus** a database-aware readiness check.
- Error-rate alert on 5xx; latency alert on P95 dashboard > 500 ms.
- Payment callback failure and unmatched-settlement alert.
- Disk usage alert for media volume; database size and connection count.
- Backup success/failure alert.

## 8. Unverified operational items

- Production deployment was not performed.
- PostgreSQL migration/backup/restore was not exercised.
- Cloudflare configuration could not be inspected.
- No load or failover test was run.
