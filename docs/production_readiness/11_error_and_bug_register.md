# 11 — Error and Bug Register

Severity scale: CRITICAL (breach/tenant leak/payment integrity), HIGH (major workflow/vulnerability), MEDIUM (significant functional/performance), LOW (minor), INFORMATIONAL.

## A. Resolved in this audit

| ID | Portal/Module | File | Description | Root cause | Correction | Test | Status |
|---|---|---|---|---|---|---|---|
| BUG-01 | All / security | `requirements.txt` | Production install lacked `cryptography`, so SMS and payment secret encryption/decryption crashed (42 test errors) | Dependency declared only in `pyproject.toml` | Added `cryptography>=49.0.0` to production requirements | `modules.sms/email/billing/payments` → 145 tests OK | **Fixed** |
| BUG-02 | Media / privacy | `srms/urls.py`, `results/media_access.py` | Any signed-in user could open another school's student/staff documents and payslips | Session was treated as authorisation | Tenant ownership resolver, deny-by-default for sensitive prefixes | 16 media/hardening tests | **Fixed** |
| BUG-03 | Timetable | `results/views.py` | `/timetable/move/` was CSRF-exempt and state-changing | Decorator left from an earlier AJAX implementation; no current caller needs it | Removed `@csrf_exempt`, added `@require_POST` | CSRF 403 / GET 405 tests | **Fixed** |
| BUG-04 | Auth | `results/views.py` | `login_view`, `logout_view`, `performance_level` defined twice; second silently overrode first | Copy-paste during a refactor | Removed the duplicated 102-line block | Import/test suite; single definition verified | **Fixed** |
| BUG-05 | Auth / security | `results/login_throttle.py`, `results/views.py` | Unlimited login attempts enabled brute force and CPU exhaustion | No rate limiting on `/login/` | Cache-backed lockout (8 per IP+user, 40 per IP / 15 min) | 3 throttle tests | **Fixed** |

## B. Open defects found by the baseline suite

Baseline run: **1,762 tests, 5 failures, 42 errors**. The 42 errors were all BUG-01 and are resolved. The 5 failures below are **pre-existing on `main`** and remain open.

| ID | Severity | Test | Observation | Likely cause | Recommendation |
|---|---|---|---|---|---|
| BUG-06 | MEDIUM | `results.tests.SubscriptionStatusTests.test_expiring_subscription_shows_warning` | Dashboard HTML does not contain `sub-warn` for an expiring subscription | Warning banner markup/condition drifted from the test contract | Inspect the subscription banner template and context; restore the warning or update the test with product sign-off |
| BUG-07 | MEDIUM | `results.tests.SubscriptionStatusTests.test_dashboard_shows_plan_and_days_left` | Expected plan/days-left text missing from dashboard | Same banner/context regression as BUG-06 | Fix together with BUG-06 |
| BUG-08 | MEDIUM | `results.tests.ReportExportDialogHiddenByDefaultTests.test_dialog_is_hidden_by_default_on_dashboard_load` | `.report-dialog-overlay[hidden]` not present on load | Dialog markup no longer uses the `hidden` attribute | Restore `hidden` initial state (prevents a flash/overlay on load) |
| BUG-09 | MEDIUM | `results.tests.DefaultersDashboardTests.test_defaulters_page_uses_bulk_queries_not_n_plus_one` | 32 queries vs budget 30 | Extra per-row lookup in the defaulters view/template | Profile with `CaptureQueriesContext`, remove the N+1, keep budget |
| BUG-10 | LOW | `results.tests.SidebarPermissionsTests.test_sidebar_perms_map_reflects_grants` | Permission map does not reflect granted capabilities | Sidebar permission mapping drifted from `StaffPermission` fields | Regenerate the map from the permission model |

These failures are **not** caused by the corrections in this audit: they were captured before any code change, on a clean checkout, and the affected code paths were not modified.

## C. Other findings (no failing test)

| ID | Severity | Area | Finding | Status |
|---|---|---|---|---|
| BUG-11 | HIGH (ops) | Settings | Silent SQLite fallback in production if `DATABASE_URL` is missing | Open — recommend fail-fast |
| BUG-12 | MEDIUM | Health | `/healthz` returns 200 without checking DB/cache | Open |
| BUG-13 | MEDIUM | Privacy | No retention/erasure workflow for student, health, payroll and audit data | Open |
| BUG-14 | MEDIUM | Media | Several private prefixes remain session-gated only (FS-01) | Open |
| BUG-15 | MEDIUM | Auth | Throttle is per-process under LocMemCache; set `REDIS_URL` for global enforcement | Open (configuration) |
| BUG-16 | LOW | Code health | Five duplicate top-level definitions remain by design (`get_school`, `teacher_list`, `edit_teacher`, `generate_receipt_pdf`, `student_statement`); the first copies are dead code | Open — clean up in a focused refactor |
| BUG-17 | LOW | Observability | No APM, no alerting on callback failures, no error budget | Open |

## D. Error-handling assessment

- No bare `except:` blocks; broad handlers around integrations log with `logger.exception`.
- Payment callbacks acknowledge to stop retries but record failures in logs.
- Custom CSRF failure page avoids a raw Django 403.
- Production `DEBUG` defaults to False, so tracebacks are not shown to users.
- No exception was suppressed merely to make output cleaner during this audit.
