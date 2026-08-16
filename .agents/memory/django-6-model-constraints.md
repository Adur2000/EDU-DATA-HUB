---
name: Django 6 model constraints
description: Django 6 requires the condition keyword for CheckConstraint declarations.
---

Django 6 uses `condition=` rather than the older `check=` keyword when declaring `CheckConstraint` objects.

**Why:** Using the older keyword causes app startup to fail while models are imported.

**How to apply:** Use `models.CheckConstraint(condition=models.Q(...), name="...")` in new model definitions and migrations.