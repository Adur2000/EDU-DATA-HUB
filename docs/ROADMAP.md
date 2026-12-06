# Improvement roadmap — status after the operations pass

This file tracks the twelve recommendations from the production-readiness review
(`docs/production_readiness/16_remaining_risks_and_recommendations.md` and the
follow-up list). Each item says what shipped, what is left, and what is needed
to finish it. Nothing here is a claim that the platform is production-ready.

Legend: **Shipped** · **Partly** · **Open**

| # | Item | Status | Where |
|---|---|---|---|
| 1 | CI for tests + `check --deploy` | **Shipped** | `.github/workflows/ci.yml` |
| 2 | Off-site backups + restore drill | **Shipped (code)** | `results/backups.py`, `backup_database --drill` |
| 3 | Mailer fails loudly | **Shipped** | `results/readiness.py`, `results/checks.py`, `/healthz` |
| 4 | Error tracking / incident centre | **Open** | needs a DSN or a new model + page |
| 5 | Media off the container | **Partly** | private reads are gated (`srms/urls.py`); storage is still local |
| 6 | Tenant-isolation tests per module | **Partly** | `results/tests_tenant_isolation.py`, `results/tests_isolation.py` |
| 7 | Rate limits on credential surfaces | **Partly** | `/login/` and now `/portal-login/`; payslip + Redis pending |
| 8 | Payment callback hardening | **Open** | needs a Daraja sandbox |
| 9 | Self-serve trial | **Open** | product work |
| 10 | Staff MFA + session visibility | **Open** | product work |
| 11 | Privacy / data-subject operations | **Open** | partly legal |
| 12 | Hygiene sweep (CSP, pip-audit, CWV) | **Partly** | `pip-audit` job added; CSP and real-host CWV open |

## 1. CI — shipped

`.github/workflows/ci.yml` runs on every push to `main` and every pull request:

* `manage.py check`
* `manage.py makemigrations --check --dry-run` (a forgotten migration now fails)
* the full test suite, **serially** — the suite crashes Django's parallel runner
  in some modules (`TypeError: cannot pickle 'traceback' object`), so `--parallel`
  is not usable yet
* a separate job with `DJANGO_DEBUG=0` running `check --deploy --fail-level ERROR`
* a non-blocking `pip-audit` job, so new CVEs are visible without freezing work

It uses SQLite on purpose: the suite is written against it and no service
container is needed. Add a Postgres matrix once the suite is green there too.

## 2. Backups — shipped, needs a bucket

`backup_database` already made a verified, online copy and applied retention.
What was missing is that the copy never left the container. Now:

* setting `BACKUP_S3_BUCKET` (Cloudflare R2 / S3 / B2 / MinIO) uploads the
  verified dump after the integrity check; credentials come from
  `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`
* a failed upload records a failed `results.BackupLog` row **and exits non-zero**,
  so the nightly cron cannot look successful while the only copy is on an
  ephemeral disk
* `backup_database --drill` restores the new dump into a temporary database,
  re-runs `PRAGMA integrity_check` and counts users/schools/students — a
  rehearsal that never touches live data

To finish: create the bucket, set the five variables in Railway, add
`--drill` to the weekly cron, and run one real `restore_database` against a
staging copy. `boto3` is in `requirements.txt` but imported lazily, so nothing
loads it until a bucket is configured.

## 3. Mailer — shipped

`/healthz` now returns a readiness JSON and `check --deploy` warns when the
mailer cannot deliver:

```json
{"status": "degraded", "degraded": ["email"],
 "checks": {"email": {"ok": false, "backend": "EmailBackend",
                      "delivers_mail": false, "staff_recipients": 1,
                      "timeout_seconds": 10}}}
```

`/healthz` deliberately stays **200**: the preview supervisor restarts the
worker after three non-200 probes, and a misconfigured mailer must not bounce a
server that is serving pages. Alert on `status != "ok"`. Checks:
`results.W010` (email not delivered) and `results.W011` (ADMINS empty).

## 4. Error tracking — open

`LOGGING` writes to console and `AdminEmailHandler`, which itself needs a working
mailer. Two options, in order of cost:

1. `SENTRY_DSN` + `sentry-sdk` initialised in `srms/settings.py` (one function,
   no schema change). Do this first; it is an hour and gives real-host stack
   traces and latency percentiles.
2. The in-house "Error & Incident Centre" from §16.3, built on `AuditLog` — only
   worth it if a third-party DSN is not acceptable to the schools.

Either way the next step is alerting on error rate, not just collection.

## 5. Media — half done

Good news from the audit pass: `/media/` is no longer freely served.
`srms/urls.py` only serves an allow-list publicly (logos, marketing, QR codes);
everything else needs a signed-in user **and** passes
`results.media_access.user_may_read_media`, and revision materials are never
served directly. What remains is durability and scaling: `STORAGES["default"]`
is still `FileSystemStorage`, so uploads vanish on a redeploy without a volume
and a second replica breaks. Migration path is already written in
`docs/DEPLOYMENT.md` §4 (R2 + `django-storages` + signed URLs); it needs the
bucket and a file copy, no model changes.

## 6. Tenant isolation — partly

