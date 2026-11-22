# 6. Field mapping guide

Google Form question titles differ per school. The connection page lists the
question titles seen in recent submissions and suggests a target using
`services.suggest_field()` (normalised aliases such as "child's full name",
"learner name", "applying for class", "parent phone"). Suggestions are only
suggestions: a member of staff confirms each one and saves.

## Targets

| Google Form question (typical) | Application field |
|---|---|
| Child's full name | `full_name` |
| First name / Surname | `first_name`, `last_name` (combined when no full name) |
| Date of birth | `date_of_birth` |
| Gender | `gender` |
| Parent's name | `parent_name` |
| Relationship | `parent_relationship` |
| Parent email | `parent_email` |
| Parent phone | `parent_phone` |
| Address | `address` |
| Previous school | `previous_school` |
| Applying for class | `requested_class` (resolved to a school `SchoolClass`) |
| Stream | `requested_stream` (resolved to a school `Stream`) |
| Academic year | `academic_year` (resolved to a school `AcademicYear`) |
| Day / boarding | `student_type` |
| Application category | `category` |
| Additional comments | `notes` |
| Medical information | `medical_notes` — **restricted** |

Questions left unmapped are not discarded: the full answer set is stored in
`AdmissionApplication.submitted_answers` for authorised review.

## Validation and coercion

* Dates accept ISO, `dd/mm/yyyy`, `dd-mm-yyyy`, `dd.mm.yyyy`, `yyyy/mm/dd`
  and month-name formats.
* Gender accepts male/female/boy/girl/M/F.
* Day/boarding recognises "boarding", "weekly", "day".
* Class/stream resolve case-insensitively, then by leading text, then by the
  numeric part ("Grade 4" matches "Grade 4 East").
* Email must contain `@`.
* Required fields come from `DEFAULT_REQUIRED_FIELDS` (`full_name`) plus any
  mapping marked required. Missing/invalid values reject the submission with
  `422` and a readable error; nothing is half-created.

## Restricted information

`medical_notes` (and any safeguarding answer stored in the raw snapshot) stays
on the application:

* it is never written to `Student` at enrolment;
* it is shown only on the application workspace, marked "restricted";
* it is excluded from reports and the CSV export.
