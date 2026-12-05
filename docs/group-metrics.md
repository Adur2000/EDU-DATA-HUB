# Group Metrics — definitions, sources and snapshots

Status: **definition only (Gate 1).** No figure in any group screen may exist
without the definition, source and `as_of` recorded here. If a source is
incomplete, the UI must say so — never show a number that looks complete when
it is not.

Live data context: SQLite, 18 schools, 107 users, 33+ students, 207+ applied
migrations. No snapshots exist today; every dashboard aggregates live.

---

## 1. Rules for every number

1. **Definition first.** A metric is only added here with a formula.
2. **One source of truth.** The source column names the model/field. No metric
   is computed from two disagreeing sources (e.g. never mix `School.subscription_plan`
   with `SchoolSubscription` — the latter wins, per `results/models.py:27`).
3. **`as_of` is mandatory.** Every value carries the timestamp of the data it
   was computed from, and whether it is live or snapshot.
4. **Completeness flag.** `complete | partial | stale`, with the reason
   (`missing_attendance`, `no_fee_structure`, `school_suspended`, …).
5. **No estimates.** A missing denominator yields `n/a`, never `0 %`.
6. **Group scope only.** A rollup includes exactly the schools where
   `School.group = <this group>`. Schools detached mid-period are excluded and
   the exclusion is shown.

---

## 2. Per-school metrics (and their group rollup)

### 2.1 Enrolment

| Metric | Definition | Source | Rollup | Notes |
|---|---|---|---|---|
| Active students | Count of `Student` rows for the school with no `date_left` equivalent (model has no leave flag — **use all rows**) | `results.Student` | Sum | Exact |
| New admissions (period) | `Student` rows with `created_at`/admission date in period | `results.Student` | Sum | **UNVERIFIED** which field is the admission date; confirm before display |
| Student capacity used | `students / plan.max_students` (0 = unlimited) | `SubscriptionPlan.max_students` | Weighted | Show "unlimited" when 0, never 100 % |

### 2.2 Staff

| Metric | Definition | Source | Rollup |
|---|---|---|---|
| Staff on roll | Count of `StaffRecord` for the school | `results.StaffRecord` | Sum |
| Teachers | Count of `Teacher` (`date_left IS NULL`) | `results.Teacher` | Sum |
| Teacher : student ratio | teachers / students | derived | Ratio of sums, not mean of ratios |

### 2.3 Attendance

| Metric | Definition | Source | Rollup | Completeness |
|---|---|---|---|---|
| Attendance rate (period) | `Present / (Present + Absent + Late)` over `Attendance` rows in period | `results.Attendance.status,date` | Sum numerator and denominator, then divide | `partial` if any school in the group has zero rows for the period |
| Days recorded | distinct `Attendance.date` | `results.Attendance` | — | Show per school; a group day count is meaningless |

### 2.4 Fees and collection

| Metric | Definition | Source | Rollup | Notes |
|---|---|---|---|---|
| Billed (period) | `Sum(Invoice.grand_total)` issued in period | `results.Invoice` | Sum | Excludes drafts if a status field exists — **UNVERIFIED** |
| Collected (period) | `Sum(Fee.amount)` for payments in period | `results.Fee` | Sum | Cash basis |
| Outstanding | Billed − Collected, floored at 0 per school, then summed | derived | Sum of per-school values | Never net a credit in one school against a debt in another |
| Collection rate | Collected / Billed | derived | Ratio of sums | `n/a` when Billed = 0 |
| Waivers | `modules.library.Fine.status="waived"` only covers library fines; fee waivers have no dedicated model | — | — | **Gap**: do not report a "waivers" figure until the source exists |

### 2.5 Results / academic

