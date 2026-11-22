# 9. Database migration notes

## Migration

`modules/admissions/migrations/0001_initial.py` — new app `module_admissions`
(label), all tables additive. No existing column, constraint or table is
altered.

Tables created:

* `module_admissions_admissionapplication`
* `module_admissions_admissionapplicationevent`
* `module_admissions_admissionassessment`
* `module_admissions_admissiondocument`
* `module_admissions_admissionfieldmapping`
* `module_admissions_admissionformconnection`
* `module_admissions_admissionintake`
* `module_admissions_admissionoffer`
* `module_admissions_admissionrequirement`
* `module_admissions_admissionsettings`
* `module_admissions_admissionsubmission`

Foreign keys point at existing tables (`results.school`, `results.student`,
`results.invoice`, `results.schoolclass`, `results.stream`,
`results.academicyear`, `settings.AUTH_USER_MODEL`). Deletion behaviour is
`SET_NULL` for historical references (student, invoice, class, year) and
`CASCADE` only for rows that belong to an application.

Constraints/indexes:

* unique `(school, reference)` on applications;
* unique `(school, name, academic_year)` on intakes;
* unique `(connection, question_title)` on mappings;
* unique `(connection, google_response_id)` when the response id is not blank;
* indexes on `(school, status)` and `(school, source)`.

## Applying

```
python manage.py migrate module_admissions
```

Safe on a live database: it only creates tables. Rollback (destructive, only if
the upgrade itself is being removed):

```
python manage.py migrate module_admissions zero
```

That drops only the new tables. Existing students, invoices, fees and
applications-turned-students are unaffected (enrolled students live in
`results_student`).

## Deployment checklist

1. Deploy code.
2. Run `migrate` (Railway release command / manual).
3. No environment variables are required beyond the existing
   `DJANGO_SECRET_KEY` (used to derive the secret-encryption key).
4. No settings change is required; `AdmissionsConfig` was added to
   `INSTALLED_APPS` and the URLs to `srms/urls.py`.
5. If `DJANGO_SECRET_KEY` is ever rotated, existing connection secrets can no
   longer be decrypted: rotate each connection's secret and re-paste the Apps
   Script.
