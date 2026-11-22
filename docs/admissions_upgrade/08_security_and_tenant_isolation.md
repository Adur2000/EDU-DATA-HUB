# 8. Security and tenant isolation report

## Access control

* Every dashboard view requires login, the `can_manage_students` permission
  (the same grant the student register uses) and a valid school subscription.
* Google Forms connections and admissions settings additionally require an
  administrator role (`admin`, `School Admin`, `ceo`, or superuser).
* Standalone `tuition_only` tenants are refused entry.
* Tenant resolution is always `get_school(request.user)`; every queryset is
  filtered by that school. Detail views use `get_object_or_404(..., school=school)`,
  so another tenant's id returns 404 rather than leaking existence.
* Enrolment writes the student into `application.school` — never a posted id.

## Integration endpoint hardening

* `POST` only (`require_POST` → 405 otherwise), CSRF-exempt by design because it
  is a machine-to-machine endpoint authenticated by HMAC.
* Per-connection secret, verified with `hmac.compare_digest`.
* Timestamp window ±300 s (replay protection), plus response-id uniqueness and
  payload hashing.
* Body limit 256 KiB (413), JSON required (400), connection must be `active`
  (403), unknown connection 404.
* Rate limit 120 deliveries/minute/connection (429), counted from stored
  submissions.
* The school and form are taken from the verified connection, not the payload.
  A mismatching `form_id` is rejected.
* Errors returned to the caller are generic; no secret, stack trace or tenant
  data is included. Full errors are stored server-side for staff.

## Secrets

* 32-byte URL-safe secret per connection.
* Fernet-encrypted at rest with a key derived from `DJANGO_SECRET_KEY`.
* Revealed only in the browser session that created or rotated it (needed for
  the `.gs` download), never rendered on the connection list, never in a URL.
* Rotation invalidates the old secret; disconnection clears it.
* No secret in URLs, query strings, browser JavaScript storage or logs.

## Documents

* Uploaded admission documents go to `admissions/documents/…` under `MEDIA_ROOT`.
* `srms/urls.py` adds `admissions/` to `NEVER_SERVED_PREFIXES`, so `/media/…`
  always returns 404 for these paths, even to a signed-in user.
* The only reader is `module_admissions:document_download`, which checks login,
  permission, subscription and school ownership, then streams the file with
  `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff` and
  `Cache-Control: private, no-store`.
* Upload size limit 10 MiB. Google Drive file ids, when present in a payload,
  are retained in the raw snapshot only; EduData Hub does not fetch or publish
  Drive files.

## Exports and public pages

* CSV reports are filtered by the caller's school and by the chosen filters;
  they exclude restricted medical notes.
* The public landing/application pages expose only published intake information.
* The public status page requires the reference **and** the email or phone on the
  application and returns only the current stage.

## Auditability

`AdmissionApplicationEvent` records creation, every status change, decisions,
offer issue/accept/decline/withdraw/expire, document verification, payment
changes, placement, enrolment, re-enrolment, transfer, withdrawal, completion
and notes, with actor and timestamp. Enrolment also writes a `results.AuditLog`
entry.

## Cross-tenant tests executed

See [10 — Test results](10_test_results.md): another tenant's application is
404 through the detail view; another tenant's document is 404 through the
download view; a Google Form owned by school B creates only school B
applications and remains invisible to school A.
