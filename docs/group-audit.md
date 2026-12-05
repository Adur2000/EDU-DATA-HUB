# Multi-School Group Management — Gate 1 Audit

Status: **audit only, no code changed.** Every claim below is from reading the
code at `main` (`7464b49`) unless it is explicitly marked **UNVERIFIED**.

Scope of the repository inspected: 2,008 tracked files; `results` (core app),
`modules/*` (22 feature apps), `website` (public site + Control Tower content
tools), `srms` (project). Live database: SQLite, 107 users, 18 schools.

---

## A. How the active school is found today

### A.1 The resolver is duplicated five times

There is no single tenant resolver. The same concept is re-implemented:

| File | Definition | Behaviour |
|---|---|---|
| `results/views.py:1142` | `get_school(user)` | SchoolAdmin → Teacher → Student → `user.school` → `None`; superuser → `None` |
| `results/views.py:2313` | `get_school(user)` | **Byte-identical duplicate** of the above |
| `results/utils.py:43` | `get_school(user)` | SchoolAdmin → Teacher only (no student, no `user.school`) |
| `results/utils/utils.py:43` | `get_school(user)` | SchoolAdmin → Teacher → Student → `user.school` |
| `results/utils/school.py:4` | `get_school(user)` | `user.school`, and for a **superuser returns `School.objects.first()`** |
| `results/tuition_auth.py:68` | `resolve_school(user)` | `user.school` only |
| `results/tuition_views.py:40`, `results/tuition_portals.py:56`, `results/tuition_phase1_views.py:51` | `_school(user)` | `user.school` only |
| `modules/discipline/views.py:50` | `_user_school(user)` | Local variant (43 references in that module) |

Call volume: **234 `get_school(` call sites in 23 files** — `results/views.py`
124, `modules/transport/views.py` 27, `modules/erp/views.py` 25,
`modules/health/views.py` 18, `modules/communication/views.py` 11, then
`results/hr_feedback_views.py` (5), `modules/sports/access.py` (4),
`results/utils/utils.py` (3), `results/utils/school.py` (1).

**Inconsistency that matters for groups:** two of these return `None` for a
superuser while `results/utils/school.py` returns the *first school in the
database*. Any group role must therefore **never** be implemented as a
superuser, or it will silently land on an arbitrary school.

### A.2 Direct `user.school` access bypasses the resolver

`results/views.py` contains **98 references** to `user.school`,
`user.schooladmin` or `.schooladmin.school`. Examples that do not call the
resolver at all:

- `results/views.py:5481` — `school_admin_dashboard`: `school = request.user.school`
- `results/views.py:2374` — `teacher_list`: `school = request.user.school`
- `modules/sports/access.py`, `modules/edusport/access.py` — `user.school_id`
- `results/tuition_auth.resolve_school` — `getattr(user, "school", None)`

Consequence: a session-based school switch added only to `get_school()` would
**not** affect the School Admin dashboard, teacher pages or the tuition room.

### A.3 Session, URL and POST parameters

- **Session school context does not exist today.** `rg "session[…]school"`
  returns nothing. There is no “switch school” concept anywhere in `results/`.
- The only session-scoped tenant switch in the codebase is EduSport’s:
  `modules/edusport/access.py:102 current_organisation(request)` using
  `SESSION_KEY` from `modules/edusport/services.py`, with a validate-then-use
  pattern. This is the correct precedent to copy.
- URL parameters carrying a school: `ceo_school_control(request, school_id)`
  (`results/views.py:990`), `school_dashboard(request, school_id)` (`:7723`),
  `download_school_report(request, school_id)` (`:7949`),
  `school_feature_access(request, school_id)` (`:9245`).
- Browser-supplied school on writes — **trust boundary defect**:
  - `modules/health/views.py:532,563,606` — `school or School.objects.get(pk=request.POST.get("school_id"))`
  - `modules/erp/views.py:677,727` — same pattern
  - `modules/library/views.py:81` — `get_object_or_404(School, pk=request.POST.get("school_id"))`
  - `modules/curriculum/views.py:370,1011,1413,1754` — school taken from POST/GET
  - `modules/communication/views.py:254,1039`, `modules/boardroom/views.py:95,188`
  - In health/ERP the fallback is only reached when `get_school(request)`
    returns `None` — i.e. today only for Control Tower users. **Once group
    users exist (who have no `user.school`), this becomes a live cross-tenant
    write path.** This must be closed in Release 1, before any group user is
    created.
