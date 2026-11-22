# 01 — System Architecture Inventory

**Project:** EduData Hub (`srms`)
**Audit date:** 22 November 2026
**Commit audited:** `6130913` + this audit branch (`freebuff/92e5a246ebc8d2bf97811c10`)
**Environment audited:** development checkout (SQLite, `DEBUG=False` settings check + `DEBUG=True` request probes). No staging or production infrastructure was reachable from this workspace.

## 1. Stack (measured, not assumed)

| Layer | Implementation | Evidence |
|---|---|---|
| Framework | Django 6.0.x (Python 3.12 venv) | `requirements.txt`: `Django>=6.0.7,<6.1` |
| Apps | 29 installed Django apps, **369 models** | `apps.get_app_configs()` / `get_models()` |
| Code size | **626** Python files, **614** HTML templates | repository walk (excluding `.venv`, `artifacts`) |
| Database | SQLite in this checkout; PostgreSQL via `DATABASE_URL` + `psycopg[binary]` in deployment | `srms/settings.py` `DATABASES` |
| Cache | LocMemCache by default, `django.core.cache.backends.redis.RedisCache` when `REDIS_URL` is set | `CACHES` |
| Template caching | `cached.Loader` whenever `DJANGO_CACHE_TEMPLATES` (default: `not DEBUG`) | settings lines 217–233 |
| Sessions | DB-backed sessions; `SESSION_COOKIE_SECURE`/`CSRF_COOKIE_SECURE` follow `DEBUG` | settings |
| Static files | WhiteNoise + `GZipMiddleware` + `ConditionalGetMiddleware` | `MIDDLEWARE` (17 entries) |
| Serving | Gunicorn (`gunicorn>=26.0.0`) behind Railway; Uvicorn/ASGI also present (`srms.asgi`) | requirements + preview command |
| PDF/Excel | `xhtml2pdf`, `reportlab`, `openpyxl`, `pypdf`, `qrcode`, `python-docx` | requirements |
| Integrations | M-Pesa/payment gateways, SMS (`modules/sms`, Fernet-encrypted credentials), email via `django-anymail`, OpenAI client | requirements, module tree |

## 2. Apps and modules

- Core: `results` (school portal, 437 routes, the largest surface), `srms` (project), `website` (42 routes, public marketing + Control Tower website tools).
- Portal modules under `modules/`: `admissions`, `payments`, `billing`, `sms`, `email`, `communication`, `library`, `transport`, `health`, `sports`, `edusport`, `erp`, `boardroom`, `alumni`, `curriculum`, `accommodation`, `discipline`, `documentation`, `onboarding`, `example`.
- Cross-cutting services: `results/middleware.py` (feature-access cache, `NoStoreHTMLMiddleware`, `AuditMiddleware`, active-user tracking), `results/password_policy.py` (forced password change), `modules/billing/middleware/plan_limit.py` (plan limits).

## 3. Request pipeline (17 middleware, order matters)

1. `SecurityMiddleware` 2. `CloudflareRealIPMiddleware` 3. `GZipMiddleware` 4. `WhiteNoiseMiddleware` 5. `SessionMiddleware` 6. `CommonMiddleware` 7. `ConditionalGetMiddleware` 8. `CsrfViewMiddleware` 9. `AuthenticationMiddleware` 10. `FeatureAccessCacheMiddleware` 11. `NoStoreHTMLMiddleware` 12. `AuditMiddleware` 13. `ActiveUserMiddleware` 14. `ForcePasswordChangeMiddleware` 15. `MessageMiddleware` 16. `XFrameOptionsMiddleware` 17. `PlanLimitMiddleware`.

Observations:

- `NoStoreHTMLMiddleware` sets private/no-store on HTML responses — good for tenant privacy, but it means per-user HTML is never browser-cached (accepted trade-off).
- `FeatureAccessCacheMiddleware` uses the default cache. With LocMemCache and multiple Gunicorn workers, plan/feature changes propagate per-worker; with `REDIS_URL` they are shared. This is documented in `16_remaining_risks_and_recommendations.md`.
- `AuditMiddleware` writes an audit record per request; its cost is included in the measured baselines.

## 4. Authentication and authorisation

- Session authentication with roles on `User.role` (`admin`, `teacher`, `parent`, `student`, `accountant`, `ceo`, `super_admin`, …), `school` FK for tenant binding, superusers with `school=None` for Control Tower.
- `@login_required` + `@require_perm("<field>")` decorators. `require_perm` maps UI lock keys to `TeacherPermission` / `StaffPermission` booleans and denies by redirect (never silent 404) for teachers; admins bypass.
- Object-level scoping is done with `get_school(request.user)` and `get_object_or_404(..., school=...)`. **One endpoint missed this** (`teacher_detail`), corrected in this audit (see `12_implemented_corrections.md`).
- `PlanLimitMiddleware` enforces subscription plan limits server-side.

## 5. Data model highlights

- 369 models across `results` and `modules`; multi-tenant roots are `School` and `SchoolSubscription`; every tenant table carries a `school` FK (verified on `Student`, `Teacher`, `StaffRecord`, `Invoice`, `Fee`, `Attendance`, results/materials).
- Financial model: `Invoice` (`grand_total`, `paid_amount`, `balance`, `status`) + `Fee` (payment records, `related_name="payments"`); `Student.total_invoiced`, `total_paid`, `balance`, `is_defaulter` are computed properties using `Decimal`.
- Two legacy fee columns (`Student.fee_due`, `Student.fee_paid`) referenced by `fee_defaulters_pdf` **no longer exist** — the endpoint raised `FieldError` on every request (fixed in this audit).

## 6. Background and scheduled work

- Management commands under `results/management/commands/` (including `system_health_check.py`) and module services; no Celery/Redis queue was found. Scheduled execution therefore relies on the hosting platform's cron, which was not inspectable from this workspace — recorded as an operational limitation.

## 7. Architecture findings summary

| # | Finding | Severity |
|---|---|---|
| A1 | `teacher_detail` had no tenant scoping (any admin could read another school's teacher profile) | CRITICAL (fixed) |
| A2 | Duplicate `attendance/` route shadowed the attendance register | HIGH (fixed) |
| A3 | `fee_defaulters_pdf` referenced removed model fields → guaranteed 500 | HIGH (fixed) |
| A4 | Attendance Excel/PDF exports had no `login_required` → 500 for anonymous users | HIGH (fixed) |
| A5 | Control Tower `/reports/` and `/examinations/` analytics were readable anonymously | HIGH (fixed) |
| A6 | LocMemCache default splits feature-access cache across workers unless `REDIS_URL` is set | MEDIUM (documented) |
| A7 | Two legacy fee columns still referenced in code paths | HIGH (fixed) |

## 8. Verification limits

- No production/staging credentials, database, Redis, Railway logs, CDN or APM data were available; nothing in this document is a statement about the deployed environment's behaviour.
- Model/app/route counts were generated from this checkout's live Django registry, not from documentation.
