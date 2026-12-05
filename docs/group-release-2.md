# Release 2 — implemented (Gate 3)

Status: **implemented and tested in the worktree; not merged, not deployed.**
Sections 7 and 8.1–8.7 of the approved specification.

---

## 1. Snapshots (§7)

| Piece | File |
|---|---|
| Metric computation (one place) | `results/snapshots.py::compute_school_metrics` |
| Definition table | `results/snapshots.py::METRIC_DEFINITIONS` (mirrored in `docs/group-metrics.md`) |
| Nightly writer | `results/management/commands/snapshot_school_kpis.py` |
| Storage | `results.SchoolKpiSnapshot` (one per school per day, unique constraint) |

- Cron: `0 2 * * *  .venv/bin/python manage.py snapshot_school_kpis`.
- Group pages (`/group/`, `/group/hr/`, `/group/finance/`) read stored
  snapshots only and show **as of <date>**; a school with no snapshot is
  labelled and excluded from the total.
- `/group/school/<id>/` shows the snapshot and links
  `?live=1`, which recomputes that one school with the same function for
  reconciliation.
- Invariant test: group total equals the sum of the schools, and a later
  enrolment does not alter a stored snapshot.
- Query budget test: the group overview stays within a constant number of
  queries regardless of school count (no per-school query loop).
- Pagination: 20 school rows per page on the HR and finance overviews.

Verified on the live database: `18 written, 0 failed` for 2026-12-04.

---

## 2. Role presets (§8.1)

`results/tenant.py`: eleven capabilities, seven presets
(`director`, `finance`, `hr`, `registrar`, `school_admin`, `custom`, `member`).
`docs/group-capability-matrix.md` holds the implemented matrix.

Enforced rules (all tested):

1. Group Director is assignable **only** by the CEO.
2. A role can only be granted when its bundle is a subset of the granter's.
3. No self-escalation: nobody edits their own membership.
4. A Director cannot edit another Director.
5. Custom bundles are validated against `ALL_CAPABILITIES` on write and read.
6. Finance/HR manage only members whose capabilities they already hold.
7. A group member can never create a CEO/superuser account — group screens never
   set `User.role` or `is_superuser`, and only link existing accounts.

Module writes are gated centrally by `OrganisationContextMiddleware` from the
URL family, so a Finance member cannot POST to `/hr/` and an HR member cannot
POST to `/accountant/`, even if a legacy view forgot a decorator.

---

## 3. Members and access (§8.2)

- `/control-tower/organisations/<id>/members/` — list, add/invite by username
  **or email**, change preset and scope, suspend, revoke, reactivate, and open
  a per-member activity trail.
- Revoking changes **only** the group membership: the `User`, their
  `SchoolAdmin` link, school records and other memberships are untouched
  (asserted by test).
- Duplicate identities are prevented by the existing unique
  `(organisation, user)` constraint; `get_or_create` updates instead of
  duplicating.
- Passwords are never displayed, generated or set by these screens.
- **Not present in this repository:** an invitation/activation model. The
  screens therefore link **existing accounts**; emailing invitations would
  require new infrastructure and is not claimed here.

---

## 4. HR and finance (§8.3, §8.4)

- `/group/hr/` — one row per school: staff records, active contracts,
  payroll net for the latest month, paid payslips, pending advances; paginated.
- `/group/finance/` — billed, collected, outstanding per school from snapshots,
  with a collection rate and totals; paginated.
- The switched school is now visible to every legacy `get_school(user)` helper
  through a request binding in `results.tenant`; `require_perm` accepts the
  group module capability. So an HR member who switches into a school reaches
  the **existing** HR/Payroll Centre screens for that school, not a rebuilt
  copy, and Finance reaches the existing accountant/fee screens.
- Seeing consolidated finance grants no payment authority: payment release
  still runs through each school's existing permissions and approvals.
- Known limit: the legacy screens' own sidebar and dashboard links are built
  for school staff; a group member reaching them directly gets the school's
  real data but not a group-specific shell.

---

## 5. Two-person rule (§8.5)

`results/approvals.py` + `ApprovalRequest` + `OrganisationPolicy`.

- Default protected actions: payroll close, payroll mark-paid, staff bank
  change, financial deletion, role grant/removal, fee waiver above threshold.
- Per-organisation policy is editable in Control Tower
  (`/control-tower/organisations/<id>/policy/`, form on the detail page).
- The approver must differ from the requester (`_require_approver`), must be in
  the organisation, and must hold `approve`; both identities, the decision
  note, the time and the execution are audited.
