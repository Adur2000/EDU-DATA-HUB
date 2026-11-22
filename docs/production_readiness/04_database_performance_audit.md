# 04 — Database Performance and Integrity Audit

**Environment:** SQLite (WAL, `synchronous=NORMAL`, `busy_timeout=5000`, `transaction_mode=IMMEDIATE`). Production is PostgreSQL via `DATABASE_URL` with `conn_max_age` (default 600) and `conn_health_checks=True`. `EXPLAIN ANALYZE` could not be captured for PostgreSQL here, so index advice below is **inspection-based, not plan-based**.

## 1. Connection management

- `dj_database_url.parse(..., conn_max_age=env_int('DJANGO_DB_CONN_MAX_AGE', 600), conn_health_checks=True, ssl_require=...)`: persistent connections with health checks, avoiding a TCP+TLS handshake per request.
- SQLite uses WAL + `IMMEDIATE` transactions so audit-log writes do not block readers; suitable for development, not the production engine.

## 2. Query volume per request (measured)

| Page | Queries |
|---|---:|
| Accountant dashboard | 104 |
| Timetable grid | 76 |
| School Admin dashboard | 53 |
| Admissions register | 56 |
| Teachers & Staff | 42 |
| Admissions overview | 32 |
| Academic Hub | 26 |
| Analytics | 19 |

No page is pathological on this dataset, but 104 queries for one dashboard is a scaling liability: each is a round-trip in production. Highest-value reductions (not implemented — outside this audit's safe-change budget):

1. Accountant dashboard: replace per-card aggregates with conditional aggregation (`Count(..., filter=Q(...))`).
2. Timetable grid: `select_related` teacher/subject/class/stream and prefetch the timeslot list once.
3. School Admin dashboard: combine counts into grouped queries.

## 3. N+1 and redundant lookups found

- `fee_defaulters_pdf` ran **two aggregate queries per learner** via the `Student.balance` property. Rewritten to two correlated subqueries + one filtered query (constant query count).
- `teacher_detail` runs `results.count()` and `materials.count()` after loading both querysets (4 queries where 2 suffice). Low volume; listed for later cleanup.
- `teachers_and_staff` computes all eight directory counters in SQL (`aggregate` / `filter(...).count()`), not by iterating rows — consistent with the measured 42 queries for 26 staff.

## 4. Indexes and constraints (inspection-based)

Present and correct:

- `Student`: `UniqueConstraint(fields=["school", "student_id"], name="unique_student_id_per_school")` — correct multi-tenant numbering.
- Tenant `school` FKs exist on the audited models (`Student`, `Teacher`, `StaffRecord`, `Invoice`, `Fee`, `Attendance`); Django indexes FKs by default.
- `Invoice.invoice_number` is `unique=True`.

Candidates to review with real query plans (**do not add blind indexes**):

- `Fee(student, date)` and `Invoice(student, term, academic_year)` for statements and reports.
- `Attendance(student, date)` for register and export filters.
- `Result(school, exam, student)` for rank computation.

## 5. Financial integrity

- Money is `DecimalField`; computations in `Student`/`Invoice` use `Decimal`, not floats. No float arithmetic was found in the fee paths inspected.
- Balances are derived (`total_invoiced - total_paid`), so the removed `fee_due`/`fee_paid` columns cannot silently disagree with invoices and payments.
- `fee_defaulters_pdf` now derives defaulters from `Invoice.grand_total` versus `Fee.amount` subqueries — the same source of truth as the student statement.
- Transaction boundaries for payments, subscriptions and payroll were **not** load-tested; the financial test modules were not run in full (time limit). Recorded as unverified, not as a pass.

## 6. Duplicate/inconsistent records

No duplicate-row scan was run against production data (none available). The only duplicates found were URL registrations (`02_portal_and_route_inventory.md`), not database rows.

## 7. Limitations

- SQLite cannot demonstrate PostgreSQL planner behaviour, lock contention or deadlock risk; no `pg_stat_statements`, no slow-query log.
- No production dataset, so duplicate detection, orphan-row checks and index selectivity remain unverified.