| Metric | Definition | Source | Rollup | Notes |
|---|---|---|---|---|
| Mean score | `Avg(Result.marks)` across results in period | `results.Result` | Weighted mean (sum marks / count), never mean of means | Different grading systems per school — label the group figure as "raw marks mean" |
| Pass rate | `Result.marks >= 50 / all results` (the platform's own pass rule, `results/views.py:4090+` uses `marks__gte=50`) | `results.Result` | Ratio of sums | State the 50-mark rule explicitly; per-school grading rules may differ (**UNVERIFIED** whether a configurable pass mark exists in `GradingRule`) |
| Results published | Count of `ResultPublication` rows for the school in period | `results.ResultPublication` | Sum | — |

### 2.6 Payroll / HR cost

| Metric | Definition | Source | Rollup | Notes |
|---|---|---|---|---|
| Payroll cost (month) | `Sum(PayrollRecord.net_pay)` for records in runs whose month matches | `results.PayrollRecord`, `results.PayrollRun` | Sum | Closed runs only for a "final" figure; open runs are `partial` |
| Staff cost ratio | payroll cost / collected | derived | Ratio of sums | `n/a` if collected = 0 |

### 2.7 Platform state

| Metric | Definition | Source | Rollup |
|---|---|---|---|
| School status | `SchoolControl.is_suspended`, `SchoolSubscription.is_valid()`, `days_left()` | `results.SchoolControl`, `results.SchoolSubscription` | List, not summed |
| Modules enabled | `len(SchoolFeatureAccess.enabled_modules())` | `results.SchoolFeatureAccess` | Per school; group average only with the count shown |
| Last activity | `Max(AuditLog.timestamp)` for the school | `results.AuditLog` | Max per school |

---

## 3. Group-level metrics (new in R3)

| Metric | Definition | Depends on |
|---|---|---|
| Group enrolment | Sum of active students across member schools | 2.1 |
| Group collection rate | Σ collected / Σ billed | 2.4 |
| Group attendance rate | Σ present / Σ marked | 2.3, with `partial` if any school lacks data |
| Group payroll cost | Σ net pay, closed runs only | 2.6 |
| School health score | **Composite, must be published as a formula**, e.g. 0.3·collection rate + 0.3·attendance rate + 0.2·pass rate + 0.2·(1 − staff cost ratio) | 2.3–2.6 | 
| Benchmark rank | Percentile of a school against the group median for each component | 3.1–3.4 |

**A composite score is only allowed once every component is available; otherwise
the score is `n/a` with the missing components listed.** No weighted score may
be invented from partial data.

---

## 4. Snapshot strategy

### 4.1 Why

Live aggregation across 20 schools scans `Result`, `Attendance`, `Fee`,
`Invoice` on every page load. The existing Control Tower already replaced an
N+1 loop (`results/views.py:4085` comment: ~11 queries per school), which shows
the pattern the codebase expects: **grouped queries, not per-school loops.**

### 4.2 Shape

```text
results.GroupMetricSnapshot
  group        : FK SchoolGroup
  school       : FK School (nullable — null row is the group rollup)
  period_start : Date, period_end : Date
  metric       : CharField (key from section 2/3)
  value        : DecimalField (null allowed)
  numerator / denominator : DecimalField (nullable — so ratios are re-derivable)
  completeness : complete | partial | stale
  reason       : CharField (why partial)
  source_note  : CharField (models/fields used)
  as_of        : DateTimeField
  UniqueConstraint (group, school, period_start, period_end, metric)
```

### 4.3 Generation

- Management command `python manage.py group_snapshot --group <id> --period <month>`,
  idempotent (upsert on the unique constraint).
- Runs on demand from the Control Tower and by the same cron pattern already
  documented for backups (`scripts/backup_db.sh`); no new broker or worker.
- Reads serve snapshots when present and fresh; otherwise compute live **and
  label the result `live`**, never silently mixing.

### 4.4 Freshness

| Display | Rule |
|---|---|
| Dashboard headline | Snapshot if `as_of` < 24 h old, else recompute live and mark `live` |
| Board pack (R3) | Snapshot only; refuses to render if any required metric is `partial`, and lists what is missing |
| Benchmark | Only compares metrics whose completeness is `complete` for every school in scope |

### 4.5 Performance targets (to be measured in R3, not assumed)

- Group dashboard ≤ 2 s on the current SQLite dataset with 18 schools.
- No endpoint may issue a query per school; use `.values("school_id").annotate(...)`
  as `_by_school` already does.
- Measure with `python manage.py shell` + `django.test.utils.CaptureQueriesContext`
  and record the query count in the R3 gate report. No speedup claim without a
  before/after number.

---

## 5. What will be shown as incomplete, by design

- Attendance when a school has no rows for the period.
- Pass rate when a school uses a different grading scale (raw-mark mean is
  labelled, not silently compared).
- Payroll when a run is open.
- Any school that is suspended or whose subscription expired — the group figure
  excludes it and states the exclusion.
- "Fee waivers" and "admissions date" until a real source is confirmed.

---

## Implemented in Release 2

Source of truth: `results/snapshots.py` (`METRIC_DEFINITIONS`), written by
`manage.py snapshot_school_kpis` (cron `0 2 * * *`) into
`results.SchoolKpiSnapshot`, one row per school per day.

| Key | Formula | Source | Period |
|---|---|---|---|
| `students` | `COUNT(Student where school = school)` | `results.Student` | as at the snapshot date |
| `teachers` | `COUNT(Teacher where school = school)` | `results.Teacher` | as at the snapshot date |
| `staff` | `COUNT(StaffRecord where school = school)` | `results.StaffRecord` | as at the snapshot date |
| `fees_billed` | `SUM(Invoice.grand_total)` | `results.Invoice` | all invoices on record |
| `fees_collected` | `SUM(Invoice.paid_amount)` | `results.Invoice` | all invoices on record |
| `fees_outstanding` | `SUM(Invoice.balance)` | `results.Invoice` | all invoices on record |
| `payroll_net` | `SUM(PayrollRecord.net_salary)` for the latest year/month having records | `results.PayrollRecord` | most recent payroll month |
| `payroll_paid` | `COUNT(PayrollRecord where is_paid)` in that same month | `results.PayrollRecord` | most recent payroll month |

**Rules**

- Group totals are the **sum of the per-school stored values**; the group page
  never re-queries the schools. `results.tests_group_r2.SnapshotTests` asserts
  the invariant and that a later enrolment does not change a stored snapshot.
- Money is stored as a decimal string, summed with `Decimal` (JSON-safe, no
  float drift), and rendered with two places.
- Currency: one currency per deployment. If a group ever spans currencies, the
  metric must gain a currency dimension before release; this is recorded as a
  known gap rather than silently adding values of different currencies.
- **Incomplete**: a school with no snapshot shows `no snapshot`, is excluded
  from the group total, and the page states how many schools are missing.
  A metric that is absent for a school contributes nothing and is shown as
  `—`, never as zero.
- The live drill-down (`/group/school/<id>/?live=1`) recomputes one school with
  the same function, so a school admin can reconcile the stored figure.
- Payroll never includes an open (unclosed) run's unpaid slips in
  "paid"; it reports the stored `is_paid` flag exactly as HR sees it.

**Not implemented as metrics in R2** (deliberately, no confirmed source):
attendance rate, pass rate, fee waivers, admissions date, budget variance.

---

## Implemented in Release 2

Source of truth: `results/tenant.py` (`ROLE_CAPABILITIES`) and
`results/models.py` (`OrganisationMembership.ROLES`).

| Capability | director | finance | hr | registrar | school_admin | member |
|---|---|---|---|---|---|---|
| view_group | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| switch_school | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| view_school | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| write_school | ✓ | | | | ✓ | |
| view_finance | ✓ | ✓ | | | ✓ | |
| manage_finance | ✓ | ✓ | | | ✓ | |
| view_hr | ✓ | | ✓ | | ✓ | |
| manage_hr | ✓ | | ✓ | | ✓ | |
| manage_members | ✓ | ✓ | ✓ | | | |
| approve | ✓ | ✓ | ✓ | | ✓ | |
| view_audit | ✓ | | | | ✓ | |

**Grant rules (enforced in code and tested)**

1. Only the CEO assigns `director` (`can_assign_role(..., is_ceo=True)`).
2. Nobody can assign a role whose capability bundle is not a subset of their
   own (`assignable_roles`).
3. Nobody can edit their own membership (no self-escalation).
4. A Director cannot edit another Director; only the CEO can.
5. A `custom` bundle must be a subset of the granter's capabilities and is
   filtered against `ALL_CAPABILITIES` on read as well as write.
6. Finance/HR may manage members only inside their delegated scope: the target
   must hold a subset of their capabilities.
7. Group writes are additionally gated by middleware by URL family:
   `/hr/`, `/payroll*`, `/contracts/`, `/leave/`, `/staff/` need `manage_hr`;
   `/accountant/`, `/fees/`, `/invoices/`, `/payments/`, `/expenses/`,
   `/budgets/`, `/finance/`, `/ledger/` need `manage_finance`; every other
   write needs `write_school`.
8. `super_admin`, `ceo` and superuser remain platform roles and are never
   assignable through a group screen.
