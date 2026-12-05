# Group Capability Matrix

Status: **Gate 1 design (no code).** Two matrices:

1. **Target** — who may do what once the group feature ships.
2. **Current enforcement** — what the existing code actually enforces per
   module, so the gap is explicit before any group role is granted access.

Legend: **Y** allowed · **R** read-only · **A** allowed with two-person
approval · **–** denied · **S** only for schools in the member’s `scope`.

---

## 1. Target matrix

| Capability | Group Director | Group Finance | Group HR | Group Member | School Admin | CEO / Control Tower |
|---|---|---|---|---|---|---|
| Create a group | – | – | – | – | – | Y |
| Attach a school to a group | – | – | – | – | – | Y |
| Detach / transfer a school | – | – | – | – | – | Y (A for transfer) |
| Change group owner | – | – | – | – | – | Y |
| Manage group members | Y | – | – | – | – | Y |
| View group dashboard | Y | Y | Y | Y | – | Y |
| View list of schools in group | Y | Y | Y | Y | – | Y |
| Switch into a school | R | R | R | R (S) | own school | Y (support) |
| Edit school data | – (R1) / module-scoped (R2) | – (R1) / Finance (R2) | – (R1) / HR (R2) | – | own school | via school admin |
| View school payroll | R (R2) | R | Y (R2) | – | own school | Y |
| Run / close payroll | – | A | A | – | own school | – |
| Mark payroll paid | – | A | A | – | own school | – |
| Change bank details | – | A | – | – | own school | – |
| Fee waiver above threshold | – | A | – | – | own school | – |
| Group-level reports / benchmarks | Y (R3) | Y (R3) | Y (R3) | Y (R3, S) | – | Y |
| Group plan / billing | – | – | – | – | – | Y |
| See who viewed their school | – | – | – | – | Y (transparency, R2) | Y |

Notes:

- **R1 is deliberately read-only for every group role.** Write access is
  enabled per module in R2, and only where the module’s own server-side check
  can be reused.
- A group role is **additive to nothing**: it never grants a school module the
  school is not entitled to (`SchoolFeatureAccess`, `SchoolSubscription`,
  `SchoolControl` still apply).
- CEO support access is not a group role and is audited separately.

---

## 2. Current enforcement per school module (audit result)

“Guard” is the server-side mechanism found; “Gap” is what a group role would
expose if granted access before it is fixed.

| Sidebar module (`results/audit.py MODULE_LABELS`) | Guard today | Gap for group access |
|---|---|---|
| Starter (dashboards) | `login_required`, `request.user.school` | Direct `user.school` — ignores a switched context |
| Teachers & Staff | `require_perm("can_manage_teachers")`, role admin | Template checks on some actions |
| Admissions | `login_required`, school-filtered querysets | Some list views use `.objects.all()` (see audit A.5) |
| Library | module gate + `get_school` | `School.objects.get(pk=request.POST["school_id"])` at `modules/library/views.py:81` |
| Timetable | school-filtered | — |
| Academic Hub / exams | school-filtered, `require_perm` | Result deletes/approvals rely on role checks |
| Curriculum | `can_access_curriculum` / `can_manage_curriculum` | School from POST/GET at `modules/curriculum/views.py:370,1011,1413,1754` |
| Calendar | school-filtered | — |
| Alumni | school-filtered (`modules/alumni/views.py`) | 45 `.objects.all()` to classify |
| Attendance | school-filtered | — |
| Account Management | role admin | Role changes have no approval step |
| Upload Documents | school-filtered + media policy | `results/media_access.py` is school-scoped, not group-scoped |
| Tuition | `entitlement_for(school)` | Separate entitlement layer — must not be bypassed by a group plan |
| ERP & Operations | `erp_gate` + `SECTION_PERM` | `School.objects.get(pk=request.POST["school_id"])` at `modules/erp/views.py:677,727`; `maintenance_qs(None)` returns all schools |
| Payroll & HR | `require_perm("can_manage_hr")` | Single-person actions today; no approval object |
| Accountant Dashboard | `can_manage_accountant` | — |
| Transport | `can_access_transport`; 27 `get_school` sites | 9 `.objects.all()` to classify |
| Accommodation | module flag | — |
| Discipline | local `_user_school` (43 refs) | Divergent resolver |
| Health | `can_access_health` | `School.objects.get(pk=request.POST["school_id"])` at `modules/health/views.py:532,563,606` |
| Communication | `can_access_communication` | School from GET/POST at `modules/communication/views.py:254,1039` |
| Boardroom | module flag | School from GET/POST at `modules/boardroom/views.py:95,188` |
| Sports & Clubs | `sports_access` (subscription + flag + role) | Good: single decorator, documented as server-side |
| Settings | role admin | School settings are per school — a group view must be read-only |
| Help | `login_required` | — |

**Summary of the enforcement gap**

- 234 `get_school(` sites across 5 divergent implementations → a switch applied
  to one helper is ignored by the others.
- 98 direct `user.school` / `user.schooladmin` reads in `results/views.py`.
- 36 `has_access()` call sites for 271 view functions — `ModulePermission` is
  not the primary gate; `require_perm` and role checks are.
- 303 `.objects.all()` occurrences, unclassified.
- 8+ write endpoints accept a school id from the browser.

**Consequence for the plan:** Release 1 must (a) unify the resolver,
(b) close the browser-supplied `school_id` writes, and (c) make every write
endpoint refuse a group read-only context **before** a single group user
exists. Otherwise the feature ships a cross-tenant write path.

---

## 3. Permission sources a group role must respect

A group action is allowed only when **all four** pass:

1. `SchoolGroupMembership.status == "active"` and the school is in
   `member_school_ids(user, group)` (and inside `membership.scope` if set).
2. The school is in the group (`School.group_id == group.id`).
3. The school itself is entitled: `SchoolSubscription.is_valid()`,
   `SchoolFeatureAccess.<module>` is on, `SchoolControl.is_suspended` is false.
4. The member’s group role permits the capability in section 1.

Module-level `TeacherPermission` / `StaffPermission` flags continue to govern
what a *school* user sees; a group role never substitutes for them.

---

## 4. Verification obligations for Gate 2

- Enumerate the write endpoints from the URLconf and test that each returns
  403/404 in a group read-only context (not just hides the button).
- Test one foreign-school URL, one foreign-school POST id, one AJAX endpoint and
  one media path per module family (finance, HR, health, library).
- Confirm a standalone school (`group=NULL`) renders byte-comparable navigation
  to `main` (a template snapshot test).
