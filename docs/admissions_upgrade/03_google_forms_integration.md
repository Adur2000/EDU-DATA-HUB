# 3. Google Forms integration architecture

Schools keep their existing Google Form. EduData Hub does not rebuild it.

```
Google Form
   │  (form-submit trigger, installable)
   ▼
Linked Google Sheets response spreadsheet
   │  Apps Script: JSON + HMAC-SHA256(timestamp + "." + body)
   ▼
POST /admissions/integrations/google-forms/<connection id>/
   │  verify signature + timestamp + size + rate + status
   ▼
AdmissionSubmission (raw payload, hash, outcome)
   │  apply field mappings, validate required fields
   ▼
AdmissionApplication (school = connection.school, source = google_forms)
```

## Why Apps Script

Google Forms cannot post an arbitrary webhook by itself. The installable
form-submit trigger in Apps Script (bound to the response spreadsheet, or to
the form) is the supported bridge. No third-party relay is involved.

## Connection record (`AdmissionFormConnection`)

Holds the form name and URL, parsed form id, category, academic year, target
class/stream, optional intake, response spreadsheet id/URL, method, status
(`draft`, `active`, `paused`, `error`, `disconnected`), encrypted signing
secret + hint, required fields, last sync/success/error/test timestamps and the
last error text.

A pasted URL never activates a connection: `draft` is the initial state, and
activation requires at least one field mapping (a name mapping is mandatory).

## Endpoint contract

Request headers:

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-EduData-Timestamp` | Unix seconds |
| `X-EduData-Signature` | lowercase hex `HMAC-SHA256(secret, "<timestamp>.<raw body>")` |

Body:

```json
{
  "form_id": "1FAIpQLS…",
  "response_id": "2_ABaOnu…",
  "submitted_at": "2026-11-22T09:00:00Z",
  "answers": { "Child's full name": "Amina Wanjiru", "…": "…" }
}
```

Responses:

| Code | Meaning |
|---|---|
| 200 | processed / reconciled / duplicate (safe to retry) |
| 400 | malformed JSON, no answers, form mismatch |
| 401 | missing/invalid signature or timestamp outside the 5-minute window |
| 403 | connection not active, no secret, wrong tenant |
| 404 | unknown connection id |
| 413 | body over 256 KiB |
| 422 | validation failed (missing required field, unmatched class); stored for retry |
| 429 | more than 120 deliveries per minute for this connection |

## Tenant binding

The school is taken from the connection row, never from the payload. A
`school_id`/`form_id` in the body is ignored for tenancy; a mismatching
`form_id` is rejected. A connection belonging to school A writes only into
school A, and school B's administrators cannot read or manage it.

## Secrets

A 32-byte URL-safe secret is generated per connection, encrypted at rest with
Fernet (key derived from `DJANGO_SECRET_KEY` via SHA-256). It is shown only in
the browser session that created or rotated it, until the Apps Script is
downloaded; it is never stored in plain text, listed on the connection table or
placed in a URL. Rotation immediately invalidates the previous secret and
returns the connection to `draft`. Disconnecting revokes the secret.
