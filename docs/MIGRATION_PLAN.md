# Migration Plan: Adding New Modules to EduDataHub

> Companion to `docs/ARCHITECTURE.md`. This plan is about **adding new feature
> modules** (and, only when strictly needed, additive changes to core) without
> breaking the existing school management system.

---

## 1. Tech stack (ground truth)

| Layer | Choice |
|---|---|
| Language / runtime | Python ≥ 3.12 (managed by `uv` — `uv.lock` + `pyproject.toml`) |
| Web framework | Django ≥ 6.0.7 (`srms/` project) |
| Database | SQLite (`db.sqlite3`, **committed to git**, ~2 MB, contains live demo data) |
| WSGI | gunicorn (`srms.wsgi:application`) |
| Libraries | openpyxl, Pillow, qrcode[pil], xhtml2pdf |
| Frontend | Server-rendered Django templates (no React/Next.js/Node build) |

There is **no** React, Next.js, Node.js, Express, PostgreSQL, or MongoDB anywhere
in this project. Any plan for a JS framework or external DB would be a
rewrite, not a migration.

## 2. Current structure

```
srms/            # settings.py + root urls.py (mounts everything)
results/         # CORE app — ALL shared models (~60 models, ~68 tables)
modules/
  transport/     # Module 3: fleet/transport   (12 models, label module_transport)
  health/        # Module 4: medical records    (12 models, label module_health)
  communication/ # Module 5: comms + alerts     ( 9 models, label module_communication)
  erp/           # Module 1: ops/inventory/HR   ( 7 models, label module_erp)
  library/       # Module: library              ( 7 models, label module_library)
  example/       # reference scaffold (no models)
docs/            # ARCHITECTURE.md, MIGRATION_PLAN.md
```

### Core schema map (`results`)

- **Tenancy root:** `School` — every per-school table FKs here. `SchoolSubscription`
  is the source of truth for plans/expiry; `School.subscription_plan/expiry` are
  nullable mirrors. `SchoolFeatureAccess` (per-school feature toggles),
  `SchoolBillingConfig`, global `SystemSetting`.
- **People:** `User` (custom `AbstractUser`, roles: ceo/super_admin/admin/teacher/student/parent),
  `UserProfile`, `SchoolAdmin`, `Teacher` (+ `TeacherPermission`, M2M `subjects`),
  `Staff`, `Student`, `TeacherAttendance`.
- **Academics:** `SchoolClass`, `Stream`, `Subject`, `Exam`, `Result`,
  `ResultApproval`, `AcademicYear`, `Term`, `Attendance`, `TimeSlot`, `Timetable`,
  `LearningMaterial`.
- **Finance:** `FeeStructure`, `FeeItem`, `Invoice`, `Fee`, `Ledger`, `Revenue`,
  `BankAccount`, `Expense`, `CashbookEntry`, `Budget`, `BudgetLineItem`.
- **Ops / HR:** `Asset`, `AssetAssignment`, `MaintenanceSchedule`, `Contract`,
  `LeaveRequest`, `PayrollRecord`, `Supplier`, `StoreItem`, `StorePurchase`,
  `StoreConsumption`.
- **Tuition:** `TuitionProgram`, `TuitionEnrollment`, `TuitionTeacher`,
  `TuitionAssignment`, `TuitionStudentAssignment`, plus the `TuitionRoom*` family
  (subject/teacher/session/student/assessment/question/result/attendance/
  fees/payment/access).
- **Governance / audit:** `Role`, `RolePermission`, `ModulePermission`,
  `SchoolControl`, `AuditLog`, `SystemEvent`, `UserLoginHistory`,
  `ActiveSession`, `Election`, `Candidate`, `Vote`, `Notification`, `Message`,
  `DisciplineRecord`, `SchoolEvent`.

### Module conventions (observed & required)

- Every per-school table: `school = models.ForeignKey("results.School", on_delete=models.CASCADE, related_name=...)`.
- User references: `settings.AUTH_USER_MODEL` with `on_delete=SET_NULL, null=True`.
- Time-scoped data FKs to `results.AcademicYear` / `results.Term` (nullable).
- Unique app label: `module_<feature>` (`modules/<feature>/apps.py`).
- Views gated with `@login_required` + `@subscription_required` (from
  `results.decorators`; superusers bypass).
- Mounted at `/modules/<feature>/` in `srms/urls.py`; registered in `INSTALLED_APPS`.

## 3. Database state today

