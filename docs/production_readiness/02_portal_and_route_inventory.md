# 02 — Portal and Route Inventory

## 1. Method

The URL tree was resolved at runtime with `django.urls.get_resolver()` and flattened to 1,488 concrete patterns. Routes were grouped by mount prefix. HTTP status and latency were then measured for 28 representative authenticated pages using Django's test client against the local database (18 schools, 35 students, one active offer campaign) with `scripts/perf_probe.py`. Logged-in identities were selected per role from existing users.

**This is not an exhaustive 1,488-route × every-role matrix.** Running every route against every role requires a seeded staging tenant per role and was not available. The tables below distinguish measured routes from unmeasured ones.

## 2. Route distribution

| Mount / portal | Patterns | Share | Notes |
|---|---:|---:|---|
| `/admin/` | 558 | 37.5% | Django admin; only superusers should reach it |
| Core (dashboard, students, staff, finance, exams, timetable, HR, CEO) | 426 | 28.6% | `results.urls`, 18,317-line view module |
| `/tuition/` core | 82 | 5.5% | Tuition Room portal (staff, tutor, student, parent) |
| `/modules/library/` | 49 | 3.3% | |
| `/modules/curriculum/` | 47 | 3.2% | |
| `/onboarding/` | 46 | 3.1% | Control Tower contracts |
| `/modules/communication/` | 45 | 3.0% | |
| `/modules/alumni/` | 36 | 2.4% | |
| `/modules/transport/` | 34 | 2.3% | |
| `/modules/health/` | 32 | 2.2% | |
| `/modules/sports/` + `/edusport/` | 36 | 2.4% | |
| `/modules/accommodation/` | 23 | 1.5% | |
| `/modules/discipline/` | 20 | 1.3% | |
| `/documentation/` | 18 | 1.2% | |
| `/modules/erp/` | 17 | 1.1% | |
| `/modules/payments/` | 10 | 0.7% | Callbacks are intentionally public |
| `/modules/boardroom/` | 9 | 0.6% | |
| `/modules/email/` | 8 | 0.5% | |
| `/modules/sms/` | 7 | 0.5% | |
| `/modules/billing/` | 6 | 0.4% | |
| `website/` public site + home | 1 root include | — | Marketing pages | 
| Media / health | 2 | — | `/media/<path>`, `/healthz` |

765 routes accept a dynamic identifier (integer or slug), which is the primary IDOR/BOLA surface and the reason tenant-scoping tests concentrate there.

## 3. Measured portal pages (local SQLite, warm cache)

| Portal / role | Route | Status | Latency | Queries | HTML size |
|---|---|---:|---:|---:|---:|
| School Admin | `/school-admin/dashboard/` | 200 | 86.1 ms | 56 | 300 KB |
| Control Tower | `/dashboard/` | 200 | 83.6 ms | 56 | 301 KB |
| School Admin | `/students/` | 200 | 12.7 ms | 19 | 37 KB |
| School Admin | `/school-admin/teachers/` | 200 | 16.1 ms | 30 | 43 KB |
| School Admin | `/fees/report/` | 200 | 15.8 ms | 33 | 3.5 KB |
| School Admin | `/academic-hub/` | 200 | 17.4 ms | 24 | 48 KB |
| School Admin | `/exams/manage/` | 200 | 9.9 ms | 16 | 31 KB |
| School Admin | `/discipline/` | 200 | 14.4 ms | 22 | 36 KB |
| HR | `/hr/` | 200 | 37.2 ms | 42 | 87 KB |
| HR | `/hr/workspace/` | 200 | 18.0 ms | 28 | 54 KB |
| HR | `/hr/payroll-runs/` | 200 | 12.9 ms | 20 | 42 KB |
| School Admin | `/school-admin/activity-log/` | 200 | 37.8 ms | 22 | 54 KB |
| School Admin | `/school-admin/teacher-workload/` | 200 | 12.3 ms | 18 | 39 KB |
| Control Tower | `/ceo/school-control/` | 200 | 10.7 ms | 12 | 26 KB |
| Control Tower | `/ceo/users/` | 200 | 22.1 ms | 38 | 61 KB |
| Teacher | `/teacher/dashboard/` | 200 | 45.0 ms | 73 | 59 KB |
| Teacher | `/teacher/marks-entry/` | 200 | 19.0 ms | 33 | 43 KB |
| Teacher | `/teacher/report-cards/` | 200 | 17.4 ms | 30 | 40 KB |
| Teacher | `/teacher/attendance/` | 200 | 19.9 ms | 32 | 45 KB |
| Parent | `/parent/dashboard/` | 200 | 30.3 ms | 52 | 49 KB |
| Parent | `/parent/fees/` | 200 | 15.3 ms | 21 | 48 KB |
| Parent | `/parent/results/` | 200 | 24.3 ms | 36 | 53 KB |
| Student | `/student/dashboard/` | 200 | 35.4 ms | 62 | 52 KB |
| Student | `/student/results/` | 200 | 19.6 ms | 31 | 52 KB |
| Student | `/student/fees/` | 200 | 19.9 ms | 39 | 47 KB |
| Staff | `/staff/dashboard/` | 200 | 26.8 ms | 34 | 46 KB |
| Admin | `/receipts/` | 302 | 3.3 ms | 6 | redirect |
| Admin | `/finance/` | 302 | 3.7 ms | 6 | redirect |

