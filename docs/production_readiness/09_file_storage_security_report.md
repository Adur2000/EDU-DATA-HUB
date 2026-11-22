# 09 — File Storage and Media Security Report

## 1. Serving model

Media is **not** served by a blanket static handler. `/media/<path>` is routed to `srms.urls.protected_media`, which applies, in order:

1. Refuse revision materials and onboarding signed copies outright (404) — only capability-checked views may stream them.
2. Refuse everything when media serving is disabled.
3. For public prefixes, serve anonymously.
4. For everything else, require an authenticated session.
5. **New:** require that the file belongs to the caller's school for sensitive prefixes (404 otherwise, including orphaned files).

Uploads live on `FileSystemStorage` under `MEDIA_ROOT` (a Railway volume in production until object storage is adopted).

## 2. Prefix policy

| Prefix | Sensitivity | Serving policy after this audit | Owning model |
|---|---|---|---|
| `website_media/`, `branding/`, `branding/logos/`, `branding/favicons/`, `school_logos/`, `email_branding/`, `transport/qr/` | Public | Anonymous | — |
| `student_photos/` | Personal (child) | Session + same school | `Student.photo` |
| `teacher_photos/` | Personal | Session + same school | `Teacher.photo` |
| `staff_photos/` | Personal | Session + same school | `StaffRecord.photo` |
| `staff_documents/` (police clearance, national ID) | High | Session + same school; orphan denied | `StaffRecord.police_clearance`, `.national_id_file` |
| `payslips/` | High (financial) | Session + same school; orphan denied | `PayrollRecord.payslip_pdf` |
| `revision_materials/` | Licensed content | **Never direct** | dedicated view only |
| `onboarding/signed/` | Contract | **Never direct** | dedicated view only |
| `profile_pics/`, `profile_images/` | Low/medium | Session only | `User.image` / profile model |
| `transport/docs/`, `transport/incidents/`, `transport/drivers/` | Medium | Session only | transport models |
| `communication/attachments/`, `news_attachments/`, `email_attachments/` | Medium | Session only | module models |
| `learning_materials/`, `library/ebooks/`, `library/covers/`, `curriculum/*` | Licensed/medium | Session or dedicated view | module models |
| `payslips/`, `offer_banners/`, `news_images/`, `alumni/*`, `sports/*` | Mixed | Session/public per model | module models |

## 3. Controls verified

- Path traversal: `django.views.static.serve` normalises and rejects `..`; the URL regex captures the rest of the path, and Django's safe-join prevents escaping `MEDIA_ROOT`.
- Filename handling: Django storage appends a suffix on collision; no user-controlled path is used directly for `MEDIA_ROOT` joins outside storage.
- Upload size limits: 5 MB in-memory threshold, 10 MB POST ceiling, 80 MB curriculum PDF ceiling.
- Cross-tenant access: fixed for the five highest-risk prefixes and covered by tests.
- Public allow-list is explicit and short; everything else defaults to authenticated.

## 4. Open risks

| ID | Risk | Severity | Recommendation |
|---|---|---|---|
| FS-01 | `profile_pics/`, `profile_images/`, transport documents and message attachments are session-gated only | MEDIUM | Extend `results/media_access.py` ownership map |
| FS-02 | No malware/content scanning on uploads | MEDIUM | Scan PDFs/images asynchronously (ClamAV or provider API) before making them available |
| FS-03 | Content-type is inferred from filename by the static server; an uploaded HTML/SVG could be rendered inline | MEDIUM | Force `Content-Disposition: attachment` for documents, or serve through a view that sets `X-Content-Type-Options` and a safe type |
| FS-04 | Local volume is not application-encrypted; confidentiality depends on Railway disk encryption | MEDIUM | Move to object storage with SSE and short-lived signed URLs |
| FS-05 | No retention/deletion job for orphaned uploads | LOW | Pair with the data-retention policy (doc 08) |
| FS-06 | Predictable file names can aid enumeration if a path leaks | LOW | Already mitigated by tenant checks; consider random prefixes |

## 5. Tests

`results/tests_media_security.py` and `results/tests_production_hardening.py`:

- anonymous sensitive upload → 404
- owning-school user → 200
- other-school user → 404
- orphaned sensitive upload → 404
- Control Tower user → 200
- public logo → 200 anonymously
- revision material and onboarding contract → 404 even when signed in

All 16 tests pass.

## 6. Not verified

- No object-storage configuration was tested (none configured).
- No malware scanner integration exists to test.
- No real customer files were accessed; fixtures were synthetic.
