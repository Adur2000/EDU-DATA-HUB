# 01 — System Architecture Inventory

**Audit date:** 22 November 2026
**Repository:** `Adur2000/EDU-DATA-HUB`, branch audited: `freebuff/92e5a246ebc8d2bf97811c10` (based on `main` @ `ba06c67`)
**Auditor role:** combined principal engineer / Django / performance / security / privacy / DevOps / QA review

## 1. Runtime and framework

| Item | Observed value | Evidence |
|---|---|---|
| Language | Python 3.12.3 | `python3 --version` |
| Framework | Django 6.0.10 (declared `>=6.0.7,<6.1`) | `django.get_version()`; `requirements.txt` |
| Project package | `srms` (`settings.py`, `urls.py`, `wsgi.py`, `asgi.py`, `middleware.py`, `password_hashers.py`) | repository |
| Settings module | `srms.settings` | `manage.py`, `gunicorn.conf.py` |
| WSGI server | Gunicorn 26, `gthread`, default 2 workers × 4 threads, `preload_app` | `gunicorn.conf.py` |
| Application size | 609 Python files, ~143,394 LOC (excluding migrations), 601 HTML templates | `find`/`wc` |
| Data model | 357 Django models, 373 physical tables, 173 migration files | runtime introspection |
| Routing | 1,488 URL patterns, 765 of them contain dynamic segments (`<int:pk>` etc.) | `get_resolver()` walk |
| Installed apps | 28 app configs (22 project apps incl. `website`, core `results`, and 19 feature modules) | `INSTALLED_APPS` |

## 2. Application modules

| App | Role | Mount |
|---|---|---|
| `results` | Core: users/auth, schools, students, staff, results, fees, timetable, HR/payroll, portals, Control Tower, offers | `/` (catch-all include) |
| `website` | Public marketing site, contact/demo requests, site pages | `/` (first include) |
| `modules.transport` | Routes, vehicles, GPS ingest, parent tracking | `/modules/transport/` |
| `modules.health` | Health passports, allergies, clinic visits | `/modules/health/` |
| `modules.communication` | Conversations, notifications, news, WhatsApp | `/modules/communication/` |
| `modules.boardroom` | Governance meetings and papers | `/modules/boardroom/` |
| `modules.erp` | Assets, procurement, inventory | `/modules/erp/` |
| `modules.library` | Catalogue, loans, revision materials, e-books | `/modules/library/` |
| `modules.sports` / `modules.edusport` | School sport and multi-tenant sports platform | `/modules/sports/`, `/edusport/` |
| `modules.alumni` | Alumni registry, fundraising, M-Pesa donations | `/modules/alumni/` |
| `modules.curriculum` | Schemes of work, lessons, resources, RAG search | `/modules/curriculum/` |
| `modules.payments` | M-Pesa Daraja / KCB payment initiation and callbacks | `/modules/payments/` |
| `modules.billing` | Subscriptions, plans, invoices, dunning, payment rails | `/modules/billing/` |
| `modules.sms` / `modules.email` | SMS and email providers, queues, suppression | `/modules/sms/`, `/modules/email/` |
| `modules.accommodation` | Dormitories, beds, allocations | `/modules/accommodation/` |
| `modules.discipline` | Behaviour records and notifications | `/modules/discipline/` |
| `modules.documentation` | Help centre, Subscription & Offers Centre, payment settings | `/documentation/` |
| `modules.onboarding` | Digital contracts and signed copies | `/onboarding/` |
| `modules.example` | Template/scaffold module | `/modules/example/` |

## 3. Request pipeline (middleware order)

1. `SecurityMiddleware`
2. `srms.middleware.CloudflareRealIPMiddleware` — trusts `CF-Connecting-IP`/`X-Forwarded-For` only from Cloudflare or private proxy ranges.
3. `GZipMiddleware` — before WhiteNoise so static payloads are compressed.
4. `WhiteNoiseMiddleware` — fingerprinted static files, one-year cache.
5. `SessionMiddleware`, `CommonMiddleware`, `ConditionalGetMiddleware`, `CsrfViewMiddleware`, `AuthenticationMiddleware`.
6. `results.middleware.FeatureAccessCacheMiddleware` — per-request plan/feature memo.
7. `results.middleware.NoStoreHTMLMiddleware` — authenticated HTML is never cacheable.
8. `results.middleware.AuditMiddleware`, `ActiveUserMiddleware`.
9. `results.password_policy.ForcePasswordChangeMiddleware`.
10. `MessageMiddleware`, `XFrameOptionsMiddleware`.
11. `modules.billing.middleware.plan_limit.PlanLimitMiddleware` — subscription enforcement.

**Observation:** the pipeline is long but purposeful. Every request pays for feature-access resolution, audit and presence even on static/health endpoints; this is a documented optimisation opportunity, not changed in this audit because reordering can alter subscription and audit semantics.

## 4. Authentication and authorisation

