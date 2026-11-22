# 1. Existing Admissions architecture (as found)

## What "Admissions" meant before this upgrade

There was **no separate admissions application model**. The School Admin
sidebar's *Admissions* entry opened the **student register**
(`results.views.student_list`) and new learners were created directly with
`results.views.add_student`. An "application" was therefore a student row the
moment it was typed in — there was no enquiry, review, offer or acceptance
stage.

Reusable pieces found and kept:

| Concern | Existing implementation | Reused by the upgrade |
|---|---|---|
| Student record | `results.Student` (`name`, `student_id`, `gender`, `date_of_birth`, `student_class`, `parent_name`, `parent_phone`, `father_email`, `student_type`, `photo`, `user`) | Enrolment creates/locates exactly this row |
| Admission number | `results.student_ids.generate_student_id()` (school-configurable blocks, atomic) | Called unchanged at enrolment |
| Classes / streams / years | `results.SchoolClass`, `results.Stream`, `results.AcademicYear` | Target class, stream and year references |
| Portal accounts | `results.portal.provision_student_account()` / `provision_parent_account()` | Called at enrolment, failures recorded but never block |
| Finance | `results.Invoice`, `results.Fee` (Fee.save() writes the ledger) | Registration fee invoice/payment created only for a verified payment |
| Audit | `results.AuditLog` | Enrolment writes an audit entry |
| Permission gate | `results.views.require_perm("can_manage_students")` | Every dashboard view |
| Subscription gate | `results.decorators.subscription_required` | Every dashboard view |
| Tenant resolution | `results.utils.school.get_school` | Every view |
| Theme | `body.school-theme` + `results/static/css/school_theme.css` tokens (`--sa-*`) | All Admissions pages |
| Documents | `results.media_access` deny-by-default media serving | Admission documents are even stricter: never served from `/media/` |
| Offers (donor) | `results.offers` (donation offers) | Not touched — unrelated domain |

## Constraints honoured

* No second student model and no second admission-number generator.
* No second payment/ledger engine: registration money goes through the
  existing `Invoice`/`Fee` models, and only after a payment is verified.
* No change to `add_student`, `student_list`, the Student model schema or the
  existing fee workflow.
* All new tables are additive, in one initial migration for the new app.
* One sidebar entry only: *Admissions* → student register. The
  **Admissions Centre** is a tab inside that page, alongside the register
  tab, so the two share a header, live pipeline counts and cross-links
  instead of competing as separate sidebar destinations.
