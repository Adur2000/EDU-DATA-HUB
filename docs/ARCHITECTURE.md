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

## EduSport tenancy layer (`modules/edusport`)

EduSport is the sports product on top of the existing Sports & Clubs engine.
The dependency runs **one way**: `modules.sports` may import and FK
`modules.edusport`, never the reverse at module level.

- **Tenant root:** `SportsOrganisation` (type, parent hierarchy, country,
  currency, time zone, status) + `SportsOrganisationMembership` (per-tenant
  roles), `…Branding`, `…Settings`, `OrganisationPlan`,
  `SportsOrganisationSubscription`, `…Invitation`, `…AuditLog`,
  `…Integration` and `SportsOrganisationSchoolLink`.
- **School route:** every school gets one tenant and one link
  (`signals.py` provisions new schools; migration `edusport/0003` backfilled
  existing ones). Activation uses the **same pair as the Tuition Room
  import**: the school code plus the secret key shown in the School Admin
  sidebar (`School.import_secret`, compared with `hmac.compare_digest` in
  `services.entry_code_matches`). Five failed attempts lock the school for 15
  minutes; every attempt is audited. `SchoolSubscription` and
  `SchoolFeatureAccess.sports` still gate school-linked tenants.
- **Engine link:** `SportTeam`, `Club`, `Match`, `Tournament`, `Certificate`,
  `EquipmentItem`, `Facility` and `CoCurricularEvent` inherit
  `sports.models.OrganisationScoped`, which stamps `organisation` from the
  row's school on save (existing rows were backfilled in
  `module_sports/0006`). `school` remains the source of truth for school
  scoping, so no existing query or permission changed.
- **Entitlements:** `modules.edusport.entitlements` resolves features and
  limits from the tenant's subscription. Views never branch on plan names.
- **Access:** `modules.edusport.access.org_access(*roles, feature=…)` resolves
  the tenant, verifies membership, applies the school gate and plan feature,
  then renders `edusport/denied.html` (403) on refusal.
- **Design tokens:** `modules/edusport/templates/edusport/_tokens.html` owns
  the `--es-*` palette, components and dark-mode values;
  `sports/base_sports.html` aliases its legacy `--sp-*` variables to them.
- **URLs:** `/edusport/` (workspace, activation, settings, members, audit,
  platform console) with namespace `edusport`. Existing
  `/modules/sports/` routes are unchanged.
