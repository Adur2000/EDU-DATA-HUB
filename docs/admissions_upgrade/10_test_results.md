# 10. Test results

Environment: SQLite, `DJANGO_DEBUG=0`, `DJANGO_SECRET_KEY=test-key`,
`DJANGO_SETTINGS_MODULE=srms.settings`, `.venv` dependencies, date 2026-11-22.

## New suite — `modules.admissions`

```
python manage.py test modules.admissions --parallel 1
Ran 34 tests in 4.1s
OK
```

Coverage against the required test list:

| Required test | Test(s) |
|---|---|
| Native application submission | `PublicApplicationTests.test_native_public_application_creates_application` |
| Google Forms connection | `ConnectionManagementTests.*` (URL parse, draft status, secret, rotation, activation rule) |
| Apps Script authentication | `GoogleFormsSecurityTests.test_accepts_valid_submission_and_creates_application` |
| Invalid signatures | `test_rejects_missing_signature`, `test_rejects_wrong_secret` |
| Expired timestamps | `test_rejects_replayed_old_timestamp` |
| Duplicate webhook submissions | `test_duplicate_response_id_does_not_create_another_application`, `test_identical_payload_with_new_id_never_creates_a_second_application` |
| Duplicate applicants | reconciliation path above (single application asserted) |
| Field mapping | `FieldMappingTests.test_date_and_gender_and_class_are_coerced`, `test_unmatched_class_reports_an_error` |
| Missing required fields | `test_missing_required_field_fails_and_shows_error` |
| File upload security | `DocumentAccessTests.test_document_download_is_tenant_scoped` (+ private media prefix in `srms/urls.py`) |
| Synchronisation failure and retry | `test_failed_submission_can_be_retried` |
| Application review | dashboard section render + decision/status actions in `AdmissionsDashboardTests.test_all_sections_render` |
| Offer generation | `EnrolmentTests.test_offer_issue_and_letter` |
| Offer acceptance | `test_offer_acceptance_required_when_configured` |
| Payment verification | `test_payment_rule_blocks_enrolment_until_verified` |
| Student provisioning | `test_enrol_creates_one_student_and_reuses_registration` |
| Parent linking | same test (portal provisioning runs; failures are recorded, not fatal) |
| Class placement | `test_enrol_creates_one_student_and_reuses_registration` asserts `student_class` |
| Re-enrolment | lifecycle action + `admissions` section test |
| Cross-tenant isolation | `test_other_tenants_application_is_not_reachable`, `test_other_school_form_cannot_write_into_this_school`, `test_document_download_is_tenant_scoped`, `test_csv_report_only_contains_this_school` |
| Existing registration regression | `test_existing_student_registration_still_works` (+ full suite below) |
| Oversized payload | `test_rejects_oversized_payload` |
| Paused connection | `test_rejects_paused_connection` |
| Secret never listed | `test_secret_never_appears_in_the_connection_list` |

## Full project suite

```
python manage.py test --parallel 1
Ran 1806 tests in 295.1s
FAILED (failures=5)
```

**0 errors.** The five failures are the same pre-existing ones recorded before
this upgrade:

1. `results.tests.SubscriptionStatusTests.test_dashboard_shows_plan_and_days_left`
2. `results.tests.SubscriptionStatusTests.test_expiring_subscription_shows_warning`
3. `results.tests.ReportExportDialogHiddenByDefaultTests.test_dialog_is_hidden_by_default_on_dashboard_load`
4. `results.tests.DefaultersDashboardTests.test_defaulters_page_uses_bulk_queries_not_n_plus_one`
5. `results.tests.SidebarPermissionsTests.test_sidebar_perms_map_reflects_grants`

The sidebar failure was re-run against a clean worktree at commit `7aed087`
(before this upgrade) and fails there identically, confirming it is not caused by
this change.

A targeted regression run of `results.tests.SidebarPermissionsTests`,
`results.tests_layout_integrity`, `results.tests_isolation` and
`modules.discipline`: 79 tests, 1 failure (the same pre-existing sidebar
assertion).

## Assertions not run here

* A real Google Form → Apps Script → endpoint delivery (no Google account or
  Workspace tenant in this environment). The endpoint was exercised with locally
  generated HMAC signatures covering success, bad signature, stale timestamp,
  paused connection, oversized body and duplicate delivery.
* PostgreSQL. Tests ran on SQLite only.
* Browser click-through of every dashboard action. Pages were rendered in tests
  and the public page and login redirect were checked over HTTP on the running
  preview server; interactive flows were not clicked.