- `modules/erp/views.py:663 maintenance_qs(school)` returns
  `MaintenanceSchedule.objects.all()` when `school` is `None` — same hazard.

### A.4 Middleware

`srms/settings.py` installs `results.middleware` components:
`FeatureAccessCacheMiddleware` (per-request thread-local cache of a school’s
feature row), `NoStoreHTMLMiddleware`, `AuditMiddleware` (one `AuditLog` row
per authenticated request), `SystemEventMiddleware` (legacy), 
`ActiveUserMiddleware` (presence), `CsrfOriginToleranceMiddleware`,
`PreviewCookieMiddleware`.

None of them resolve or attach a tenant. `FeatureAccessCacheMiddleware` caches
**per request** only, so it is safe for switching, but any future cache keyed
by school must include the resolved school id.

### A.5 Views that read school data with no school filter

- **303 `.objects.all()` occurrences** across `results/`, `modules/`,
  `website/` (`results/views.py` 88, `modules/alumni/views.py` 45,
  `modules/library/views.py` 24, `modules/sports/views.py` 21,
  `modules/health/views.py` 11, `modules/curriculum/views.py` 11, …).
  Many are safe (admin-only choices, global reference data, CEO screens), but
  there is no automated proof for each one. **UNVERIFIED:** a per-line
  classification of all 303.
- Control Tower analytics intentionally enumerate all schools
  (`results/views.py:8373`: `School.objects.all()`, `Student.objects.all()`).
  Those must remain CEO-only, and must not become readable by a group role
  without a membership filter.

### A.6 Exports, downloads and media

- `srms/urls.py protected_media()` refuses anonymous access, and for private
  prefixes requires `results.media_access.user_may_read_media(user, path)`,
  which resolves the **owning school from the database row**
  (`OWNED_PREFIXES`: student photos, teacher photos, staff photos/documents,
  payslips). Deny-by-default for orphaned files. A group read-only role will
  need an explicit, audited extension here — not a blanket bypass.
- Exports: `results/report_exports.py`, `results/finance_exports.py`,
  `results/views.py download_school_report`, `students_pdf`.

### A.7 Background jobs

- `modules/admissions/sync.py` starts a **thread** (“Automatic admissions sheet
  pull started (every 180s)”, seen in `server.log`) and the module docstring
  states it pulls **all schools** and files each sheet row through normal
  ingestion. It has no request/session context: any group concept must not
  depend on `request.session`.
- `results/audit.py`, `results/active sessions` and presence updates also run
  outside a school switch.

---

## B. Users and schools

Relevant models (`results/models.py`):

| Model | Line | Binding to school |
|---|---|---|
| `User(AbstractUser)` | 766 | `school = FK(School, SET_NULL, null=True)`; `role` ∈ ceo, super_admin, admin, teacher, staff, student, parent |
| `SchoolAdmin` | 797 | `user = OneToOne(User)`, `school = FK(School)` |
| `Teacher` | 808 | `user = OneToOne(User, SET_NULL, null=True)`, `school = FK(School, null=True)` |
| `Student` | 159 | `user = OneToOne(User, SET_NULL, null=True, related_name="student_profile")`, `school = FK(School)` |
| `StaffRecord` | 4779 | `user = OneToOne(User, SET_NULL, null=True)`, `teacher = OneToOne(Teacher)`, `school = FK(School)` |
| `TeacherPermission` | 1297 | `teacher = OneToOne(Teacher)` |
| `StaffPermission` | 5070 | `staff = OneToOne(StaffRecord)` |
| `ModulePermission` | 1400 | `user = FK(User)`, `unique_together (user, module)` |
| `School.admin` | 27 | legacy `FK(User, SET_NULL, related_name="schools")` — a second, mostly unused owner link |
| `StudentParentLink` (`modules/payments/models.py:267`) | — | `student = OneToOne(Student)`, `parent = FK(User)` |

**What blocks one login from belonging to two schools**

1. `SchoolAdmin.user`, `Teacher.user`, `Student.user`, `StaffRecord.user` are
   all **OneToOne** — a second row for the same user raises `IntegrityError`.
2. `User.school` is a single FK; every direct `user.school` read (98 sites in
   `results/views.py` alone) assumes exactly one.