- Wiring: `mark_payroll_paid` and `payroll_run_close` call the gate. The first
  attempt records a pending request and changes nothing; after a second person
  approves, the requester's retry consumes the approval and performs the
  action. Rejection leaves the record untouched.
- **Standalone schools are never gated** (no organisation → gate returns
  `None`), preserving existing behaviour exactly.
- Inbox: `/group/approvals/`.

---

## 6. Transparency (§8.6)

- `/school/group-access/` — a school administrator (or Control Tower) sees every
  group member who entered their school: when, organisation, role, action,
  outcome, IP. Read-only.
- `/group/access-review/` — quarterly review auto-created for the current
  quarter, listing every non-revoked member with role, scope and last login.
  Keep/revoke decisions are recorded with the decision maker and time; revoking
  removes group access only. The review completes when every member is decided.

---

## 7. CEO audit visibility (§8.7)

- `AuditLog.outcome` (success/denied/failed) added.
- Control Tower `/audit/` filters now include organisation, school, user,
  module, action, role, outcome and date range.
- `/group/audit/` gives a Director their **own organisation only**, with action,
  module, role, outcome and free-text filters.
- Records are append-only: `AuditLog.delete()` raises, and no view or template
  exposes editing or deletion.
- No support/impersonation tool was added; the group screens never switch the
  authenticated user.

---

## 8. Files changed

New: `results/snapshots.py`, `results/approvals.py`,
`results/management/commands/snapshot_school_kpis.py`,
`results/tests_group_r2.py`, `results/templates/results/organisation/`
(`group_members`, `group_member_activity`, `group_hr`, `group_finance`,
`group_approvals`, `group_access_review`, `group_audit`,
`school_group_access`, `_banner`), `results/migrations/0109_*.py`,
this document.

Modified: `results/models.py`, `results/tenant.py`, `results/middleware.py`,
`results/organisation_views.py`, `results/urls.py`, `results/views.py`
(payroll gates + group `require_perm`), `results/audit_views.py`,
`results/tests_tenant.py`, `results/templates/results/organisation/base.html`,
`ct_detail.html`, `group_overview.html`, `group_school.html`,
`results/templates/results/audit/overview.html`, `docs/group-metrics.md`,
`docs/group-capability-matrix.md`.

---

## 9. Tests actually run

```bash
DJANGO_TEST_DB=/tmp/test-edu.sqlite3 python manage.py test \
  results.tests_group_r2 results.tests_tenant --keepdb
# Ran 58 tests — OK (7.8 s)

DJANGO_TEST_DB=/tmp/test-edu.sqlite3 python manage.py test \
  results.tests_tuition_routing --keepdb
# Ran 15 tests — OK (7.0 s)

python manage.py check          # no issues
python manage.py migrate        # 0109 applied
python manage.py snapshot_school_kpis   # 18 written, 0 failed
```

Covered by the 58: snapshot sum invariant, stored-vs-live separation, query
budget, pagination, every preset rule, custom-bundle validation, middleware
write gate per module, member add/revoke/activity, approval request → second
approver → execute, rejection, self-approval refusal, standalone bypass, kill
switch, school transparency and its access check, quarterly review completion,
revoke-only-group-access, audit isolation and outcome filter, append-only audit.

---

## 10. Not verified / known limits

- **UNVERIFIED in a browser:** the new templates render under the test client
  (200 + expected content), but I did not click through them in a browser.
- The 32 modules on the Gate 2 resolver baseline still resolve schools
  themselves; the ratchet prevents new offenders.
- Finance/HR legacy screens are reached in the switched school, but their
  navigation is school-staff oriented (no group shell).
- Fee-waiver and staff-bank-change actions have no existing write endpoint in
  this repository to gate; the policy and service support them, but there is
  nothing to wire them to yet.
- SQLite `select_for_update()` semantics are not a real row lock under
  concurrency; PostgreSQL remains the prerequisite for production approvals.
- Single-currency assumption (see metrics doc).
- One snapshot per school per day; no retention pruning yet.

---

## 11. Rollback

1. `python manage.py migrate results 0108_organisation_auditlog_organisation_and_more`
   — drops `ApprovalRequest`, `OrganisationPolicy`, `AccessReview`,
   `AccessReviewItem`, the `outcome` and `custom_capabilities` columns.
2. `git revert` / discard the Release 2 changes (nothing committed yet).
3. Restore `db-backup-gate2-*.sqlite3` if data changes must be undone.
4. Standalone schools never depended on any of it.