`results/tests_tenant_isolation.py` covers student/teacher/staff CRUD, and the
`teacher_detail` IDOR is fixed. Still unproven: EduSport, Tuition, HR/payroll
and the parent/student portals. The reusable shape is two synthetic schools and
one assertion per detail/export/PDF route ("school B gets 404, not school A's
object"), which is mostly boilerplate on top of what exists.

## 7. Rate limits — partly

`/login/` has an 8-per-identity / 40-per-IP lockout in `results/login_throttle.py`
and portal password reset is limited to 3 per hour per IP. This pass added the
same guard to **`/portal-login/`**, which was the real hole: portal identifiers
are short (`CODE:STUDENT-ID`, `CODE:PHONE`) and the form ran a password hash per
attempt with no limit at all.

Still open: payslip verification, and the fact that counters are per-process
unless `REDIS_URL` is set. Redis also fixes the cold dashboard path (60 queries
per worker per minute) and makes sessions/logins consistent across workers.
Set `REDIS_URL` in Railway before the first term starts.

## 8. Payments — open

Needs a Daraja sandbox and a live callback URL. The harness to build: replay a
callback twice (idempotency), tamper the signature (must be rejected), and call
the callback without a prior STK push (must not activate a plan). Nothing was
changed here; guessing at a money path without the gateway is worse than
leaving it visibly open.

## 9–10. Trial signup and staff MFA — open

Both are product features rather than fixes, and both are multi-day. Trial
signup reuses `SchoolSubscription.create_trial` (already called on first login
of a school with no subscription) and the plan-limit middleware; MFA can sit on
Django's session table plus `django-otp`/TOTP for `ceo`/`superuser`/school
admins. They were deliberately not started here: they change user-visible flows
and deserve their own review cycle.

## 11. Privacy operations — open

A subject export/erasure command and a retention policy are still missing. This
needs a decision on what "erasure" means when finance and audit rows must be
kept (the defensible answer is anonymise the person, keep the transaction), so
it should be written with the DPO rather than guessed at in code.

## 12. Hygiene — partly

`pip-audit` now runs in CI. Open: a report-only CSP (inline scripts are
everywhere, so enforce only after moving them), nine duplicate URL
registrations, and the real-host Lighthouse run (Phase 7 of
`docs/performance.md`) that would replace local TTFB numbers with LCP/CLS/INP.

## Suggested next three moves

1. Set `RESEND_API_KEY` and `BACKUP_S3_BUCKET` in Railway, then run
   `backup_database --drill` once and confirm `/healthz` is `ok`.
2. Watch the first CI run to green; fix whatever it surfaces. That is the
   gate that makes the remaining items safe to ship.
3. `SENTRY_DSN` next — it is the only way a 500 finds you before a school
   phones, and it supplies the real-host numbers the perf plan still lacks.

## Known test debt (must be cleared first)

The full suite ran on 6 Dec 2026: **2,156 tests, 12 failures, 0 errors, 482 s**.
None of them are caused by the operations work above; every one is an
assertion about UI or behaviour that changed in an earlier redesign and was
never updated. Until they are, the CI `tests` job is red on every push — which
is the correct signal, but it must not stay that way.

| Test | Assertion that no longer matches |
|---|---|
| `results.tests.DemoModeTests.test_login_page_offers_demo_mode` | expects the phrase "Proceed to my account"; the login page now offers "Open Demo mode" and a Login button |
| `results.tests.ReportExportDialogHiddenByDefaultTests.test_dialog_is_hidden_by_default_on_dashboard_load` | expects `id="reportDialog" hidden`, `.report-dialog-overlay[hidden]` and `dialog.hidden = false` on the dashboard |
| `results.tests.SidebarPermissionsTests.test_permission_table_has_all_sidebar_columns` | expects an "Accounting" column; the dashboard card is now a granted-count summary |
| `results.tests.SidebarPermissionsTests.test_sidebar_perms_map_reflects_grants` | `_sidebar_perms(user)["transport"]` is False after a `TeacherPermission` grant |
| `results.tests.StaffPermissionsTests.test_permission_table_lists_teachers_and_staff` | expects "Perm Teacher"/"Perm Staff" rows on the dashboard card (now empty state + Manage Permissions link) |
| `results.tests.SubscriptionStatusTests.test_dashboard_shows_plan_and_days_left` | expects "Paid Plan", "45 days left", `sub-ok`, "Live countdown" |
| `results.tests.SubscriptionStatusTests.test_expiring_subscription_shows_warning` | expects `sub-warn` and "10 days left" |
| `results.tests_csrf_recovery.CsrfRecoveryTests.test_signed_in_stale_token_gets_a_recoverable_page` | expects 403; same-site tolerance now accepts the POST (200) |
| `results.tests_csrf_recovery.CsrfRecoveryTests.test_signed_out_stale_token_returns_to_a_fresh_login` | expects a redirect to `/login/`, gets the dashboard |
| `results.tests_help_ui.HelpReachoutSettingsTests.test_empty_directory_shows_guidance_not_cards` | expects "has not published reachout details" |
| `results.tests_help_ui.HelpReachoutSettingsTests.test_help_page_is_two_in_page_tabs_with_documentation` | expects "1 article" in the new tabbed help page |
| `results.tests_isolation.TenantIsolationTests.test_dashboard_shows_only_the_callers_school_data` | expects the learner name "Alpha Learner" in the dashboard body |

Each needs a decision, not a sed: is the current UI intended, or is this a real
regression? Fix the product where the test encodes a requirement; update the
test (and say so in the commit) where the product deliberately changed. Do not
mark them `expectedFailure` — that hides a real suite from the person who has
to trust it later.