3. `User.username` is globally unique (inherited), and `Teacher.email` is
   globally `unique=True` — one email cannot exist in two schools.
4. Roles are global (`user.role`), not per school.

**Safest fix (recommended):** add a membership table
`SchoolGroupMembership` / `SchoolAccess` and keep the existing OneToOne rows as
the person’s **home school**. Never convert the OneToOne fields to FK — that
would require rewriting 98 direct reads and every uniqueness assumption. The
resolver gains a context layer instead (see design).

---

## C. Permissions

### C.1 Flags and checks that exist

| Mechanism | Location | Scope |
|---|---|---|
| `has_access(user, module, action)` | `results/utils/permissions.py:4` | `ceo`/`admin` always True; else `ModulePermission` row. 36 call sites (33 in `results/views.py`) |
| `_perm_value(user, field)` / `has_perm_flag` | `results/views.py:767,791` | superuser, ceo, super_admin, admin → True; Store Manager → True for ERP fields; else `TeacherPermission`/`StaffPermission` boolean |
| `require_perm(field)` decorator | `results/views.py:831` | Redirects teachers to `module_locked`; the main **per-endpoint** guard |
| `TeacherPermission` | `results/models.py:1297` | 49 booleans, OneToOne teacher |
| `StaffPermission` | `results/models.py:5070` | Same flag set, OneToOne staff record |
| `SchoolFeatureAccess` | `results/models.py:1898` | 32 module booleans per school (OneToOne) + analytics JSON |
| `SubscriptionPlan.modules` | `results/models.py:1720` | JSON list of module keys, plus `max_students`, `max_teachers`, `pdf_enabled`, `excel_enabled` |
| `SchoolSubscription` | `results/models.py:1795` | OneToOne school; `is_valid()`, `days_left()` |
| `SchoolControl.is_suspended` | `results/models.py:2362` | platform suspension |
| `SECTION_PERM` + `erp_gate` | `modules/erp/views.py:92,159` | ERP section-level gate |
| `sports_access` / `module_available` | `modules/sports/access.py` | subscription + feature flag + role, server-side |
| `org_access` | `modules/edusport/access.py` | tenant + membership + plan (`org_access`) |
| `subscription_required` | `results/utils.py`, `results/utils/utils.py`, `results/decorators.py` | subscription validity; superuser bypass |

Flag usage frequency (`can_*` occurrences): `can_manage_hr` 60, `can_manage` 50,
`can_write` 49, `can_access_sports` 44, `can_access_curriculum` 42,
`can_configure` 31, `can_access_erp` 30, `can_view_results` 28, `can_edit` 23,
`can_manage_tuition` 22, `can_manage_fees` 21, `can_upload_marks` 21.

### C.2 What a School Admin can do today

The sidebar has 26 modules (`results/audit.py MODULE_LABELS`): Starter,
Teachers & Staff, Admissions, Library, Timetable, Academic Hub, Curriculum &
Planning, Calendar, Alumni, Attendance, Account Management, Upload Documents,
Tuition, ERP & Operations (Assets), Help, Payroll & HR, Accountant Dashboard,
Transport & Fleet, Accommodation, Discipline & Behavior, Health & Medical,
Communication & Alerts, Boardroom & Meetings, ERP & Operations, Sports & Clubs,
Settings.

A School Admin (`role="admin"`) passes `_perm_value`/`has_access`
unconditionally, but is still bounded by `SchoolFeatureAccess` and
`SchoolSubscription` — both are enforced server-side in the decorators above.

### C.3 Checks that are presentation-only or not per-endpoint

- `modules/sports/access.py` explicitly documents that sidebar lock icons are
  presentation only, and routes are guarded by one decorator — good.
- `has_access()` has 36 call sites against 271 view functions in
  `results/views.py`; **most salary/fee/result endpoints rely on
  `require_perm` or `role` comparisons, not on `ModulePermission`.**
- Some templates branch on permission booleans (e.g.
  `results/templates/results/fee_structure.html` uses `user.school`,
  `user_list.html` uses role checks). Hiding a button is not enforcement.
- **UNVERIFIED:** a complete endpoint-by-endpoint audit of every write view to
  prove each one has a server-side guard. The count above shows the guard
  surface is thin relative to the number of views; this must be closed before
  R2 grants group roles access to HR/Finance.

---

## D. Uniqueness and identifiers

