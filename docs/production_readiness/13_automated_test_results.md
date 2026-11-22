# 13 — Automated Test Results

All runs used:

```bash
export DJANGO_SECRET_KEY=test-key DJANGO_DEBUG=0 DJANGO_SETTINGS_MODULE=srms.settings
.venv/bin/python manage.py test --parallel 1
```

The test database is disposable (`file:memorydb_default?mode=memory`), and no production data was touched.

## 1. Baseline (clean checkout, before any audit change)

| Metric | Result |
|---|---|
| Tests executed | **1,762** |
| Failures | **5** |
| Errors | **42** |
| Duration | 303.0 s |

The 42 errors were **all** the same root cause: `ModuleNotFoundError: No module named 'cryptography'` in `modules/sms/crypto.py` and the billing crypto modules. See BUG-01.

The 5 failures were pre-existing behavioural regressions (BUG-06…10).

## 2. Targeted runs after corrections

| Command / suite | Result |
|---|---|
| `manage.py check` | 0 issues |
| `manage.py check --deploy` | 1 warning: `security.W009` (short audit-only test key) |
| `makemigrations --check --dry-run` | No changes detected |
| `results.tests_production_hardening` + `results.tests_media_security` | **16 tests, OK** |
| `modules.sms modules.email modules.billing modules.payments` (after installing `cryptography`) | **145 tests, OK** |

The 145-test run previously produced 42 errors; all now pass.

## 3. Final full regression (after all corrections)

| Metric | Baseline | Final | Change |
|---|---:|---:|---|
| Tests executed | 1,762 | **1,772** | +10 new hardening tests |
| Failures | 5 | **5** | unchanged (same tests) |
| Errors | 42 | **0** | −42 |
| Duration | 303.0 s | 297.1 s | comparable |

**Final failures (all pre-existing, none in changed code):**

1. `results.tests.SubscriptionStatusTests.test_expiring_subscription_shows_warning`
2. `results.tests.SubscriptionStatusTests.test_dashboard_shows_plan_and_days_left`
3. `results.tests.ReportExportDialogHiddenByDefaultTests.test_dialog_is_hidden_by_default_on_dashboard_load`
4. `results.tests.DefaultersDashboardTests.test_defaulters_page_uses_bulk_queries_not_n_plus_one` (32 queries vs budget 30)
5. `results.tests.SidebarPermissionsTests.test_sidebar_perms_map_reflects_grants`

These are recorded in doc 11 with recommended fixes. They were **not** weakened, skipped or marked expected.

## 4. New test coverage

`results/tests_production_hardening.py`:

- `MediaTenantOwnershipTests` (5): own school 200, other school 404, orphan 404, Control Tower 200, public allow-list 200.
- `LoginThrottleTests` (3): eighth failure allowed / ninth 429, different IP unaffected, successful login clears the counter.
- `TimetableCsrfTests` (2): tokenless POST → 403, GET → 405.

`results/tests_media_security.py` was updated from “any session may read” to “session plus owning school”, with a staff-document ownership case.

## 5. Performance tests observed during the suite

Existing budgets pass, with one exception (BUG-09). Sampled values printed by the suite:

```
PERF control_tower_dashboard       46/90 queries   27.3 ms
PERF school_admin_dashboard        51/80 queries   56.1 ms
PERF hr_dashboard                  41/45 queries   37.7 ms
PERF tuition_dashboard             37/40 queries   26.0 ms
PERF tuition_analytics             39/45 queries   30.8 ms
PERF payroll_runs                  22/25 queries   14.1 ms
PERF payroll_reports               19/25 queries   12.3 ms
```

## 6. What was not run

- No PostgreSQL test run in this audit (the suite defaults to SQLite here). README records a prior 255/255 pass on PostgreSQL, but that was not re-executed now.
- No browser/end-to-end suite (Selenium/Playwright) exists in the repository and none was added.
- No provider-sandbox tests (M-Pesa/KCB/SMS/email) — no credentials.
- No coverage measurement; no mutation testing.
- No load test (doc 14).

## 7. Reproducibility

Every result above is reproducible with the command in §1 on this commit. Failures are deterministic and were captured before and after the changes, proving they are unrelated to the corrections.
