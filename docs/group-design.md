# Multi-School Group Management — Gate 1 Design

Status: **design only, no code changed.** Depends on `docs/group-audit.md`.
This design adds a management layer above the existing school tenant; it does
not change how a standalone school works.

---

## 1. Principles applied to this codebase

1. **The school stays the tenant.** Every existing query keeps
   `school=…` as its filter. The group never replaces that; it only tells the
   server *which school ids a person may act on*.
2. **One resolver, not six.** The audit found five `get_school` variants and
   98 direct `user.school` reads. Gate 2 introduces **one** function that every
   path uses, and existing helpers delegate to it.
3. **Context switch, not impersonation.** The user’s identity, role and audit
   actor never change. Only an explicit `school_context_id` is added to the
   session, and it is validated against membership on every request.
4. **Reuse the EduSport organisation pattern.** `SportsOrganisation` +
   `SportsOrganisationSchoolLink` + `SportsOrganisationMembership` +
   `current_organisation()` already solve “one organisation, many schools,
   roles, session switch”. We copy that pattern and its names, but keep school
   governance in `results` — coupling a school group to a sports product tenant
   would make plan, branding and entitlement semantics collide.
5. **Deny by default.** No membership row → no group access. Unknown school id
   → 404, never “first school”.

---

## 2. Data model (additive only)

### 2.1 New models (Release 1)

```text
results.SchoolGroup
  id, name, code (unique), slug
  status        : active | suspended | expired     (default active)
  owner         : FK User (SET_NULL) — the Group Director account
  created_by    : FK User (SET_NULL)
  created_at, updated_at
  settings      : JSONField (branding refs, default currency, timezone)
  notes         : TextField

results.SchoolGroupMembership
  group         : FK SchoolGroup (CASCADE)
  user          : FK User (CASCADE)
  role          : group_director | group_finance | group_hr | group_member
  status        : invited | active | suspended     (default active)
  scope         : JSONField — per-school limits, e.g. {"school_ids": [3,7]}
  feature_overrides : JSONField (default {})       — denies only, never grants
  is_primary    : BooleanField
  invited_by, joined_at, created_at, updated_at
  UniqueConstraint (group, user)
  Index (user, status)
```

### 2.2 Extended existing models (Release 1)

| Model | Field | Rationale |
|---|---|---|
| `School` | `group = FK(SchoolGroup, SET_NULL, null=True, blank=True)` | A school is in at most one group. Nullable ⇒ every standalone school is unchanged. SET_NULL ⇒ deleting a group never deletes schools. |
| `AuditLog` | `group = FK(SchoolGroup, SET_NULL, null=True, blank=True, db_index=True)` | One audit trail, now group-aware. No second logging system. |
| `User` | *no change* | `role` stays as-is; group authority comes from membership, not from a new global role. |

Justification for **not** touching `SchoolSubscription`, `SchoolFeatureAccess`,
`SchoolAdmin`, `Teacher`, `Student`, `StaffRecord`: each is OneToOne-per-school
and is read directly in hundreds of places; changing them is the single
largest regression risk in the system.

### 2.3 Release 2 additions (only if approved later)

```text
results.GroupApprovalRequest
  group, school (nullable), action, target_model, target_id
  payload : JSONField, reason : TextField
  requested_by, requested_at
  first_approver / first_approved_at
  second_approver / second_approved_at
  status : pending | approved | rejected | expired
  UniqueConstraint (action, target_model, target_id, status="pending")

results.GroupSubscription
  group (OneToOne), plan_name, modules JSONField, max_schools, starts_on, ends_on
  status : trialing | active | past_due | suspended | cancelled
```

`GroupApprovalRequest` is a new model rather than a reuse of
`ResultApproval` because `ResultApproval` is result-specific (student, subject,
exam, marks) and adding generic fields to it would pollute a live,
high-traffic table. Justification recorded here as required.

### 2.4 Release 3 additions

`GroupTemplate`, `GroupTemplateApplication`, `GroupMetricSnapshot`,
`GroupBoardPack`, `GroupBenchmark` — see `docs/group-metrics.md` for the
snapshot shape. Nothing in R3 is modelled in detail until R1/R2 are approved.

---

## 3. One resolver and the switch

### 3.1 New module `results/group_context.py`

```python
def memberships_for(user)            -> QuerySet[SchoolGroupMembership]
def groups_for(user)                 -> list[SchoolGroup]
def active_group(request)            -> SchoolGroup | None
def member_school_ids(user, group)   -> set[int]   # membership.scope applied
def can_act_in_school(user, school)  -> bool
def active_school(request)           -> School | None   # the single resolver
def switch_school(request, school)   -> None            # validates + audits
def clear_school_context(request)    -> None
```

`active_school(request)` resolution order (deny by default):

1. `request.session["school_context_id"]` — **only** if
   `can_act_in_school(user, school)`; otherwise clear it and fall through.