- `unique=True` appears **11 times** in `results/models.py`; examples:
  `School.code`, `School.import_secret`, `SubscriptionPlan.plan_type`,
  `Teacher.email`, `User.username` (inherited).
- `unique_together` / `UniqueConstraint` (20+), notably:
  `Result (student, subject, exam)`, `ModulePermission (user, module)`,
  `Timetable (school, day, start_time, end_time)`, `TimetableBreak (school, kind)`,
  `Asset (school, asset_id)`, `PayrollRecord (user, school, month, year)`,
  `PayrollRun (school, name)`, `SchoolClass (school, name)`,
  `AcademicYear (school, year)`.
- `Student.student_id` is **not unique at the database level**. It is generated
  by `StudentIdFormat` (`results/models.py:2020`, OneToOne per school) with a
  row-locked `next_number` counter and an optional manual override
  (`results/views.py:1801-1804`). Two schools can legitimately hold the same
  student id string; nothing enforces it. Concurrency safety depends on the
  row lock — **UNVERIFIED under SQLite** (row locks are weaker than PostgreSQL).
- `generate_invoice_number()` (`results/utils/utils.py`) is **global and
  count-based** (`INV-YYYY-#####` from a `count()`), so it is race-prone and
  not scoped to a school.
- Receipt numbers are similarly generated in `results/views.py` around payments
  (`:11821`, `:13002`) — **UNVERIFIED** whether that generator is atomic.

**If one person has records in two schools:** `Teacher.email` and
`User.username` collide globally; OneToOne rows collide; `PayrollRecord`
uniqueness `(user, school, month, year)` already supports two schools, which is
a useful hint that payroll was designed per school.

---

## E. Sensitive actions

| Action | Entry point | Audit today |
|---|---|---|
| Payroll generate | `results/views.py:17888 generate_payroll` | explicit `log_action` present in `results/views.py` (53 calls) — **UNVERIFIED per action** |
| Payroll mark paid | `results/views.py:18039 mark_payroll_paid` → `hr_payroll.mark_record_paid` | school-scoped via `get_object_or_404(PayrollRecord, pk=pk, school=school)`; **no explicit audit call in the view** (may log deeper — UNVERIFIED) |
| Payroll run close/finalise | `results/views.py:17657 payroll_run_close` (finalises, numbers and stores payslips) | UNVERIFIED |
| Fee waiver | `modules/library/views.py:757 waive_fine` | **no audit call visible** |
| Record deletes | `delete_student:2116`, `delete_teacher:2694`, `delete_exam:2853`, `delete_result:3360`, `delete_user:9520`, `delete_event:11730`, `delete_approval:13784`, `delete_subject:14197`, `delete_stream:14208`; module deletes in health (10), transport (5), library, curriculum | mixed |
| Bank details | `BankAccount` (`results/models.py:3961`) — account number, balance per school | UNVERIFIED |
| Role / permission changes | `update_teacher_permissions`, `bulk_update_teacher_permissions`, `bulk_update_staff_permissions`, staff permission pages | UNVERIFIED |
| Result approval | `approve_result:13690`, `approve_all_class:13721`, `ResultApproval` model | yes (approval rows) |
| Exports and downloads | `report_exports.py`, `finance_exports.py`, `protected_media` | `AuditMiddleware` logs the request |

The unified audit trail itself is solid: `results/audit.py` (322 lines),
`AuditMiddleware` writes one `AuditLog` per authenticated request with
`module`, `actor_role`, `url_name`, plus indexes `auditlog_school_ts_idx` and
`auditlog_user_ts_idx`. **Reuse this; do not add a second logger.** It has no
group dimension yet.

---

## F. Reporting and performance

- **School dashboards** are per-school filtered
  (`students = Student.objects.filter(school=school)` at
  `results/views.py:5495`), one query set per widget.
- **Control Tower analytics** (`results/views.py:8373+`) already avoid the
  N+1 pattern that was there before: a comment at `:4085` records that a
  per-school loop cost ~11 SQL round trips per school and was replaced with
  grouped queries (`_by_school`, `values("school_id").annotate(Count/Sum/Avg)`).
  That comment is the direct precedent for group rollups.
- Current cross-school queries that will not scale to 20 schools are the ones
  using `.objects.all()` on the biggest tables (`Student`, `Result`,
  `Attendance`, `Fee`, `Invoice`) on every dashboard load. At 18 schools this
  is fine; at 20+ schools with years of results it becomes a full-table scan per
  page load. There is **no snapshot or materialised table** and no cache layer
  beyond `feature_access`’s per-request cache and `help_reachout._MEMO`.
