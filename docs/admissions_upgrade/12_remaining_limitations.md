# 12. Remaining limitations

These are known, deliberate gaps in this release. None of them break existing
behaviour.

1. **Live Google round-trip not executed here.** The Apps Script template and
   endpoint are implemented and tested with locally signed requests, but this
   environment has no Google account, Workspace tenant or browser session, so no
   real form submission was delivered from Google to the app. The first school
   to connect a form should send one test response and use **Test connection**.
2. **Google Sheets OAuth alternative is not implemented.** Only the Apps Script
   method can be activated. See [05](05_sheets_authorisation.md).
3. **Google Drive file uploads are not imported.** Form answers are ingested;
   Drive file ids/URLs remain in the restricted raw snapshot but files are not
   downloaded, scanned, copied into private storage or served. Schools should
   collect admissions documents through the EduData Hub upload control (or their
   existing process) until a Drive import with scanning is built.
4. **No malware/virus scanning.** Uploads are size/type-agnostic at the storage
   layer and served as attachments with `nosniff`; a scanning service is not
   configured in this deployment.
5. **No payment gateway.** "Verified" means a staff member confirmed the
   payment and recorded a reference; there is no automated mobile-money, card or
   bank reconciliation. The ledger is only written at enrolment for a verified
   registration fee.
6. **Email delivery depends on deployment configuration.** Offer email uses
   Django's configured mail backend; with the default console backend nothing
   leaves the server, and the UI says the letter could not be sent. No SMS
   notification is sent.
7. **Rate limiting is per connection, per database.** It is not distributed and
   does not limit by IP globally; the platform proxy remains the first line of
   defence.
8. **No background scheduler.** There is no cron/task queue for sheet polling,
   offer-expiry emails or reminders; offer expiry is applied lazily when the
   application is opened, and offers are expired on view.
9. **Re-enrolment is recorded, not automated.** The module stores the
   re-enrolment year and timestamp; it does not roll students into new classes or
   generate next year's invoices.
10. **Offer letters are HTML with browser print-to-PDF.** They carry school
    branding and a signature block, but are not generated server-side as PDFs.
11. **Safeguarding fields beyond `medical_notes`.** The raw snapshot is stored
    whole and restricted to staff who can open the application; there is no
    separate safeguarding role or field-level audit beyond the application
    history.
12. **Production database verification.** Tests ran on SQLite. PostgreSQL was
    not available here, so engine-specific behaviour (for example the partial
    unique constraint on `google_response_id`) is verified by Django's schema
    editor and the SQLite run only.
