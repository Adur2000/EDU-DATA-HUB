# 12 — Implemented Corrections

All changes are small, reviewable and covered by tests. No schema migration was required. No existing feature, model, URL name, role or business calculation was removed.

## C1 — Tenant ownership for sensitive media (CRITICAL)

| Item | Detail |
|---|---|
| Files | `results/media_access.py` (new), `srms/urls.py` |
| Why | A valid session was sufficient to read another school's identity documents, payslips and photographs under `/media/` |
| Change | `OWNED_PREFIXES` maps `student_photos/`, `teacher_photos/`, `staff_photos/`, `staff_documents/`, `payslips/` to owning models. `protected_media` now resolves the owning school and returns 404 unless the caller belongs to it. Orphaned files are denied. Control Tower accounts keep access. |
| Behaviour preserved | Public allow-list, session requirement, revision-material and onboarding blocks unchanged; same-tenant users still load their files |
| Tests | `MediaTenantOwnershipTests` (5) + rewritten `results/tests_media_security.py` (6) |
| Result | 11 tests pass |
| Rollback | Revert the two files; no data change |

## C2 — Login brute-force throttling (MEDIUM)

| Item | Detail |
|---|---|
| Files | `results/login_throttle.py` (new), `results/views.py` |
| Why | Unlimited password attempts allowed online guessing and forced a full Argon2 hash per request |
| Change | Cache-backed counters: 8 failures per IP+username and 40 per IP within 15 minutes. Checked **before** authentication; success clears both counters; 429 page uses a generic message that does not reveal account existence. |
| Behaviour preserved | Normal sign-in, role redirects, audit logging, password-less-account hint all unchanged |
| Tests | `LoginThrottleTests`: lockout, separate IP unaffected, success resets |
| Result | 3 tests pass |
| Rollback | Remove the import/calls and the module |
| Operational note | With multiple gunicorn workers, configure `REDIS_URL` so the limit is global |

## C3 — CSRF enforced on timetable moves (HIGH)

| Item | Detail |
|---|---|
| File | `results/views.py::move_timetable` |
| Why | `@csrf_exempt` on a state-changing endpoint allowed cross-site lesson moves by a signed-in admin |
| Change | Removed `@csrf_exempt`; added `@require_POST`. Repository-wide search found no template or JS caller relying on the exemption. |
| Behaviour preserved | Same tenant checks, conflict detection and JSON response |
| Tests | `TimetableCsrfTests`: tokenless POST → 403, GET → 405 |
| Result | 2 tests pass |
| Rollback | Restore the decorator |

## C4 — Removed duplicated auth block (LOW)

| Item | Detail |
|---|---|
| File | `results/views.py` |
| Why | `performance_level`, `login_view` and `logout_view` were defined twice; Python silently used the second copy, so edits could land in dead code |
| Change | Deleted the repeated 102-line block after the Teachers section. Diff contained only these three duplicate definitions; `register_view`, `student_list`, `add_student` and all other functions were verified intact. |
| Tests | Module imports; single definition of each name confirmed; full suite regression |
| Rollback | `git revert` |

## C5 — Missing production dependency (HIGH)

| Item | Detail |
|---|---|
| File | `requirements.txt` |
| Why | `cryptography` was imported by SMS/billing secret encryption but absent from the file Railway installs, producing 42 errors and breaking credential handling in production |
| Change | Added `cryptography>=49.0.0` (matching `pyproject.toml`) |
| Tests | Installed 50.0.2; `modules.sms`, `modules.email`, `modules.billing`, `modules.payments` → 145 tests OK |
| Rollback | Remove the line (not recommended) |

## C6 — Regression coverage added

| File | Content |
|---|---|
| `results/tests_production_hardening.py` | 10 tests: media ownership (5), login throttle (3), timetable CSRF (2) |
| `results/tests_media_security.py` | Updated to assert ownership, not merely authentication (6 tests) |

## Files touched

```
requirements.txt
srms/urls.py
results/views.py
results/media_access.py          (new)
results/login_throttle.py        (new)
results/tests_production_hardening.py (new)
results/tests_media_security.py  (updated)
docs/production_readiness/*      (new documentation)
```

## What was deliberately not changed

- No database schema, model field, URL name or business rule.
- No payment, payroll or fee calculation.
- No template visual redesign.
- No caching layer added (tenant-safety and invalidation need staging evidence).
- The five pre-existing failing tests were not “fixed” by weakening assertions.