All probed pages returned either 200 or an intentional redirect. No 500s appeared in the probe.

## 4. Portal access model

| Portal | Where | Intended users | Server-side gate observed |
|---|---|---|---|
| Public website | `/` | anonymous | none (by design) |
| Login / password reset | `/login/`, `/portal/forgot-password/` | anonymous | throttle added this audit |
| School Admin | `/school-admin/*`, `/dashboard/` | `admin` with school | `login_required` + role checks + school scoping |
| Teacher portal | `/teacher/*` | `teacher`, `staff` | role check + teacher→class scoping |
| Parent portal | `/parent/*` | `parent` | parent↔student relationship scoping |
| Student portal | `/student/*` | `student` | own-record scoping |
| Staff portal | `/staff/*` | `staff` | staff record scoping |
| HR / Payroll | `/hr/*` | permitted staff/admin | `require_perm` / capability flags |
| Tuition Room | `/tuition/*` | tuition staff/tutor/student/parent | `tuition_auth` gates |
| Control Tower | `/ceo/*`, `/dashboard/` (platform) | `ceo`, `super_admin`, superuser | role checks; school-less account required for cross-tenant reads |
| EduSport platform | `/edusport/*` | organisation admins | link + activation-code gate |
| Module portals | `/modules/*` | school staff | module gate + tenant resolution |

## 5. Route-specific findings

| ID | Finding | Severity | Status |
|---|---|---|---|
| R-01 | `/timetable/move/` was CSRF-exempt and accepted state changes; no template or JS caller was found that needs the exemption | HIGH | **Fixed** — now `@require_POST` with CSRF enforced |
| R-02 | `/media/<path>` accepted any authenticated session for another tenant's student/staff documents | CRITICAL | **Fixed** — ownership resolver added |
| R-03 | `/healthz` returns 200 without checking the database or cache, so a broken DB still looks healthy to Railway | LOW | Documented; not changed (readiness semantics need an operational decision) |
| R-04 | Duplicate auth definitions (`login_view`, `logout_view`, `performance_level`) meant the second copy silently won | LOW | **Fixed** — duplicate block removed (102 lines) |
| R-05 | Payment callbacks (`/modules/payments/callback/*`, alumni M-Pesa callback) are public and unauthenticated | MEDIUM | Accepted residual: required by providers; idempotent matching by checkout ID; no signature available from Daraja |
| R-06 | 765 dynamic-ID routes; isolation tests cover health, sports, discipline, accommodation, communication, audit, tuition | MEDIUM | Partially verified; exhaustive per-route matrix not executed |

## 6. Broken/duplicate route observations

- No duplicate URL patterns produced different views; duplicate *function names* in `views.py` are documented in doc 01/11.
- `/home/` intentionally 301-redirects to `/`.
- `/receipts/` and `/finance/` redirect to the fees dashboard tab (302), by design.
- Admin exposes 558 patterns; production should restrict `/admin/` by network policy or role, because it is a large privileged surface.

## 7. Limitations

- No production traffic, CDN logs, APM traces or real-user monitoring were available.
- Routes requiring external credentials (payments, SMS, email, WhatsApp, Meet, OpenAI) were not exercised end-to-end.
- Mobile/tablet rendering and real-network latency were not tested in a browser during this audit.