- Database is SQLite (17 MB, 300+ tables). Aggregating `Result`, `Attendance`
  and `Fee` across 20 schools on demand is the main performance risk.

Proposed snapshot strategy is in `docs/group-metrics.md` (daily
`GroupMetricSnapshot` rows written by a management command, every figure
carrying `as_of` and a completeness flag).

---

## G. Subscriptions

- `SchoolSubscription` is **OneToOne with one school** and is the source of
  truth; `School.subscription_plan` / `subscription_expiry` are denormalised
  mirrors (`results/models.py:27`).
- `SubscriptionPlan` is a CEO-owned catalog (`plan_type` unique) with
  `modules` JSON and capacity limits; `AUDIENCES` distinguishes school vs
  tuition plans.
- Per-school module matrix: `SchoolFeatureAccess` (32 booleans, OneToOne).
- Platform suspension: `SchoolControl.is_suspended`.
- Tuition has a separate entitlement layer (`TuitionEntitlement`,
  `results/tuition_auth.py entitlement_map`), already demonstrating
  “multiple entitlement sources resolved per school” — the pattern a group plan
  should follow.

**A group plan must not be added to `SchoolSubscription`** (OneToOne). It needs
its own row plus an explicit resolution order, exactly like `entitlement_map`
does for tuition.

---

## H. CEO Control Tower

Existing screens/functions to extend (all guarded by
`results/help_reachout.is_control_tower`: superuser or role `ceo`/`super_admin`):

- `results/views.py:9579 schools()` — school list
- `results/views.py:9167 add_school()` — registration
- `results/views.py:990 ceo_school_control()` — per-school control panel
- `results/views.py:9245 school_feature_access()` — module matrix
- `results/views.py:9094 suspend_school()`, `:9123 activate_school()`
- `results/views.py:9520 delete_user()`
- `modules/onboarding/*` — case approval, data protection, documents
  (`case_approve` at `modules/onboarding/views.py:431`)
- `modules/billing/*` — plan activation, invoices, pending activation
- `modules/documentation/*` — Control Tower content, branding, help

Templates: `results/templates/results/ceo_*.html`, `schools.html`,
`add_school.html`.

**Group management belongs here** — one new Control Tower section, not a new
portal.

---

## I. Database and migration risks

1. `Student.school`, `StaffRecord.school`, `PayrollRun.school` are non-null;
   `Teacher.school` and `User.school` are nullable. Adding a nullable
   `School.group` FK is safe and requires no backfill.
2. `SchoolAdmin`/`Teacher`/`Student`/`StaffRecord` OneToOne constraints cannot
   be relaxed without a data migration and code changes — do not touch them.
3. `User.school` is read directly in 98 places in `results/views.py`; any
   context-switch feature that ignores this will appear to work in the sidebar
   and fail on the dashboard.
4. `results/utils/school.py:get_school` returns `School.objects.first()` for
   superusers — a group role implemented as superuser would land on a random
   school.
5. Cached context: `results/feature_access.py` keeps a **thread-local,
   per-request** cache (`start_cache`/`reset_cache`) — safe. `results/help_reachout._MEMO`
   is process-local keyed by database name — global, not per tenant; do not
   store tenant state there.
6. The admissions sync thread iterates all schools with no request context.
7. SQLite: `SELECT … FOR UPDATE` row locking used by `StudentIdFormat` is a
   no-op on SQLite; the “no duplicate numbers” claim is **UNVERIFIED** under
   this database. Moving to PostgreSQL (already planned in
   `docs/DEPLOYMENT.md`) should precede heavy concurrent admissions.
8. Migration ordering: the repo applies migrations in `manage.py migrate`; two
   new migrations landed today (`website.0006`, `0007`). Gate 2 additions must
   be additive and must run after those.

**Backup / rollback for any Gate 2+ migration**

```bash
# before migrating
cp -a db.sqlite3 "db-backup-group-$(date +%Y%m%d-%H%M).sqlite3"
# or the built-in command
python manage.py backup_database --keep 45
```

Rollback: `git revert <merge-commit>` for code; for schema, the group
migrations are additive (nullable columns and new tables), so
`python manage.py migrate results <previous>` drops only the new objects, or
restore the pre-migration backup file. Existing school rows are never rewritten
by the Gate 2 migration.

