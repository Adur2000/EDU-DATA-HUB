# EduDataHub — School Management System

## Overview
Multi-tenant Django school management system (results, fees, attendance,
elections, reports). SQLite database, single core app `results` holding all
shared models, with new features added as independent apps under
`modules/<feature>/` — see `docs/ARCHITECTURE.md` for conventions.

## Key facts
- Django project: `srms/`; core app: `results/` (custom `AUTH_USER_MODEL = results.User`)
- Run: workflow "Start application" → `DJANGO_DEBUG=True python manage.py runserver 0.0.0.0:5000`
- First-time setup: install `requirements.txt`, then run `DJANGO_DEBUG=True python manage.py migrate`
- Core schema: `School` (with `code`, mirrored `subscription_plan`/`subscription_expiry`),
  `User` (roles incl. `super_admin`, `parent`), `SchoolClass`, `AcademicYear`, `Term`
- `SchoolSubscription` is the source of truth for subscriptions
- Feature gating: `SchoolFeatureAccess` (per school) + `ModulePermission` (per user)
- Migrations to core must stay additive/non-breaking (nullable or defaulted fields)
- Tuition Room assessments: students sit online at `/tuition/learn/assessments/`
  (one question at a time, auto-marked, pass/fail). Timing lives in
  `results/tuition_exams.py`; rules (duration, extra time, no limit, pass mark)
  are editable at any time by admin or tutor and re-base unfinished sittings.
- Curriculum Intelligence: `/modules/curriculum/` handles curriculum PDF parsing,
  academic weeks, grounded schemes of work, lesson plans, approvals, and DOCX/PDF exports.

## User preferences
(none recorded yet)
