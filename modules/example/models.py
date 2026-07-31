"""
Example module models.

Convention: module models NEVER redefine core entities. They import and
FK to core models from the `results` app:

    from results.models import (
        School, User, SchoolClass, Student, AcademicYear, Term,
    )

Every module table that stores per-school data MUST have a `school` FK
so multi-tenancy is preserved. Use `AcademicYear`/`Term` FKs instead of
loose integer/char year/term fields.

This example app intentionally defines no tables yet — it exists to
demonstrate the scaffold. See docs/ARCHITECTURE.md.
"""