2. `user.school` (today’s behaviour, so standalone schools are untouched).
3. For a group member with no home school: `None` — and every view that needs a
   school must then show the group overview or a school chooser, never data.

### 3.2 Backwards compatibility

- `results/utils/school.py:get_school(user)`, `results/views.py`’s two
  duplicates, `results/utils.py`, `results/utils/utils.py` become thin
  wrappers: `return active_school(request) if request else resolve_user_school(user)`.
  They keep their signatures so the 234 call sites compile unchanged.
- Views that read `request.user.school` directly (`school_admin_dashboard:5481`,
  `teacher_list:2374`, module `access.py` files) are migrated to
  `active_school(request)` in Release 1. **This is mandatory**, otherwise the
  switch silently does nothing on the pages users care about.
- A guard test asserts no new `user.school` read appears in a view module
  outside the allow-list.

### 3.3 Middleware

`GroupContextMiddleware`, placed **after** `AuthenticationMiddleware` and before
the audit middleware:

- resolves `request.group` and `request.school` once per request;
- rejects a stale `school_context_id` (membership revoked, school removed from
  group, group suspended) by clearing the key and flagging a message;
- writes **one** `AuditLog` row on a switch: `action="Switched school
  context"`, `action_type="context_switch"`, `module="group"`,
  `school=<target>`, `group=<group>`, `actor_role=<unchanged>`.

Session key: `school_context_id` (int). The session is rotated on switch
(`request.session.cycle_key()`) to prevent fixation. The switch endpoint is
`POST` only, CSRF-protected, and never accepts a school id from a GET link.

### 3.4 What a switch must never do

- Never change `user.school`, `user.role`, `SchoolAdmin`, `Teacher`,
  `Student`, `StaffRecord`, `PayrollRecord.user` or any record ownership.
- Never write data on behalf of another user or change the audit actor.
- Never expose a school outside `member_school_ids(user, group)`.

---

## 4. Roles and capabilities (Release 1–2)

| Capability | Group Director | Group Finance | Group HR | Group Member | CEO / CT |
|---|---|---|---|---|---|
| Create / attach / detach / transfer schools | **No** | No | No | No | **Yes** |
| Create groups, change group ownership | **No** | No | No | No | **Yes** |
| View group dashboard (read-only) | Yes | Yes | Yes | Yes | Yes |
| Switch into a school (read-only) | Yes | Yes (finance modules) | Yes (HR modules) | Per `scope` | Yes (support) |
| Edit school data | **No** (R1) | No (R1) | No (R1) | No | Via school admin |
| Approve payroll (two-person) | No | Yes (R2) | Yes (R2) | No | No |
| Approve spend / fee waiver | No | Yes (R2) | No | No | No |
| Manage group members | Yes | No | No | No | Yes |
| Manage group plan | No | No | No | No | Yes |

Group roles are **read-only in Release 1** by design: that satisfies “Group
Director switching into a school” without opening 271 school views to a new
class of editor. Write access is Release 2 and arrives module-by-module with
its own permission checks.

Server enforcement: a `@group_role_required(...)` decorator plus
`can_act_in_school()` on every view. Sidebar visibility is cosmetic.

---

## 5. Release scope

### Release 1 (Gate 2)
1. `SchoolGroup`, `SchoolGroupMembership`, `School.group`, `AuditLog.group`
   (four additive migrations).
2. `results/group_context.py` + `GroupContextMiddleware` + switch endpoint.
3. Control Tower group management: create group, attach/detach/transfer school,
   assign owner. CEO-only.
4. Group Director dashboard: schools in the group, headline facts, last
   activity, and a school switcher. Read-only.
5. Switch into a school: the existing school pages open in a **read-only
   banner** context; every write button hidden *and* every write endpoint
   refuses a group context (server-side) in R1.
6. Close the browser-supplied `school_id` writes found in the audit
   (`health`, `erp`, `library`, `curriculum`, `communication`, `boardroom`) —
   this is a prerequisite, not an extra.

### Release 2 (Gate 3)
- Group members and roles; invitations using the existing invitation and
  notification stack; provisioning.
- HR and Finance multi-school access, module by module, reusing
  `TeacherPermission`/`StaffPermission` checks so a group role can never
  exceed the school’s own flags.
- Two-person approvals for the default list (below).
- School transparency: a school admin sees which group executives viewed or
  acted in their school (from `AuditLog`).

### Release 3 (Gate 4)
- Group templates, board packs, benchmarks, group health — snapshot-backed,
  every figure carrying a definition, source and `as_of`.

---

## 6. Two-person approvals — proposed defaults

Default “two-person” in R2 (all recorded in `GroupApprovalRequest`):

1. Payroll run **close/finalise** and **mark paid** above a configurable
   amount.
2. Fee waiver / write-off above a configurable threshold.
3. Change of **bank details** (`BankAccount.account_number`, `balance`
   adjustments).
4. Granting or changing **group roles** (`SchoolGroupMembership.role`) — the
   second approver must be the Group Director or CEO.
