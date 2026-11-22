# 09 — File Storage and Media Security Report

## 1. Storage configuration

- Uploads use Django `FileField`/`ImageField` with `MEDIA_ROOT`/`MEDIA_URL`. In this checkout media is served by the `^media/` URL route because `DEBUG=True`; under `DEBUG=False` that route is not wired, so production media must be served by the platform (WhiteNoise covers static only; media needs object storage or a protected view).
- Upload limits: `FILE_UPLOAD_MAX_MEMORY_SIZE = 5 MB`, `DATA_UPLOAD_MAX_MEMORY_SIZE = 10 MB`, `DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000`.
- Storage credentials are environment-provided; SMS/payment credentials in the database are Fernet-encrypted.

## 2. Findings

| # | Finding | Severity | Status |
|---|---|---|---|
| FS1 | Private documents (staff police clearance, national ID, learner documents, payslips) live under a media path that is publicly served in this checkout while `DEBUG` is on | **HIGH in any deployment that serves `/media/` publicly** | Documented. Production must not route `/media/` publicly and must serve documents through an authenticated, tenant-scoped view or short-lived signed URLs |
| FS2 | No single shared upload validator for content type/extension across all upload fields (some forms validate, many rely on the model field) | MEDIUM | Recommend a shared validator (extension + MIME sniff + size) and Pillow re-encoding for images |
| FS3 | Stored filenames preserve the original name (Django sanitises traversal, not naming) | LOW | Use `upload_to` callables with generated names for sensitive documents |
| FS4 | No evidence of malware scanning on uploads | MEDIUM | Add a scan step before files become downloadable |
| FS5 | Payslips and receipts are generated per request rather than stored | LOW (positive) | No orphan files, but re-rendered each time |
| FS6 | No cleanup job for replaced profile photos or superseded documents | LOW | Add a periodic orphan-media report |

## 3. Verified in code

- Teacher material downloads go through an authenticated view (`teacher_material_download`), not a raw media path.
- Attendance and results exports are generated in memory (`BytesIO`/`HttpResponse`), never written to a shared directory.
- No custom `FileSystemStorage` with unsafe path joining was found; Django rejects `..` traversal in upload names.

## 4. Not verified

- No cross-tenant file-download test (no fixtures prepared).
- No production media backend inspected (no bucket credentials or console access): public/private ACLs, signed-URL expiry and object permissions remain **unverified**.
- No malicious-file upload test executed.

## 5. Required before launch

1. Confirm the production `/media/` path is **not** publicly routable; if it is, treat existing sensitive documents as potentially exposed.
2. Move sensitive documents to private object storage with short-lived signed URLs, or proxy downloads through a view that checks `school` ownership.
3. Add shared validators and a malware scan.
4. Document a retention/cleanup policy for replaced documents and photos.
