# 7. Submission synchronisation guide

## Every delivery is recorded

`AdmissionSubmission` stores the raw payload, its SHA-256 hash, the Google
response id, signature fingerprint, source IP, attempt count and the outcome:
`processed`, `reconciled`, `duplicate`, `failed`, `ignored`.

## Duplicate prevention

1. **Same response id** for the same connection → the existing submission's
   attempt count is incremented and `duplicate` is returned. A unique
   constraint enforces this at database level (blank response ids are exempt).
2. **Identical payload already processed** → recorded as `duplicate` pointing
   at the original application; no new application.
3. **Same applicant again with a new response id** (for example Google
   resubmits after an edit) → safe reconciliation: name (plus date of birth or
   parent email) matches an existing Google Forms application for the same
   school. Contact/placement fields are updated, the previous values and the
   changed fields are written to an `AdmissionApplicationEvent(meta=…)`, and the
   submission is marked `reconciled`.
4. **Locked applications are never overwritten.** Once an application has moved
   past review (approved, rejected, offered, enrolled, withdrawn…), a repeat
   submission is rejected as an error for staff to handle manually.

## Failure and retry

* Missing required field, unmatched class or invalid date → `422`, submission
  `failed`, connection status `error` with `last_error` visible in the UI.
* Staff fix the mapping, re-activate the connection if needed, and press
  **Retry** on the failed submission. Retry re-runs mapping/validation and
  creates the application without the sender resending anything.
* Manual synchronisation = retry, plus the form can simply be resubmitted.

## Health and visibility

The connection page shows status, secret hint, last sync, last successful
submission, last error, last self-test, submission history and per-submission
errors. `Test connection` checks the form id, secret, mappings and performs a
signature round-trip through `verify_webhook()`; it does not create test data.

## Exported application reference

The Google Form itself is not modified. After the response arrives the school
can quote the generated EduData Hub reference (for example in the confirmation
email or by phone). Applicants can also look the reference up on the public
status page with the email/phone they applied with.
