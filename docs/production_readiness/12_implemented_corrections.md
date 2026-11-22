# 12 — Implemented Corrections

Every change below is small, reviewable, and covered by a test that was actually run. No business logic, URL, model, permission name or displayed field was removed.

## C1 — Scope `teacher_detail` to the tenant (CRITICAL)

- **File:** `results/views.py`
- **Before:** `teacher = Teacher.objects.get(id=teacher_id)` with no decorator — any signed-in admin could render another school's teacher profile.
- **After:**

```python
@login_required
@require_perm("can_manage_staff")
def teacher_detail(request, teacher_id):
    teacher = get_object_or_404(
        Teacher, id=teacher_id, school=get_school(request.user))
    results = Result.objects.filter(
        uploaded_by__email=teacher.email, school=teacher.school)
    materials = LearningMaterial.objects.filter(
        uploaded_by__email=teacher.email, school=teacher.school)
```

- **Why:** enforce object-level authorisation server-side and keep the "match by email" fix from crossing tenant boundaries.
- **Tests:** own-school profile 200; other-school profile 404 (`results/tests_tenant_isolation.py`).

## C2 — Remove the shadowing `attendance/` route (HIGH, functional)

- **File:** `results/urls.py`
- **Before:** `path("attendance/", views.mark_attendance, name="mark_attendance")` registered before `path("attendance/", views.attendance, name="attendance")`. First match wins, so the register was unreachable and `reverse("attendance")` pointed at the marking screen.
- **After:** duplicate removed; the register owns `/attendance/`, and teacher marking keeps `/teacher/mark-attendance/` (already registered).
- **Why:** one URL must map to one page; the register is the page the sidebar and reports link to.
- **Tests:** `resolve('/attendance/').url_name == 'attendance'`; `reverse('mark_attendance') == '/teacher/mark-attendance/'`.

## C3 — Repair `fee_defaulters_pdf` and make it tenant-safe (HIGH)

- **File:** `results/views.py`
- **Before:** `Student.objects.filter(fee_due__gt=F("fee_paid"))`, then `s.fee_due - s.fee_paid` per row. Those columns no longer exist → `FieldError` on every request. No school filter, no login requirement.
- **After:** two correlated subqueries (`Invoice.grand_total`, `Fee.amount`) with `Coalesce`, filtered by `fee_due > fee_paid`, restricted to `get_school(request.user)`, decorated `@login_required` + `@require_perm("can_manage_fees")`, and `pending` computed from the annotated values.
- **Why:** restore the feature, derive balances from the current source of truth, constant query count (3) instead of 2 per learner, and stop cross-tenant rollups.
- **Tests:** PDF renders `200` with `Content-Type: application/pdf` for an admin with an invoice/payment; the other school's learner is not included by the school filter.

## C4 — Require login on attendance exports (HIGH)

- **File:** `results/views.py`
- **Before:** `attendance_list_excel` and `attendance_list_pdf` read `request.user.role` with no `login_required`, raising `AttributeError` for anonymous requests.
- **After:** `@login_required` on both; existing `student__school=request.user.school` filter retained for non-CEO roles.
- **Tests:** anonymous GET returns 302 to `/login/` for both.

## C5 — Protect executive analytics (HIGH)

- **File:** `results/views.py`
- **Before:** `reports` and `examinations` returned platform-wide counts to anonymous visitors.
- **After:** `@login_required` on both; in-view school scoping unchanged.
- **Tests:** anonymous GET returns 302 to `/login/`.

## C7 — Repair the attendance register (HIGH)

- **Files:** `results/views.py::attendance`, `results/templates/results/attendance.html`
- **Before:** the view read `rec.student.full_name` (no such field on `Student`) and the student dropdown rendered `s.full_name`. The bug was invisible only because the duplicate `attendance/` route shadowed the register; removing the shadow made the page 500 for every school admin.
- **After:** `rec.student.name` in the view and `{{ s.name }}` in the dropdown.
- **Why:** the register is the page the sidebar links to; it must render real learner names.
- **Tests:** `AttendanceRouteTests.test_register_renders_for_a_school_admin` creates a learner and attendance row and asserts 200 with the name rendered.

## C6 — Regression test module

- **File:** `results/tests_tenant_isolation.py` (new)
- **Contains:** teacher-detail isolation (2), fee defaulters/PDF scoping (2), anonymous analytics (1), attendance route resolution and render (3).

## Verification actually run

| Command | Result |
|---|---|
| `manage.py test results.tests_tenant_isolation results.tests.StaffManagementTests results.tests.StaffPermissionsTests --parallel 1` | **22 tests, OK** (after corrections; 67 tests passed for the page redesign work in the preceding commit) |
| `manage.py check` | No issues |
| Anonymous sweep of 297 named zero-argument routes | 294 × 302, 2 × 200 (static pages), 1 × 400, **0 exceptions** |
| Cross-tenant probes | teacher detail 404 (was 200); student detail/edit/delete 404; staff edit/delete 404 |
| `manage.py check --deploy` | Only `security.W009` (test-environment key) |

## Not changed (deliberately)

- The nine remaining duplicate path strings (same handler, no security impact).
- Query-count reductions on the accountant dashboard and timetable grid (require broader regression coverage).
- Any model, migration, permission name, URL, or displayed field.
- No test was skipped, weakened or marked expected-failure.
