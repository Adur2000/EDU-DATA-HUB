# 02 — Portal and Route Inventory

**Method:** the URL resolver of this checkout was walked recursively (`get_resolver()`), then a scripted sweep requested every zero-argument named route as an anonymous client, recording status codes and uncaught exceptions. Full generated list: [`appendix_route_inventory.md`](appendix_route_inventory.md).

## 1. Totals (measured after this audit's route fix)

| Metric | Value |
|---|---:|
| Route patterns | **1 582** |
| Named routes | **1 478** |
| Apps | 29 |
| Duplicate path strings | 10 (see §4) |
| Routes by module | django 625, `modules/*` 476, `results` 437, `website` 42, `srms` 2 |

## 2. Portal map

| Portal | Entry route(s) | Primary roles | Notes |
|---|---|---|---|
| Public website | `/`, `/tour/`, `/pricing/`, `/privacy/`, `/terms/`, `/book-demo/`, `/apply/…` | anonymous | marketing + admissions application form |
| Authentication | `/login/`, `/logout/`, `/portal-login/`, `/register/`, `/portal/forgot-password/…` | anonymous | password reset lives under `portal/` |
| School Admin | `/school-admin/dashboard/`, `/school-admin/students/`, `/teachers-and-staff/`, `/academic-hub/`, `/admissions/` | admin, staff | 437 routes in `results` |
| Teacher | `/teacher/dashboard/`, `/teacher/marks-entry/`, `/teacher/mark-attendance/`, `/teacher/materials/` | teacher | permission-gated by `require_perm` |
| Parent | `/parent/dashboard/`, `/parent/results/`, `/parent/fees/`, `/parent/feedback/` | parent | linked-child scoping |
| Student | `/student/dashboard/`, `/student/results/`, `/student/fees/`, `/student/library/` | student | own-record scoping |
| Accountant / Finance | `/accountant/`, `/accounting/`, `/fees/report/`, `/receipts/` | accountant, admin | invoices, cashbook, budgets, assets |
| HR & Payroll | `/hr/`, `/hr/workspace/`, `/hr/payroll-runs/`, `/hr/payslip/verify/<code>/` | admin, HR | payslip verification is intentionally public with an unguessable code |
| Control Tower | `/control-tower/…`, `/reports/`, `/examinations/`, `/ceo/…` | ceo, super_admin | cross-tenant executive analytics |
| EduSport | `/edusport/…` | sports roles | clubs, federations, leagues, teams |
| Admissions module | `/admissions/…`, `/apply/…` | admin, public form | lifecycle sync into `Student.enrolment_state` |
| Other modules | `/modules/<module>/…` for 19 modules | module-specific | each module has its own permission surface |

## 3. Exercised sample (authorised school-1 admin, course of audit)

| Portal / page | Route | Status | Queries | Median backend ms |
|---|---|---:|---:|---:|
| School Admin dashboard | `/school-admin/dashboard/` | 200 | 53 | 81 |
| Admissions register | `/school-admin/students/` | 200 | 56 | 40 |
| Teachers & Staff | `/teachers-and-staff/` | 200 | 42 | 44 |
| Academic Hub | `/academic-hub/` | 200 | 26 | 13 |
| Admissions overview | `/admissions/` | 200 | 32 | 27 |
| Analytics | `/analytics/` | 200 | 19 | 20 |
| Timetable | `/timetable/` | 200 | 76 | 44 |
| Accountant dashboard | `/accountant/` | 200 | 104 | 74 |

Tabs and filters were exercised for `/teachers-and-staff/`: `?tab=teachers`, `?tab=non_teaching`, `?login=no`, `?docs=no`, `?missing=payroll`, `?q=grace` — all returned 200.

## 4. Duplicate and shadowed routes

Detected duplicate path strings (same path registered more than once, mostly the same handler registered twice through repeated `include()` or repeated `path()`):

`control-tower/website/`, `login/`, `logout/`, `teacher/add-result/`, `attendance/`, `add-fee/`, `ceo/school/<int:school_id>/features/`, `reports/`, `generate-invoice/`, `income-analytics/`.

- **`attendance/` was harmful, not cosmetic:** it was registered first as `mark_attendance` and later as `views.attendance`. The first registration wins, so `/attendance/` served the teacher marking screen and `reverse("attendance")` produced a URL that did not reach the attendance register. Corrected by removing the duplicate (`results/urls.py`), leaving teacher marking at `/teacher/mark-attendance/`. Removing the shadow immediately exposed a second latent defect: the register itself referenced the non-existent `Student.full_name` and returned 500 — also fixed and tested.
- The remaining duplicates resolve to the same view or to equivalent handlers; they are dead weight, not security issues, and were left untouched to avoid changing URLs.

## 5. Anonymous access sweep

| Sweep | Routes tested | 200 | Redirect (302) | 400 | Uncaught exceptions |
|---|---:|---:|---:|---:|---:|
| Before corrections | 297 | **10** | 283 | 1 | **3** |
| After corrections | 297 | **2** | 294 | 1 | **0** |

Remaining 200s are `help-support` and `no-school` — static informational pages with no tenant data. The 400 is a route that requires request parameters.

Routes corrected: `teacher_detail` (cross-tenant 200 → 404), `reports`, `examinations` (anonymous 200 → 302 login), `attendance_list_excel`, `attendance_list_pdf` (anonymous 500 → 302 login), `fee_defaulters_pdf` (500 → 302 anonymous / 200 authenticated).

## 6. Limitations

- Parameterised routes (`<int:pk>` etc.) were deliberately excluded from the sweep; they were probed individually for tenant isolation (see `08_tenant_isolation_and_privacy_report.md`), not exhaustively.
- Route-level performance was measured only for the sample in §3.
- No route was tested on a deployed host; all results are from the Django test client in this workspace.
