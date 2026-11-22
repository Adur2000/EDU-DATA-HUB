# Admissions & Enrolment Management Upgrade

This folder documents the upgrade of EduData Hub's Admissions area into a full
Admissions & Enrolment Management Centre with Google Forms integration.

The upgrade is **additive**. It does not replace `results.Student`, the fee and
invoice engine, the parent/student portals or the existing student registration
flow. An approved application becomes an ordinary `results.Student`, which is
what every other module already consumes.

| Document | Contents |
|---|---|
| [01 — Existing architecture](01_existing_architecture.md) | What existed before the upgrade and what was reused |
| [02 — Lifecycle design](02_lifecycle_design.md) | Statuses, transitions, guards |
| [03 — Google Forms integration](03_google_forms_integration.md) | Endpoint, signing, connections, mapping |
| [04 — Apps Script installation](04_apps_script_installation.md) | One-time setup per form |
| [05 — Sheets authorisation](05_sheets_authorisation.md) | Position on the Sheets API alternative |
| [06 — Field mapping](06_field_mapping.md) | Targets, suggestions, validation, restricted fields |
| [07 — Submission synchronisation](07_submission_synchronisation.md) | Duplicates, retries, reconciliation, health |
| [08 — Security and tenant isolation](08_security_and_tenant_isolation.md) | Auth, secrets, documents, tenancy |
| [09 — Database migration notes](09_database_migration.md) | New tables, additive migration, rollback |
| [10 — Test results](10_test_results.md) | What ran, what passed, what did not |
| [11 — Implemented changes](11_implemented_changes.md) | File-by-file change list |
| [12 — Remaining limitations](12_remaining_limitations.md) | Honest list of what is not done |

Module location: `modules/admissions/` (app label `module_admissions`).
Dashboard URL: `/admissions/`. Public application pages: `/apply/<school code>/`.
