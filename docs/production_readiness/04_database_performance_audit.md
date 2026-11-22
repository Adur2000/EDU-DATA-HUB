# 04 — Database Performance and Integrity Audit

## 1. Inventory

| Item | Count |
|---|---:|
| Django models | 357 |
| Physical tables (local SQLite) | 373 |
| Migration files | 173 |
| Pending model changes | 0 (`makemigrations --check --dry-run` → “No changes detected”) |
| Foreign keys with automatic indexes | all `ForeignKey` fields (Django default) |

The largest model module is `results/models.py` with 125 classes and 5,892 lines, covering users, schools, students, staff, exams, results, fees, payroll, offers and audit.

## 2. Backend configuration

**Development / preview:** SQLite with WAL journal, `synchronous=NORMAL`, `busy_timeout=5000`, `transaction_mode=IMMEDIATE`.

**Production:** `DATABASE_URL` → PostgreSQL via `dj-database-url` with:
- `conn_max_age=600` (persistent connections)
- `conn_health_checks=True`
- optional `ssl_require`

**Assessment:** persistent connections and health checks are appropriate for Railway. However, if `DATABASE_URL` is unset in a production process, the app silently falls back to SQLite — a dangerous misconfiguration that would split data across ephemeral containers. This should fail loudly in production. Not changed here because preview environments intentionally use SQLite; recommended as `DJANGO_REQUIRE_DATABASE_URL`.

## 3. Index coverage review

| Area | Finding | Evidence |
|---|---|---|
| `AuditLog` | Composite indexes `(school, -timestamp)` and `(user, -timestamp)`; `module`, `actor_role` individually indexed | `results/models.py:1341` |
| Foreign keys | Django creates an index per FK (school, student, user, class, session, etc.) | framework behaviour |
| `VerificationCode` | `db_index=True` | `results/models.py:3330` |
| `VehiclePosition` | Retention-based pruning command exists (`prune_vehicle_positions --days 90`) | management command |
| Unique constraints | Used for attendance `(student, session, date)` and similar natural keys, preventing duplicate rows | tests and model definitions |

No obviously unindexed high-cardinality filter column was found in the scanned hotspots. **A definitive index audit requires `pg_stat_statements` and query plans from production**, which were unavailable. Adding speculative indexes was deliberately avoided: on a write-heavy school system, unused indexes cost write throughput and disk.

## 4. Query volume findings

Measured per page (local SQLite):

- School admin dashboard: 56 queries
- Control Tower dashboard: 56 queries on 18 schools; 46 queries with 12 synthetic schools in tests (scales sub-linearly, no per-school loop)
- Teacher dashboard: 73 queries
- Student dashboard: 62 queries
- Parent dashboard: 52 queries
- HR dashboard: 42 queries

The existing `results/tests_performance.py` enforces budgets. One budget currently fails: the defaulters page measured **32 queries vs 30 allowed**. This is a real regression signal, not a test defect, and is logged as DB-01 in the bug register.

## 5. Transactions and financial integrity

Reviewed boundaries:

| Workflow | Transaction handling | Assessment |
|---|---|---|
| Offer evaluation/redemption | Snapshot delete + `bulk_create` wrapped in `transaction.atomic()` (`results/offers.py`) | Correct; prevents a school seeing a half-built audience |
| Offer claim approval | Status transition + benefit provisioning in the claim flow | Server-side, idempotent claim codes; reviewed in prior work |
| Payments | `PaymentOrchestrator.handle_callback` matches provider reference and is idempotent under retries | Correct pattern |
| Payroll | Payroll run/record models use decimal fields and finalisation timestamps | No float arithmetic found in payroll totals |
| Fee balances | Decimal fields; `Sum()` aggregation in views | Correct |
| Attendance | Unique constraint prevents duplicate marking | Correct |

No transaction boundary was changed by this audit. No financial calculation was modified.

## 6. Data integrity checks performed

- `manage.py check` → 0 issues.
- `makemigrations --check` → no drift.
- Full test suite: 1,762 tests executed (see doc 13 for failures).
- Media ownership resolver relies on `FileField` path equality; no schema change was needed.
- No destructive command was run against the live database. The test suite uses a disposable test database.

## 7. Risks and recommendations

| ID | Risk | Severity | Recommendation |
|---|---|---|---|
| DB-01 | Defaulters page query count 32 > budget 30 | MEDIUM | Profile the view and remove the extra per-row lookup; restore budget compliance |
| DB-02 | Silent SQLite fallback in production if `DATABASE_URL` missing | HIGH (operational) | Fail fast when `DEBUG=False` and no `DATABASE_URL`, with an explicit preview override |
| DB-03 | No production query-plan evidence | MEDIUM | Enable `pg_stat_statements`; review top 20 statements monthly |
| DB-04 | SQLite dev does not exercise PostgreSQL locking/JSON behaviour | MEDIUM | Run the test suite against PostgreSQL in CI (README states 255/255 previously passed on PG) |
| DB-05 | Large single model module increases merge-conflict and duplicate-definition risk | LOW | Split `results/models.py` by domain in a dedicated refactor |
| DB-06 | Audit log growth is unbounded | MEDIUM | Add retention/archival policy and a scheduled prune command with Control Tower approval |

## 8. Limitations

- No production database, slow-query log, locks monitor or `EXPLAIN` output was available.
- No deadlock or long-transaction observation was possible on SQLite.
- Load-induced connection-pool behaviour was not tested (see doc 14).
