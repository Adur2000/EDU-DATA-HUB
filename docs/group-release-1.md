# Release 1 — implemented (Gate 2)

Status: **implemented and tested in the worktree; not merged, not deployed.**
Follows the approved Gate 1 design and the refined §5.1–5.5 specification.
Naming follows §5.1: the management layer is **Organisation**.

---

## 1. Data model (additive only)

| Object | Where | Notes |
|---|---|---|
| `Organisation` | `results/models.py` | name, `reference` (unique), `org_type`, `status` (active/suspended/expired/closed), contacts, `registration_number`, `plan_name`, `plan_expires_on`, `group_features_enabled` (per-organisation kill switch), `settings_json`, `created_by`, timestamps |
| `OrganisationMembership` | same | user, organisation, `role` (director/finance/hr/member), `status` (invited/active/suspended/revoked), `school_scope` (all/selected), `invited_by`, dates; **unique (organisation, user)**; index (user, status) |
| `OrganisationMembershipSchool` | same | explicit school scope for `selected`; **unique (membership, school)** |
| `SchoolKpiSnapshot` | same | school, date, `metrics` JSON, `computed_at`, `source_version`; **unique (school, date)** — populated from Release 3 |
| `School.organisation` | same | **nullable** FK, `SET_NULL`; standalone schools keep it empty |
| `AuditLog.organisation` | same | nullable FK; one trail, now group-aware |
| `ApprovalRequest` | **not created** | no R1 approval workflow exists to extend; deferred until R2 when payroll/bank/role approvals are built (recorded here per §5.1's "only if needed") |

Migrations: `results/migrations/0108_organisation_auditlog_organisation_and_more.py`
— creates four tables, adds two nullable columns, three indexes/constraints.
No existing row is rewritten; no column is narrowed or dropped.

**Constraint behaviour**

- A school has one FK, so it can belong to one organisation at a time.
- Attaching is refused unless the organisation is **active**, and refused when
  the school already belongs to a *different active* organisation.
- Attach/detach run in `transaction.atomic()` with `select_for_update()` on the
  school row.
- Member creation/update is atomic, including scope rows.

---

## 2. The single resolver

`results/tenant.py` is the only place that decides a tenant.

- `resolve_user_school(user, …)` — canonical home-school resolution.
- `active_school(request)` — validated session context, else home school.
- `acting_context(request)` — immutable `ActingContext` with `mode`,
  `school`, `organisation`, `membership`, `role`, `capabilities`.
- `switch_school()` / `clear_school_context()` — POST-only actions; set
  `session["school_context_id"]`, `cycle_key()`, write one `AuditLog` row with
  actor, organisation, school, role, before/after and IP.
- `require_school()` / `require_writable_school()` / `resolve_request_school()`
  — deny-by-default guards. Only Control Tower may name a school explicitly.

`results/middleware.py::OrganisationContextMiddleware` (registered in
`srms/settings.py` immediately after authentication) sets
`request.active_school` and `request.acting_context` on every request and
re-validates the session selection: membership active, organisation active and
enabled, school attached to that organisation, school inside the member's
scope. An invalid selection is cleared with a message, never trusted.

### Helpers that now delegate (behaviour preserved)

`results/views.py` (`get_school` ×2), `results/utils.py`,
`results/utils/utils.py`, `results/utils/school.py`, `results/tuition_views.py`,
`results/tuition_portals.py`, `results/tuition_phase1_views.py`,
`results/tuition_auth.py`, `modules/health/views.py`, `modules/erp/views.py`,
`modules/communication/views.py`, `modules/discipline/views.py`.

Each passes explicit flags so its historical semantics are unchanged
(superuser fallback in `utils/school.py`, no student resolution in the legacy
views helper, `user.school`-only in health/ERP/messaging/tuition).

---

## 3. Browser-supplied school ids closed

Replaced with `tenant.resolve_request_school()`:

- `modules/health/views.py` — `consent_add`, `wellness_add`, `appointment_add`
- `modules/erp/views.py` — `supplier_add`, `po_add`
- `modules/library/views.py` — `school_or_404` now accepts an explicit id only
  for Control Tower, validated, and never for a school-linked user

Behaviour: a school-linked user is always pinned to their own school (the POST
id is ignored); a school-less non-Control-Tower account gets **403**; Control
Tower must supply a valid id or gets 403/404.

Curriculum, communication and boardroom already gate their explicit ids behind
their own Control Tower/control permission; they remain on the baseline list
until they are migrated to `results/tenant` (Release 2).

---

## 4. Screens

Control Tower (CEO/super_admin/superuser only):

| URL | Purpose |
|---|---|
| `/control-tower/organisations/` | list, school and member counts |
| `/control-tower/organisations/new/` | create organisation |
| `/control-tower/organisations/<id>/` | schools, members, attach form, kill switch |
| `…/<id>/attach/` (POST) | attach a school atomically |
| `…/<id>/detach/<school_id>/` (POST) | return a school to standalone |
| `…/<id>/features/` (POST) | toggle the per-organisation kill switch |
| `…/<id>/members/add/` (POST) | add/update a member, role and scope |

Group members (read-only in R1):

| URL | Purpose |
|---|---|
| `/group/` | group overview, live counts, per-school rows |
| `/group/school/<id>/` | read-only switched school (validated on every request) |
| `/group/switch/<id>/` (POST) | set the session context, rotate session key, audit |
| `/group/exit/` (POST) | back to the group overview |

Every group screen shows the persistent banner
“Managing **School** as **Role** · read-only” with “Back to group overview”.

Figures are live counts with an explicit `as of` time; no percentages or
composite scores are shown (Release 3 adds snapshots and benchmarks).

---

## 5. Enforcement and kill switch

- Group contexts are read-only: `require_writable_school()` raises for any
  group context; group routes expose no write endpoints.
- School entitlements still apply: the resolver never lifts
  `SchoolFeatureAccess`, `SchoolSubscription` or `SchoolControl`.
- Kill switch: `Organisation.group_features_enabled=False` (immediately, per
  organisation) makes the resolver ignore its memberships — `/group/` returns
  403, stored selections are cleared, and **standalone schools are untouched**.
- Audit: every switch writes `AuditLog` with `action_type="context_switch"`,
  `organisation`, `school`, `actor_role`, `before`, `after`, `ip_address`.
- Standalone navigation is unchanged: no group links are added to existing
  templates; group screens use their own base template.

---

## 6. Tests actually run

Command (reusable file database so the suite is deterministic):

```bash
DJANGO_TEST_DB=/tmp/test-edu.sqlite3 python manage.py test \
  results.tests_tenant --keepdb
```

Result: **27 tests, OK** — 4.68 s.

Covered: resolver semantics and legacy delegation; acting-context modes;
POST-only switch + audit row; foreign-school refusal; selected scope;
revocation clearing a stored selection; kill switch; read-only group writes;
standalone 403s; POST `school_id` bypasses; Control Tower create/attach/
detach/member-add/toggle; the URL-walking resolver ratchet.

Regression: `results.tests_tuition_routing` — **15 tests, OK** (6.9 s).

Live smoke test: `/` 200, `/login/` 200, `/group/` 302 (login), 
`/control-tower/organisations/` 302 (login), **0** tracebacks in `server.log`.

---

## 7. Not verified / known limits

- **UNVERIFIED:** the 32 modules on the resolver baseline still read school
  data without delegating. The ratchet prevents *new* offenders; migrating
  those 32 is Release 2 work.
- Exports, media downloads, notifications and jobs are unchanged in R1 and
  deny group members by default (no group route reaches them). Integrating a
  read-only group view into `results/media_access.py` and job contexts is R2.
- SQLite cannot guarantee `select_for_update()` semantics under concurrency;
  the atomic attach/detach logic is correct but its locking guarantee is
  **UNVERIFIED** on SQLite (PostgreSQL migration remains a prerequisite for
  two-person approvals).
- I did not click through the new screens in a browser. Rendering is covered
  by the test client (200 responses) only.
- `SchoolKpiSnapshot` exists but nothing writes to it yet (Release 3).

---

## 8. Rollback

1. `python manage.py migrate results 0107_alter_staffrecord_role` — drops the
   four new tables and two nullable columns only.
2. `git revert` the Gate 2 commit (or `git checkout -- <files>` while
   uncommitted).
3. Restore `db-backup-gate2-*.sqlite3` if any data change must be undone.
4. Restart the app; standalone behaviour does not depend on any of the new
   objects.
