# 08 — Tenant Isolation and Privacy Report

## 1. Tenant model

- Every school-scoped model carries a `school` FK; users carry `school` (nullable for Control Tower).
- Guards resolve the tenant **server-side** from `request.user.school` (or the teacher/staff relationship), never from a URL or POST parameter.
- Control Tower accounts are school-less and may read across schools; an account with a Control Tower role but a school attached stays pinned to that school (explicitly tested).

## 2. Isolation evidence

Existing regression suites executed in this audit:

| Suite | What it proves |
|---|---|
| `results.tests_isolation` | Dashboard, user directory, feature access, suspension, fee/teacher/exam filters, health passports, audit analytics, conversations, allergies |
| `results.tests_isolation.ExtendedModuleIsolationTests` | Sports teams, discipline records, accommodation dorms/beds, EduSport workspace and platform console |
| `results.tests_tuition_security` | Tuition portal access, assessment sitting rules, entitlement enforcement |
| `results.tests_media_security` + new `tests_production_hardening` | Media session and tenant policy |
| `modules.*` tests | Module-level tenant resolution |

Representative assertions that pass:
- School B's dashboard ID guessed by School A → 404.
- School A admin cannot edit/delete School B's user → redirect, record intact.
- School B's health passport → 404.
- School B's sports team → 404; list excludes it.
- School B's discipline record → 404; log excludes it.
- School B's dormitory cannot be edited via POST → 404.
- EduSport platform console for another organisation → not 200.
- Audit analytics and school CSV are Control Tower only.

## 3. Cross-tenant issues found

### TEN-01 — Sensitive media readable by any authenticated user (CRITICAL) — FIXED

Documented in SEC-01. Files under `student_photos/`, `teacher_photos/`, `staff_photos/`, `staff_documents/` and `payslips/` are now resolved to their owning school and refused across tenants.

### TEN-02 — Media prefixes outside the resolver (MEDIUM) — OPEN

`profile_pics/`, `profile_images/`, `transport/docs/`, `transport/incidents/`, `communication/attachments/`, `news_attachments/`, `library/ebooks/`, `learning_materials/` remain session-gated only. Some are intentionally school-visible; attachments and transport documents deserve the same ownership mapping. Extend `results/media_access.py`.

### TEN-03 — `SchoolAdmin` mapping is unreliable (MEDIUM) — OPEN

Operational finding from prior work: several `SchoolAdmin` rows point at school 1 while the authoritative `user.school` differs. Code should use `user.school`, not `SchoolAdmin.school`, for tenant resolution. Current tests model the correct behaviour; the stale rows should be audited and corrected with a data migration.

## 4. Privacy assessment

### Data categories processed

Children's identities and photographs, guardian contacts, attendance, discipline, academic results, health records, staff identity documents, payroll and bank/statutory data, payment references, communications.

### Obligations considered

- **Kenya Data Protection Act, 2019** — lawful basis, data minimisation, storage limitation, security safeguards, data-subject rights, breach notification to the ODPC, cross-border transfer conditions.
- **GDPR** where EU data subjects are processed — lawful basis, transparency, erasure, processor agreements, transfer safeguards.

### Technical position

| Theme | Observation | Status |
|---|---|---|
| Access control | Server-side tenant guards across modules; media gap fixed | Improved |
| Encryption in transit | TLS terminated at Cloudflare; HSTS/preload configured | Configured |
| Encryption at rest | Provider-dependent (Railway PostgreSQL/volume); integration secrets Fernet-encrypted in DB | Partial |
| Audit trail | `AuditLog` with school/user/time indexes; sign-in events | Present |
| Data minimisation | Collection is broad (health, payroll, documents) but tied to school operations | Needs DPO review |
| Retention | No automated retention schedule for student/staff records, audit logs or health data | **Gap** |
| Erasure | No verified end-to-end deletion/export workflow for a data-subject request | **Gap** |
| Consent/lawful basis | School-as-controller model implied; no recorded consent notices in code | **Gap** |
| Breach response | Logging exists; no documented incident runbook in this repo | **Gap** |
| Cross-border transfer | Hosting region and processor list not documented in repo | **Gap** |
| Processor agreements | Not verifiable from code | **Gap** |

**No compliance claim is made.** Passing technical tests does not establish legal compliance. A Data Protection Officer and legal counsel must review notices, lawful basis, retention, processor contracts and cross-border transfers. This audit did not process or expose real customer records; verification used synthetic/local data.

## 5. Privacy recommendations (priority order)

1. Publish a retention schedule per record class and implement enforcement commands (students after leaving, audit logs, health records, CCTV/attendance).
2. Build a verified data-subject export/erasure workflow with dual control and audit logging.
3. Extend media tenant ownership to all private prefixes (TEN-02).
4. Correct stale `SchoolAdmin.school` rows (TEN-03).
5. Document hosting region, sub-processors and transfer safeguards; execute DPAs.
6. Add a breach-response runbook with ODPC notification timelines.
7. Review whether health and payroll data require stricter role separation than the current capability flags provide.
