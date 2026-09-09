# Architecture: Core Schema & Modular Foundation

## Overview

This project is a multi-tenant Django school management system. All existing
functionality lives in the `results` app (models, views, templates). New
features are built as **independent module apps** under `modules/<feature>/`
that import core models from `results` — core code is never modified to add
a module.

```
srms/            # project settings & root urls
results/         # CORE app: all shared models + existing features
modules/         # one Django app per new feature module
  example/       # reference scaffold (models, views, urls, templates)
  curriculum/    # curriculum documents, calendars, schemes, and lesson plans
docs/            # this documentation
```

## Core tables (in `results.models`)

| Model | Purpose | Key fields |
|---|---|---|
| `School` | Tenant root. Every per-school row FKs here. | `name`, `code` (unique, e.g. `SCH0001`), `subscription_plan`, `subscription_expiry` |
| `User` | Custom auth user (`AUTH_USER_MODEL = results.User`). | `role`, `school` FK |
| `SchoolClass` | A class/grade within a school. | `name`, `stream`, `school` |
| `AcademicYear` | School-scoped academic year. | `school`, `name` (unique per school), `start_date`, `end_date`, `is_current` |
| `Term` | Term within a year. | `name`, `school`, `academic_year` (nullable FK), unique per (school, academic_year, name) |
| `Student`, `Teacher` | People records, each FK'd to `School`. | |

### Roles

`User.role` choices: `ceo`, `super_admin`, `admin` (school admin), `teacher`,
`student`, `parent`. Existing role checks are unchanged; `super_admin` and
`parent` are available for new modules.

### Subscriptions

`SchoolSubscription` is the **source of truth** for plan/expiry (used by
`results.decorators.subscription_required`). `School.subscription_plan` and
`School.subscription_expiry` are nullable mirror fields backfilled from it —
convenient for reads, but write subscription changes through
`SchoolSubscription`.

### Years and terms

Legacy code stores loose year/term values (e.g. `FeeStructure.academic_year`
integer, `Invoice.term` char). These keep working. **New modules must FK to
`AcademicYear` and `Term` instead.** Existing global `Term` rows with no
school have `academic_year=NULL` — that's expected.

## FK conventions for module models

1. Every per-school table has `school = models.ForeignKey("results.School", on_delete=models.CASCADE)`.
2. User references use `settings.AUTH_USER_MODEL` with `on_delete=models.SET_NULL, null=True` unless the row is meaningless without the user.
3. Time-scoped data FKs to `AcademicYear` and/or `Term` (nullable if optional).
4. Class-scoped data FKs to `results.SchoolClass`.
5. Never duplicate a core model inside a module.

## Feature gating

- **Per-school feature toggles:** `SchoolFeatureAccess` (one row per school,
  boolean per feature). Add a boolean field for your module when needed.
- **Per-user module permissions:** `ModulePermission` (`user`, `module`,
  `can_view`, `can_edit`). Add your module key to `ModulePermission.MODULES`.
- **Subscription gate:** decorate views with
  `results.decorators.subscription_required`.

## Recipe: adding a new module

1. Create the app package:
   ```
   modules/<feature>/
     __init__.py  apps.py  models.py  views.py  urls.py
     migrations/__init__.py
     templates/<feature>/...
   ```
   In `apps.py`, set `name = "modules.<feature>"` and a unique
   `label = "module_<feature>"`.
2. Register it in `srms/settings.py` `INSTALLED_APPS`:
   `'modules.<feature>.apps.<Feature>Config'`.
3. Mount its urls in `srms/urls.py`:
   `path("modules/<feature>/", include("modules.<feature>.urls"))`.
4. Define models following the FK conventions above; run
   `python manage.py makemigrations module_<feature> && python manage.py migrate`.
5. Gate views with `@login_required` + `@subscription_required` and, where
   relevant, `SchoolFeatureAccess` / `ModulePermission` checks.
6. Keep templates under `modules/<feature>/templates/<feature>/` (APP_DIRS
   picks them up automatically).

Never edit `results` models/views to add a module — only settings and root
urls change. Migrations for core (`results`) must remain additive and
non-breaking (nullable/defaulted fields only).

`modules/example/` is a minimal working reference.
