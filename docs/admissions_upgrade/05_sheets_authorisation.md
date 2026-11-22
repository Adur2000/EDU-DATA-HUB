# 5. Google Sheets API authorisation (position)

The Apps Script bridge already provides everything the admissions workflow
needs: authenticated delivery, form identity, response id, answers and a retry
path. A separate OAuth Sheets integration is therefore **not required and not
enabled** in this release.

For completeness, if a school later needs direct Sheets polling:

* create a Google Cloud project and enable the **Google Sheets API**;
* use least-privilege scopes: `https://www.googleapis.com/auth/spreadsheets.readonly`
  (never full Drive scope);
* authorise once as a Workspace administrator, store the refresh token in a
  server-side secret store (not in the database in plain text, not in browser
  code);
* refresh access tokens server-side and revoke on disconnect;
* treat the sheet as untrusted input and run the same validation and duplicate
  checks used by `services.ingest_submission()`;
* never expose the credential to the browser or to logs.

The `AdmissionFormConnection.integration_method` field already distinguishes
`apps_script` from `sheets_api`. Activation in this release accepts only
`apps_script`; a `sheets_api` connection cannot be marked active because no
OAuth credential flow is configured. See
[12 — Remaining limitations](12_remaining_limitations.md).
