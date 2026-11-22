# 11. Implemented changes

## New app: `modules/admissions/`

| File | Purpose |
|---|---|
| `models.py` | 11 additive models, statuses, transition map |
| `services.py` | lifecycle, Google Forms verification/ingestion, mapping, enrolment, analytics |
| `views.py` | 18 dashboard sections, application workspace, connection management, signed endpoint, public pages |
| `urls.py` | `/admissions/…` namespace `module_admissions` |
| `public_urls.py` | `/apply/<school code>/…` namespace `admissions_public` |
| `admin.py` | Django admin registrations (secret field excluded) |
| `apps.py` | `AdmissionsConfig` (label `module_admissions`) |
| `migrations/0001_initial.py` | additive schema |
| `tests.py` | 34 tests |
| `templates/admissions/*.html` | 12 templates, all in the school theme |

## Admissions Centre sections

Overview · Enquiries · Online Applications · Google Forms · Application Review
· Documents Verification · Assessments & Interviews · Admission Decisions ·
Admission Offers · Registration · Payments · Enrolment · Student Onboarding ·
Re-enrolment · Transfers & Withdrawals · Graduated & Completed · Reports ·
Settings.

All are reachable from the Admissions Centre sub-navigation, use
`body.school-theme` and the `--sa-*` tokens from `school_theme.css`, so cards,
buttons, tables and dark mode match the School Admin dashboards.

## Google Forms

* Connection wizard (form URL parsing, category/year/class/stream/intake).
* One-time secret display, encrypted storage, rotation, revocation.
* Apps Script generator with copy and `.gs` download.
* Test connection (config + HMAC round-trip).
* Activate / pause / disconnect, last sync/success/error, submission history.
* Field mapping editor with alias suggestions and required flags.
* Server endpoint with HMAC + timestamp + size + rate + status + tenant checks.
* Duplicate detection, reconciliation with preserved prior values, manual retry.

## Public applicant experience

`/apply/<school code>/` landing page (branding, intakes, deadlines, classes,
method, instructions, contact, privacy), native application form, success page
with the application reference, and a status lookup requiring reference +
contact. Google Forms intakes link out to the existing form.

## Existing code touched

| File | Change |
|---|---|
| `srms/settings.py` | added `modules.admissions.apps.AdmissionsConfig` and the `admissions_surface` context processor |
| `srms/urls.py` | mounted `/admissions/` and `/apply/`; `admissions/` added to `NEVER_SERVED_PREFIXES` |
| `results/templates/results/school_admin_dashboard.html` | **no new sidebar entry** — the single *Admissions* entry is unchanged |
| `results/templates/results/student_list.html` | the Admissions page now has a two-tab header (Student register / Admissions Centre) and a live pipeline strip linking into the Centre |
| `results/templates/results/_admissions_surface_tabs.html` | new shared tab partial used by both tabs of the surface |
| `modules/admissions/context.py` | new context processor that gives both tabs the same register/pipeline counts |

## One Admissions surface, two tabs

The school admin sidebar keeps exactly one *Admissions* entry
(`student_list`). That page and the Admissions Centre are now two tabs of the
same surface:

| Tab | URL | Shows |
|---|---|---|
| Student register | `/school-admin/students/` | enrolled learners, fee position, academic standing, add/edit/delete |
| Admissions Centre | `/admissions/` | the 18 enquiry→enrolment sections and Google Forms |

`modules.admissions.context.admissions_surface` supplies both tabs with the
same numbers (registered learners, live applications, awaiting review,
missing documents, assessments pending, offers issued, ready to enrol) using
the same `services.dashboard_stats` the Centre uses. The register page renders
a pipeline strip whose chips deep-link into Applications, Review, Documents,
Assessments, Offers and Enrolment; every Centre page links back to the
register from the shared tab strip and the sub-navigation. Values render only
for the two tabs of this surface, so no other page pays for the queries.

No model in `results/` was modified. No view, URL or template of the existing
student registration flow was changed.

## Financial reuse

Enrolment creates an `Invoice` (`ADM-<school>-<reference>`, registration fee in
`other_fees`) for the new student and, **only** when `payment_status` is
`verified`, a `Fee` payment that posts to the existing ledger. Tuition and
platform subscriptions are untouched. Schools that do not require payment
before enrolment never create these rows.