---

## J. Risk register (15)

| # | Risk | Severity | Files |
|---|---|---|---|
| 1 | Cross-group data leak if a group queryset is not filtered by the group’s school ids | Critical | new group views; `results/views.py` list views |
| 2 | Browser-supplied `school_id` on writes (health, ERP, library, curriculum, communication, boardroom) becomes exploitable once group users have no `user.school` | Critical | `modules/health/views.py:532,563,606`; `modules/erp/views.py:677,727`; `modules/library/views.py:81`; `modules/curriculum/views.py:370,1011,1413,1754`; `modules/communication/views.py:254,1039`; `modules/boardroom/views.py:95,188` |
| 3 | Five divergent `get_school` implementations; a switch applied to one is ignored by the others | High | `results/views.py:1142,2313`; `results/utils.py:43`; `results/utils/utils.py:43`; `results/utils/school.py:4` |
| 4 | 98 direct `user.school` reads bypass any resolver | High | `results/views.py` (`:5481`, `:2374`), `modules/*/access.py`, `results/tuition_auth.py` |
| 5 | `get_school` returns `School.objects.first()` for superusers — arbitrary tenant | High | `results/utils/school.py:4` |
| 6 | `maintenance_qs(None)` and similar `if school else .objects.all()` fallbacks return all schools | High | `modules/erp/views.py:663`, and siblings flagged in A.5 |
| 7 | Media/download leak: group read-only access must go through `media_access`, not a bypass | High | `srms/urls.py protected_media`, `results/media_access.py` |
| 8 | Duplicate identifiers across schools (`student_id` not unique, global invoice counter) collide on rollup/reporting | Medium | `results/models.py:2020`, `results/utils/utils.py` |
| 9 | Permission bypass through AJAX/partial endpoints lacking `require_perm` | High | `results/views.py` (36 `has_access` sites vs 271 views) — UNVERIFIED inventory |
| 10 | Template-only checks mistaken for security (sidebar locks) | Medium | `modules/sports/access.py` docstring; module base templates |
| 11 | Stale session after membership revocation — user keeps a switched context | High | new context middleware; `ActiveSession`, `AuditMiddleware` |
| 12 | Support/CEO access conflated with group access | Medium | `results/help_reachout.is_control_tower` |
| 13 | Background admissions sync ignores tenant context | Medium | `modules/admissions/sync.py` |
| 14 | Performance: full-table aggregates across 20 schools on every dashboard load | Medium | `results/views.py:8373+`, `report_exports.py`, `finance_exports.py` |
| 15 | SQLite concurrency makes “row-locked” ID generation and two-person approvals unreliable | Medium | `results/models.py:2020`, `docs/DEPLOYMENT.md` (PostgreSQL planned) |

---

## Existing assets worth reusing (found during the audit)

| Asset | Where | Why it matters |
|---|---|---|
| Organisation tenancy pattern | `modules/edusport/models.py:38-245` — `SportsOrganisation`, `SportsOrganisationSchoolLink`, `SportsOrganisationMembership` (roles, `is_admin`, `feature_overrides`, unique `(organisation,user)`) | Closest existing implementation of “one organisation, many schools, members with roles”. **Reuse the pattern and helper names**, do not couple school governance to the EduSport product. |
| Session tenant switch | `modules/edusport/access.py:102 current_organisation` | Validated, memoised, session-based switch; the exact shape the school switcher needs. |
| Organisation ↔ school bridge | `modules/edusport/services.py:400 organisation_for_school`, `SportsOrganisationSchoolLink` OneToOne school | Precedent for a nullable link from `School` to a group. |
| Unified audit | `results/audit.py`, `AuditMiddleware` | Extend with a `group` column; do not build a second log. |
| Feature/entitlement resolution | `results/feature_access.py`, `results/tuition_auth.entitlement_map` | Multi-source entitlement resolution to copy for a group plan. |
| Approval records | `ResultApproval`, `modules/billing` activation log | Precedent for an approval object with requester/approver/timestamp. |

No existing `SchoolGroup`, `group_id`, or organisation-of-schools model exists
in `results` — the only organisation layer is EduSport’s, and it is a separate
product tenant. This is confirmed by `rg "school_group|organisation|organization"`
outside EduSport returning only marketing text and tests.