5. **Transferring a school** between groups (CEO initiates, second CEO
   approves) — because §3.6 makes this CEO-only, the second person is another
   Control Tower user.

Requester ≠ approver is enforced in the model’s `clean()` and again in the
service function. **SQLite cannot guarantee this under concurrency**
(UNVERIFIED); PostgreSQL migration is a prerequisite for relying on it.

---

## 7. Conflict with existing behaviour (explicit)

**§3.8 vs §K (group plan).** §3.8 says a group role never grants more than the
school itself is entitled to. §K’s default says the group plan may explicitly
grant a module. These conflict.

**Resolution proposed (keeps existing behaviour):** effective entitlement per
school = `school entitlement` **AND** (`school plan OR group plan`). The group
plan can only *add* a module when the CEO marks that group
`allow_plan_grant = true`; otherwise the intersection applies. `SchoolControl`
suspension, `SchoolFeatureAccess` denials and plan capacity limits always win.
This is written as the default in `docs/group-metrics.md` and the capability
matrix so every figure is computed on the same rule.

**§K (one user, two organisations).** Default: **No** — a user may hold
memberships in only one group. Enforced in `SchoolGroupMembership.clean()`
(and by a partial unique constraint where the database supports it). Reversible
later without a data rewrite.

**CEO group permission.** Recommend a real Django permission
`results.can_manage_school_groups`, granted to a “Group Governance” group, in
addition to `is_control_tower`. This lets the owner delegate group creation to
one Control Tower operator without making them a superuser (which, per the
audit, would hand them `School.objects.first()` and full school access).

---

## 8. Migration, backup and rollback

Gate 2 migrations (all additive):

```text
results/0NNN_schoolgroup.py                 # new tables
results/0NNN_school_group_fk.py             # School.group nullable
results/0NNN_auditlog_group.py              # AuditLog.group nullable
```

- No existing row is rewritten; no field is dropped or narrowed; no unique
  constraint on existing data is added.
- Standalone schools: `School.group IS NULL` ⇒ every existing code path
  behaves exactly as today.
- Feature flag: `GROUP_MANAGEMENT_ENABLED` (settings/env, default off in
  production until approved) gates the middleware’s group branch and the new
  routes.

**Before migrating**

```bash
python manage.py backup_database --keep 45
# or: cp -a db.sqlite3 db-backup-group-$(date +%Y%m%d-%H%M).sqlite3
```

**Rollback**

1. `python manage.py migrate results <previous_migration>` — drops the new
   tables/columns only (verify with `sqlmigrate` before running).
2. `git revert` the Gate 2 merge.
3. If anything looks wrong, restore `db-backup-group-*.sqlite3` and restart.

Gate 2 will not be merged with any migration that rewrites existing rows.

---

## 9. Test plan for Gate 2 (to be run, not just written)

| Test | Asserts |
|---|---|
| `tests_group_context.py` | resolver order; stale/foreign `school_context_id` is rejected; no membership ⇒ no group |
| `tests_group_isolation.py` | Group A cannot read or post to Group B’s school by URL, POST id, AJAX or media path |
| `tests_group_readonly.py` | Every write endpoint refuses a group read-only context (enumerated from the URLconf, not hand-picked) |
| `tests_group_switch_audit.py` | One `AuditLog` row per switch, actor unchanged, `school`/`group` correct |
| `tests_standalone_unchanged.py` | A school with `group=NULL` renders the same sidebar and dashboard as `main` |
| `tests_write_school_id.py` | The health/ERP/library/curriculum/communication/boardroom POST paths ignore browser `school_id` |

Explicitly **not** in Gate 2: HR/Finance group editing, approvals, templates,
benchmarks (those are R2/R3).

---

## 10. Decisions requested (waiting for Gate 1 approval)

| # | Decision | Recommendation |
|---|---|---|
| K1 | Data model: new `SchoolGroup` in `results` vs generalising `SportsOrganisation` | **New `SchoolGroup`, reusing the EduSport pattern.** Sports orgs are a product tenant with sports plans/branding; school groups are governance. Coupling them would entangle two entitlement systems. |
| K2 | One user in two groups | **No** by default; one group per user, reversible. |
| K3 | Group plan vs school plan | **Intersection**, group plan may add only when CEO enables `allow_plan_grant`. |
| K4 | Two-person approval defaults | Payroll close/mark-paid, fee waivers above threshold, bank detail changes, group-role grants, school transfers. |
| K5 | Who may create/manage groups | `is_control_tower` **and** `results.can_manage_school_groups`; never a superuser only. |
| K6 | Group Director write access in R1 | **None.** Read-only switch; write arrives in R2 per module. |
| K7 | Where group management lives | Control Tower section (`/control-tower/groups/`), reusing `ceo_*` templates. |
| K8 | Session key and rotation | `school_context_id`, `cycle_key()` on every switch, POST-only endpoint. |

**STOP.** No code changes were made. Awaiting `APPROVED GATE 1`.
