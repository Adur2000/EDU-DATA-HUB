# 08 — Tenant Isolation and Privacy Report

**Test design:** synthetic tenants created inside a rolled-back transaction (`Isolation Test School`, code `ISO1`) in the development database. No real customer record was used, and no cross-tenant write was persisted.

## 1. Probes executed

Actor: authenticated school-1 admin (`evanceo`, `school_id=1`). Target: records owned by the second, freshly created school.

| Probe | Request | Before | After | Assessment |
|---|---|---|---|---|
| Student detail | `student_detail` | 404 | 404 | Isolated |
| Student edit | `edit_student` | 404 | 404 | Isolated |
| Student delete | `POST delete_student` | 404, record survived | 404, record survived | Isolated |
| Teacher edit | `edit_teacher` | 404 | 404 | Isolated |
| **Teacher detail** | `teacher_detail` | **200 — another school's profile rendered** | **404** | **Was CRITICAL, fixed** |
| Staff edit/delete | `edit_staff` / `delete_staff` | 404 (`get_object_or_404(..., school=school)`) | 404 | Isolated |

Root cause: `teacher_detail` used `Teacher.objects.get(id=teacher_id)` with no school filter and no permission decorator; the template renders the teacher's name, school, results and materials. It now uses `get_object_or_404(Teacher, id=..., school=get_school(request.user))`, requires `can_manage_staff`, and scopes the results/materials lookups to the teacher's school so a shared email cannot pull cross-tenant rows.

Regression tests: `results/tests_tenant_isolation.py::TeacherDetailTenantIsolationTests` (own school 200, other school 404).

## 2. Anonymous access sweep

297 zero-argument named routes requested with no session. Before: 10 returned 200 (including executive analytics), 3 raised uncaught exceptions. After: 2 static pages (`help-support`, `no-school`), 294 redirects, **0 exceptions** (`02_portal_and_route_inventory.md`).

## 3. Isolation patterns confirmed in code

- `get_school(request.user)` used by the audited list/detail/edit/delete views; superusers (`school=None`) are handled explicitly as Control Tower.
- The attendance register pins school users to `request.user.school_id` regardless of querystring; only Control Tower roles may switch schools.
- Attendance exports filter `student__school=request.user.school` for non-CEO roles.
- `fee_defaulters_pdf` was scoped to `get_school(request.user)` during this audit.
- HTML is marked `private, no-store`, preventing shared-cache leakage between tenants.

## 4. Not verified (material gaps)

| Area | Status |
|---|---|
| EduSport (clubs, federations, leagues, teams) isolation | **Not tested** — no fixtures prepared in the audit window |
| Tuition-only accounts and entitlement enforcement | **Not tested** end-to-end |
| HR/payroll confidentiality between staff roles | **Not tested** (payslip views only inspected) |
| Parent/student portal cross-record access | **Not tested** |
| Uploaded-file cross-tenant access | **Not tested** (`09_file_storage_security_report.md`) |
| Report/export scoping at scale | Partially inspected (attendance exports, fee defaulters) |
| Cache-key tenant isolation with Redis | **Not audited**; `NoStoreHTMLMiddleware` inspected only |

These gaps are why the platform cannot be marked READY on tenant isolation.

## 5. Privacy assessment (Kenya DPA 2019 / GDPR)

Technically present:

- Role-based access control and tenant scoping (with the corrected gap above).
- Audit trail via `AuditMiddleware` and activity-log views.
- Partial data minimisation: directory pages show only needed columns; HTML is private/no-store.
- Deletion paths exist (student/staff/teacher delete, data import), but **no documented retention schedule or erasure workflow** was found.
- Consent models exist in some modules, but no consent-capture audit was performed.

Legal/DPO review still required (not a technical pass):

1. Lawful basis and consent notices for children's data, including parental consent capture.
2. Retention and deletion schedule per data category (results, attendance, payroll, documents, communication logs).
3. Data-subject request workflow (access, correction, erasure) and response SLA.
4. Breach notification procedure with a 72-hour assessment path.
5. Cross-border transfer position for hosting (Railway/Cloudflare regions) and sub-processors.
6. Encryption at rest evidence from the hosting provider; application-level encryption covers only integration credentials, not learner data.
7. DPIA for payroll/financial and children's data processing.

**No claim of legal compliance is made.**
