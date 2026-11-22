# 13 — Automated Test Results

All results below were produced in this workspace with `DJANGO_SECRET_KEY=test-key DJANGO_DEBUG=0 DJANGO_SETTINGS_MODULE=srms.settings .venv/bin/python manage.py …`. Nothing here is inferred.

## 1. Suites executed during this audit

| # | Command (abridged) | Tests | Result |
|---|---|---:|---|
| T1 | `test results.tests.StaffManagementTests results.tests.StaffPermissionsTests results.tests_task_presets modules.admissions --parallel 1` | 67 | **OK** (run after the Teachers & Staff / Academic Hub redesign) |
| T2 | `test results.tests_tenant_isolation --parallel 1` (first addition: 3 tests) | 3/18 with T1 subset | **OK** |
| T3 | `test results.tests_tenant_isolation results.tests.StaffManagementTests results.tests.StaffPermissionsTests --parallel 1` (after all fixes) | **22** | **OK** |
| T4 | `manage.py check` | — | No issues |
| T5 | `manage.py check --deploy` (`DEBUG=False`) | — | Only `security.W009` |

T3 breakdown: 8 new regression tests (teacher-detail isolation ×2, fee defaulters PDF + export auth ×2, anonymous analytics ×1, attendance route ×2, attendance register render ×1) plus 14 existing staff management/permission tests.

## 2. New regression tests

`results/tests_tenant_isolation.py`

- `TeacherDetailTenantIsolationTests.test_teacher_detail_renders_for_own_school`
- `TeacherDetailTenantIsolationTests.test_teacher_detail_rejects_other_school`
- `FeeDefaultersAndExportTests.test_defaulters_pdf_renders_and_is_tenant_scoped`
- `FeeDefaultersAndExportTests.test_attendance_exports_require_login`
- `AnonymousAnalyticsAccessTests.test_executive_analytics_requires_login`
- `AttendanceRouteTests.test_attendance_url_serves_the_register`
- `AttendanceRouteTests.test_mark_attendance_keeps_its_own_url`
- `AttendanceRouteTests.test_register_renders_for_a_school_admin`

Each one fails against the pre-fix code (verified by the reproductions in `11_error_and_bug_register.md`) and passes now.

## 3. Full-suite status — not a pass

- The full suite is ~1 800 tests and exceeds this environment's five-minute command limit, so it **was not completed**.
- On a clean tree (`7aed087`, before this audit) these tests were already failing and remain outside this change set:
  - `SubscriptionStatusTests` (2 failures)
  - `ReportExportDialogHiddenByDefaultTests`
  - `DefaultersDashboardTests`
  - `SidebarPermissionsTests.test_sidebar_perms_map_reflects_grants`
- No test was skipped, marked expected-failure, or weakened. No assertion was relaxed.

## 4. Coverage gaps

- Unrun in this audit: `modules/payments`, `modules/billing`, `modules/edusport`, HR/payroll, uploads, exports beyond attendance/fee defaulters, and the admissions module on this commit (it passed in the preceding run, T1).
- No coverage measurement (`coverage.py`) was produced.
- No mutation, property-based or concurrency test exists for tenant isolation.

## 5. What this means for readiness

Targeted evidence supports the five corrections. It does **not** support a statement that the whole platform is regression-clean: the full suite must be run to completion (ideally in CI with a database service container) and the pre-existing failures triaged before a READY verdict.
