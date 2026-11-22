# 2. Admissions lifecycle design

```
PROSPECTIVE → ENQUIRY → APPLICATION → REVIEW → ASSESSMENT/INTERVIEW → DECISION
      → OFFER → ACCEPTANCE → REGISTRATION → PAYMENT VERIFICATION → ENROLMENT → ONBOARDING
      → (RE-ENROLMENT | TRANSFER | WITHDRAWAL | COMPLETION)
```

## Statuses (single source: `modules/admissions/models.py`)

`enquiry`, `draft`, `submitted`, `received`, `under_review`,
`documents_required`, `assessment_scheduled`, `interview_scheduled`,
`waitlisted`, `approved`, `rejected`, `offer_issued`, `offer_accepted`,
`offer_declined`, `registration_pending`, `payment_pending`,
`payment_verified`, `enrolled`, `withdrawn`, `transferred`, `completed`.

## Transition control

`STATUS_TRANSITIONS` is the only allowed graph and `services.set_status()` is
the only writer of `status`. An invalid move raises `LifecycleError`, which the
dashboard shows as an error message rather than a 500. Every change writes an
`AdmissionApplicationEvent` with the previous status, new status, actor, note
and timestamp.

Examples:

* `submitted → under_review → documents_required → under_review`
* `under_review → assessment_scheduled → approved`
* `approved → offer_issued → offer_accepted → registration_pending → payment_pending → payment_verified → enrolled`
* `approved → enrolled` is allowed for schools that require neither an offer nor
  payment (configurable).
* `enrolled → withdrawn | transferred | completed`; historical records are kept.
* `withdrawn → enrolled` lets a learner return without losing history.

## Configurable requirements

Per school (`AdmissionSettings`) and per requirement (`AdmissionRequirement`):

* require an accepted offer before enrolment;
* require a verified registration payment before enrolment;
* registration fee amount and application reference prefix;
* offer validity in days;
* document requirements per category.

`services.enrolment_blockers()` returns every unmet condition. The dashboard
lists them; enrolment refuses unless an administrator deliberately overrides
(`force`). The override is recorded in the application history.

## Decision integrity

There is no automated rejection. Approval, rejection and waitlisting are
performed by a signed-in user (`decided_by`, `decided_at`) and stored with the
reason. The module contains no AI scoring.