- Custom user model `results.User` with school FK and role field (`ROLE_CHOICES`).
- Backends: `ModelBackend`, `results.portal.PortalBackend` (`SCHOOLCODE:ID` student / `SCHOOLCODE:PHONE` parent logins), `results.auth_backends.TolerantUsernameBackend`.
- Argon2id primary hasher (`srms.password_hashers.Argon2PasswordHasher`) with PBKDF2/SHA1/Scrypt retained for existing hashes.
- Password policy validators (similarity, minimum length, common, numeric); first-login forced password change; self-service reset with one-hour tokens.
- Server-side authorisation helpers: `results/decorators.py` (`require_perm`), `results/utils/permissions.py` (`has_access`), `results.feature_access.py`, module-specific tenant gates.
- Control Tower roles: `ceo`, `super_admin`, plus Django `is_superuser`.

## 5. Data layer

- **Development / preview / test:** SQLite with WAL, `synchronous=NORMAL`, `busy_timeout=5000`, `transaction_mode=IMMEDIATE`.
- **Production:** PostgreSQL via `DATABASE_URL` (`dj-database-url`), persistent connections (`conn_max_age=600`, health checks), optional SSL requirement.
- Migration state is clean (`makemigrations --check --dry-run` → “No changes detected”).
- Financial precision uses `DecimalField` in the billing/payment models; no float columns were introduced by this audit.

## 6. Static, media and storage

- `STATIC_ROOT=staticfiles/` (10 MB collected); WhiteNoise manifest storage in production; one-year max-age.
- `MEDIA_ROOT` configurable (`DJANGO_MEDIA_ROOT`), local `FileSystemStorage`; `/media/` is served through `srms.urls.protected_media`, not a blanket static handler.
- Public media allow-list: `website_media/`, `branding/`, `school_logos/`, `email_branding/`, `transport/qr/`.
- Never served directly: `revision_materials/`, `onboarding/`.
- This audit added tenant ownership enforcement for `student_photos/`, `teacher_photos/`, `staff_photos/`, `staff_documents/`, `payslips/`.

## 7. Caching and background work

- Cache: `LocMemCache` by default; Redis when `REDIS_URL` is set (`django.core.cache.backends.redis.RedisCache`).
- No Celery/RQ worker is installed. Email and SMS use in-request queues/outbox tables processed inline; scheduled work is via management commands (e.g. `backup_database`, `prune_vehicle_positions`, billing periodic, reminders).
- Gunicorn recycles workers (`max_requests=1000`, jitter 100), bounding slow memory growth.

## 8. External integrations

| Service | Purpose | Credentials (env names only) | Timeout |
|---|---|---|---|
| Safaricom Daraja | M-Pesa STK push and callback | `MPESA_CONSUMER_KEY`, `MPESA_CONSUMER_SECRET`, `MPESA_PASSKEY`, shortcode vars | 15–20 s |
| KCB Buni | Bank STK / payment rail | configured in Control Tower, encrypted at rest | 20 s |
| Celcom Africa | SMS | encrypted DB fields per school | 20 s |
| Resend / Mailgun / SMTP | Email | `RESEND_API_KEY`, DB provider settings | 20 s |
| WhatsApp Cloud API | Messaging webhook + send | `WHATSAPP_APP_SECRET` | Meta SDK / HTTP |
| La Suite Meet | Video conferencing | `LA_SUITE_MEET_URL`, `LA_SUITE_MEET_API_KEY`, `LA_SUITE_MEET_SECRET` | n/a |
| OpenAI | Curriculum RAG (optional) | `OPENAI_API_KEY` | SDK default |

## 9. Deployment and operations

- Railway (`railway.json`, `Procfile`) behind Cloudflare; `SECURE_PROXY_SSL_HEADER`, HSTS (1 year, subdomains, preload), secure cookies, `X-Frame-Options: DENY`, nosniff, same-origin referrer/opener policy.
- Health endpoint `GET /healthz` returns 200 text (no dependency check).
- Logging: structured console to stdout; `django.request` ERROR also mailed to admins when configured.
- Backups: `manage.py backup_database` / `restore_database` using SQLite online backup, integrity check, 30 daily + 12 weekly retention, `scripts/backup_db.sh`.
- Media is a local/volume path until object storage is adopted.

## 10. Environment determination

`DJANGO_DEBUG` defaults to **False**, and `SECRET_KEY` is mandatory in that mode. This checkout ran with `DJANGO_DEBUG=0` against local SQLite. **No staging or production infrastructure, credentials or customer data were available to this audit.** All performance figures are local, synthetic/low-volume measurements, not production latencies.

## 11. Architecture risks noted (not all changed)

1. `results/views.py` is 18,317 LOC and contains duplicate definitions where a later definition silently overrides an earlier one (`get_school`, `teacher_list`, `edit_teacher`, `generate_receipt_pdf`, `student_statement`). The duplicates were verified as intentional aliases/improved overrides except the auth block, which this audit removed. This remains a maintainability and review hazard.
2. `protected_media` originally treated “authenticated” as “authorised”, which is unsafe in a multi-tenant product (fixed).
3. Webhooks for email and GPS fail open when their shared token is unset; payment callbacks have no provider signature (documented residual risk).
4. No background worker means slow integrations can lengthen request latency; timeouts bound the damage.
5. SQLite in development masks PostgreSQL-specific query plans; production index verification requires `EXPLAIN (ANALYZE, BUFFERS)` on staging.

## 12. Evidence commands

```bash
python manage.py check
python manage.py check --deploy
python manage.py makemigrations --check --dry-run
python scripts/perf_probe.py
python manage.py test
```
