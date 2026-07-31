# EduDataHub — School Management System

## Overview
Multi-tenant Django school management system (results, fees, attendance,
elections, reports). SQLite database, single core app `results` holding all
shared models, with new features added as independent apps under
`modules/<feature>/` — see `docs/ARCHITECTURE.md` for conventions.

## Key facts
- Django project: `srms/`; core app: `results/` (custom `AUTH_USER_MODEL = results.User`)
- Run: workflow "Start application" → `python manage.py runserver 0.0.0.0:5000`
- Core schema: `School` (with `code`, mirrored `subscription_plan`/`subscription_expiry`),
  `User` (roles incl. `super_admin`, `parent`), `SchoolClass`, `AcademicYear`, `Term`
- `SchoolSubscription` is the source of truth for subscriptions
- Feature gating: `SchoolFeatureAccess` (per school) + `ModulePermission` (per user)
- Migrations to core must stay additive/non-breaking (nullable or defaulted fields)

## User preferences
(none recorded yet)