- **61 migrations applied** (37 core `results` + 6 module + 18 Django contrib).
- All six module apps have `0001_initial` applied; only `module_library` has a `0002`.
- **Live data (committed `db.sqlite3`):** 1 School, 2 Users, 4 Students,
  3 Teachers, 3 SchoolClasses, 4 Streams, 8 Subjects, 2 Exams, 64 Results,
  64 ResultApprovals, 10 Fees, 5 Invoices, 20 Attendance, 15 Ledger entries,
  232 SystemEvents, 35 Notifications, 3 StoreItems, 9 Timetable rows, 3 Terms,
  1 AcademicYear, 1 Subscription, 1 FeatureAccess, 1 BillingConfig, 1 SystemSetting.
- **Module tables are mostly empty** (transport has 1 vehicle/route/driver/
  assignment/boarding; health has 1 passport; everything else 0 rows). Modules
  are scaffolded but not yet in use — safe to extend.

> ⚠️ Historical note: old core migrations (`0003`, `0010`, `0011`, `0012`) were
> **destructive** (removed fields/tables). That pattern is now forbidden — see
> the golden rules below.

## 4. Golden rules (won't-break guarantees)

1. **New features live in new module apps only.** Never edit `results` models,
   views, or templates to add a feature — only `srms/settings.py` and
   `srms/urls.py` change.
2. **Core migrations are additive-only.** New core fields must be nullable or
   have a default. New tables/indexes are fine. **Never** rename, remove, or
   change the meaning of an existing field; never change `on_delete`; never add
   a unique constraint that existing rows would violate.
3. **One app = one migration stream.** Module migrations (`module_<feature>`)
   are independent of core — adding a module cannot break existing tables.
4. **Never hand-edit generated migration files.** Regenerate with
   `makemigrations` and review with `migrate --plan`.
5. **Never drop or recreate `db.sqlite3`.** It holds the only live data and is
   committed to git; treat it as production.
6. **Back up before any migration work.** `cp db.sqlite3 db.sqlite3.bak-YYYYMMDD`.

## 5. Recipe: add a new module safely

```bash
# 0. Baseline
uv sync
uv run python manage.py check
uv run python manage.py showmigrations            # expect: no unapplied
cp db.sqlite3 db.sqlite3.bak-$(date +%Y%m%d)

# 1. Scaffold the app package
modules/<feature>/
  __init__.py  apps.py (label="module_<feature>")  models.py  views.py  urls.py
  migrations/__init__.py
  templates/<feature>/...

# 2. Wire it up (ONLY these two core files)
#    srms/settings.py  -> add 'modules.<feature>.apps.<Feature>Config' to INSTALLED_APPS
#    srms/urls.py      -> add path("modules/<feature>/", include("modules.<feature>.urls"))

# 3. Models follow the FK conventions in §2 (school FK, user SET_NULL, etc.)

# 4. Migrate (module-only; zero impact on core tables)
uv run python manage.py makemigrations module_<feature>
uv run python manage.py migrate --plan            # review before applying
uv run python manage.py migrate

# 5. Gate views: @login_required + @subscription_required.
#    Optionally add a per-school toggle: add a nullable/defaulted BooleanField
#    to SchoolFeatureAccess (additive core migration) and/or a key to
#    ModulePermission.MODULES.

# 6. Validate (§6 below)
```

## 6. Validation checklist (before calling it done)

```bash
uv run python manage.py makemigrations --check --dry-run   # no pending model drift
uv run python manage.py check                              # system checks pass
uv run python manage.py migrate --plan                     # only expected migrations
uv run python manage.py shell -c "from django.db import connection; print(connection.introspection.table_names()[:5])"
```

- Smoke-test in the preview: log in, verify an existing flow (e.g. fees or
  results) still works, then exercise the new module.
- Verify core table row counts are unchanged after `migrate` (compare with §3).
- Run migrations **before** merging via `scripts/post-merge.sh`
  (`migrate --no-input`) — keep it additive so it stays safe on every merge.

## 7. Rollback plan

- New module migrations are independent → reverse simply:
  `uv run python manage.py migrate module_<feature> 0001` (or `zero` to drop the app).
- Core additive changes can be reversed with
  `uv run python manage.py migrate results <previous>`, but additive-only rules
  mean there is normally nothing to reverse.
- If anything goes wrong mid-work: restore `db.sqlite3.bak-YYYYMMDD`, re-run
  `migrate`, and fix forward. Never delete committed data.

## 8. Deliverables for the next step ("new modules")

Once you pick the module(s) to build, each one ships: a scaffolded app under
`modules/<feature>/`, registration in `settings.py` + mount in `urls.py`, its
`0001_initial` migration, gated views, and a `SchoolFeatureAccess` toggle if
the feature should be sellable per-school.
