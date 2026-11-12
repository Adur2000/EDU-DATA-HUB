"""Seed real, codebase-accurate draft documentation for every module.

Phase 0 of the documentation system: every article below documents features
that actually exist in this repository (verified against results/, modules/,
and the templates). Articles are created with status="draft" and
visible_to_schools=False so the Control Tower can review, edit and publish
them. Re-running is idempotent: existing articles are updated only if their
content changed on disk (seed wins) and untouched in the DB.
"""
from django.core.management.base import BaseCommand

from modules.documentation.models import DocumentationArticle, DocumentationVersion

DOCS = [
# =====================================================================
{
"module": "getting_started", "order": 1, "title": "Getting Started with EduData Hub",
"content": """# Getting Started with EduData Hub

## Overview
EduData Hub is a multi-tenant school management platform. Every school is an isolated tenant: its students, staff, fees, results and documents are visible only to its own users. The platform is administered centrally by the **Control Tower** (Super Admin/CEO) and day-to-day by each **School Admin**.

## Who Can Use It
- **Control Tower (CEO / Super Admin)**: manages schools, plans, modules, grading templates and platform-wide content.
- **School Admin**: full access to their school's modules.
- **Teachers, Bursars, and other staff**: access only the modules their permissions allow.
- **Parents & Students**: portals for fees, results and communication.

## Key Features
- Single sign-on at `/login/` with role-based dashboards.
- One dashboard per role: School Admin, Teacher, Student, Parent, Control Tower.
- Sidebar navigation that adapts to your permissions.
- All modules integrated: Admissions, Academics, Finance, Communication, and more.
- **School code & secret key** chip sits directly under the logo in the School Admin sidebar — click it to copy both. Tuition Room import and cross-school lookups need them.
- **Works on every screen**: dashboards, tables, tab bars and KPI tiles are responsive; on a phone the navigation and module tabs wrap instead of hiding features behind a sideways scroll.

## Step-by-Step Guide
1. **Log in** at `/login/` with the credentials issued by your administrator.
2. You land on the dashboard for your role.
3. Use the **sidebar** to move between modules (e.g. Academic Hub, Teachers and Staff, Finance).
4. School Admins manage staff permissions under **Teachers and Staff → permissions**.

## Common Tasks
- **Find your school's ID/code**: shown in Settings and on dashboards.
- **Reset a password**: contact your School Admin or the Control Tower.

## FAQ
**Q: Who can see our school's data?** A: Only users linked to your school. Cross-school access is blocked at every query level (verified in automated tests).
**Q: What happens if our subscription expires?** A: Module access is suspended until renewal; no data is deleted.
**Q: How do I get a new module enabled?** A: The CEO enables modules per school from the Control Tower's School Governance matrix.

## Troubleshooting
- **Blank page after login**: your account may lack a linked school — contact the Control Tower.
- **Permission denied messages**: your role has not been granted that module; ask your School Admin.

## Related Modules
[Settings](/documentation/module/settings/) · [Control Tower](/documentation/module/control_tower/) · [Reports](/documentation/module/reports/)
""",
},
{
"module": "control_tower", "order": 1, "title": "Control Tower: Platform Administration",
"content": """# Control Tower: Platform Administration

## Overview
The Control Tower is the Super Admin's command centre. It governs every school on the platform: subscriptions, module access, plans, global grading templates, curriculum publishing, communication reporting and system settings.

## Who Can Use It
- CEO / Super Admin only (`role = ceo` or `super_admin`, or superuser).

## Key Features
- **CEO Dashboard**: platform-wide KPIs and quick links to every module.
- **School Governance** (`/ceo/schools/`): per-school module matrix, suspension, forced logout.
- **Tuition Management** (`/ceo/tuition/`): the tuition product console — live customer metrics (customers, active/trial/expired/suspended entitlements, renewals ≤ 30 days, students/tutors), a searchable customer table (type, status, plan, renewal window), and per-customer pages where the platform owner activates, suspends, trials or expires the Tuition Management entitlement, edits plan/dates, toggles the module flag and reviews the audited history. Suspend/disable require a reason; every change is written to the audit log with before/after state.
- **System Settings** (`/settings/`): subscription plans catalog, plan assignment, global rules (currency, academic year, access control).
- **Curriculum Centre** (`/modules/curriculum/control-centre/`): curriculum library, versions, documents, textbooks, calendars, AI review queue, adoption analytics.
- **Communication Report** (`/modules/communication/report/`): per-school SMS/email/in-app breakdown with filters, pagination, CSV/PDF export.
- **News Centre** (`/modules/communication/news/`): the editorial desk behind the Education News Centre — write original stories, paste or source external articles, file official notices, manage categories and granting editor rights, then publish, schedule, unpublish, archive and restore. Published stories are read by School Admins and teachers at `/modules/communication/news/read/`; drafts and scheduled stories 404 on a guessed link, and every body is sanitised server-side before it is stored.
- **Add User** (`/ceo/users/add/`): two tabs — provision a **school** account, or onboard a **tuition-only client** in a single submission (standalone tenant, admin account and tuition entitlement). Both pick their plan from the **same central plan catalogue** used everywhere in System Settings, so adding a tuition tier once makes it available everywhere.
- **Tuition console** (`/ceo/tuition/`): the **Recent tuition activity** card is expandable and paginated at **15 events per page** so it never dominates the page, alongside the customer table and entitlement controls.
- **Executive Reporting** (`/ceo-report/`): the decision pack now includes a **Tuition Management section** — entitlement state breakdown, renewals ordered by urgency and a customer book with plan, students, tutors, sessions and fees recorded.
- **Documentation Manager** (`/documentation/manager/`): draft, edit, version and publish the help articles schools read.
- **Activity Log** (`/activity-log/`): audit trail of important actions.

## Step-by-Step Guide
1. Log in as the CEO account — you land on the Control Tower dashboard.
2. **Enable modules for a school**: School Governance → pick the school → tick modules → save.
3. **Manage a tuition customer**: Control Tower → Tuition Management → open the customer → set status (Active/Trial/Suspended/Disabled), plan and end date → Save (a reason is required to suspend or disable).
4. **Assign a plan**: System Settings → School Plan Assignments → choose plan → Apply. This updates subscription dates and module visibility everywhere.
5. **Publish a curriculum version**: Curriculum Centre → Curriculum Library → Publish.
6. **Review AI-extracted curriculum**: Curriculum Centre → AI Review Queue → open a document → approve/reject sections.
7. **Publish documentation**: Documentation Manager → open a draft → Publish (+ Visible to Schools).
8. **Onboard a tuition-only client**: Add User → *New tuition-only client* tab → centre name, admin account and plan → Create. The client lands in the Tuition Room only and never sees the School Admin Dashboard.
9. **Publish a news story**: News Centre → + New → write/paste/link → Preview → Publish (or schedule). It appears in every school's News Centre reader.

## Common Tasks
- Suspend/restore a school (School Governance → suspension toggle).
- Check AI usage cost (Curriculum Centre → Analytics → AI usage).
- Export the communication report per school.
- Hand a school its **school code + secret key**: the chip sits directly below the logo in that school's Admin sidebar — click to copy both. The tuition import lookup needs them.
- Read the platform's decision pack: Executive Reporting (now including tuition entitlements, renewals and revenue).

## FAQ
**Q: Can schools edit global grading templates?** A: No — templates are CEO-owned; schools receive editable copies.
**Q: Does publishing curriculum affect historical reports?** A: Never. Results pin the exact grading/curriculum version used.

## Troubleshooting
- **A school cannot see a module**: check the School Governance matrix and their plan.
- **Document processing failed**: re-upload a text-based PDF (scanned images need OCR, not yet enabled).

## Related Modules
[Tuition Management](/documentation/module/tuition/) · [Settings](/documentation/module/settings/) · [Grading](/documentation/module/grading/) · [Curriculum](/documentation/module/curriculum/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "tuition", "order": 1, "title": "Tuition Management",
"content": """# Tuition Management

## Overview
Tuition Management (the **Tuition Room**) is EduData Hub's standalone product for after-school tuition centres — and an optional add-on for full-school customers. It runs its own subjects, tutors, sessions, students, attendance, assessments, live classes and a manual tuition ledger, fully isolated per tenant.

Two customer types share the same code:
- **Full-school add-on** (`tenant_mode = full_school`): the School Admin Dashboard sidebar shows **Tuition Management** when the school holds an active entitlement.
- **Tuition-only centre** (`tenant_mode = tuition_only`): customers who bought only this product — they land directly in the Tuition Room and never see the School Admin Dashboard.

## Who Can Use It
- **School/centre admins**: everything (school-level `can_manage_tuition` permission required).
- **Tutors**: only the sections their Admin Room flags allow (Subjects, Teachers, Sessions, Students, Assessment, Timetable, Attendance, Finance, Admin, Analytics).
- **Parents / students**: read-only portals (own linked children / own records only).
- **Control Tower**: entitlements, customer table and platform health at `/ceo/tuition/`.

## Access & Entitlements
- Entitlement is **product-level** (`TuitionEntitlement`): a school does NOT get tuition from its general EduData Hub subscription, and a tuition-only customer does NOT need one.
- No entitlement row = legacy rule (module flag + valid platform subscription for full-school; always on for tuition-only).
- **No grace period**: suspended/expired entitlements block every tuition page, POST, export, portal and background reminder immediately. Unavailable tenants see a 🔒 locked sidebar entry explaining why.
- Every route is guarded server-side (auth → role → tenant → entitlement → permission → section flag → record ownership); the sidebar never decides access.

## Key Features
- **Dashboard**: today's/upcoming sessions, 30-day attendance rate, money collected this month, outstanding balances (Decimal-accurate, tuition ledger only) and permission-gated quick actions.
- **Students**: search + balance-due / low-attendance filters, guardian & portal links, attendance and balance columns, pagination, duplicate-name guard.
- **Sessions**: fixed daily time windows (early morning 05–09 … night 19–21) with teacher conflict detection on booking.
- **Attendance**: per session/date register with `update_or_create` idempotency and cross-tenant id skipping.
- **Assessments**: questions, score entry validated against the total marks, upsert per (assessment, student).
- **Finance Room**: fee structures per session, manual payments with server-side positive-Decimal validation, confirmation dialog, paginated ledger. Deliberately separate from the school Fees/Invoice ledger — no double counting, no M-Pesa here (future work).
- **Live classes**: one La Suite Meet room per class; the linked tutor login is the moderator.
- **Portals**: parents see only linked children (sessions, attendance, charges, payments, balance); students see only their own sessions/results.
- **Reminders**: idempotent 24h/1h in-app reminders to the student and linked parents (dedup key per recipient), skipped when entitlement lapses.
- **Import** (full-school only): one-way copy of the school's teachers/students into the tuition room — verified with **school code + secret key**, transactional.
- **Tuition Room library**: shares the school's library for full-school tenants, its own shelf for tuition-only centres — you always stay inside the tuition shell.
- **Profile & logout**: the avatar in the sidebar opens an editable profile (name, photo upload) with the same behaviour as the School Admin profile, plus a **Log out** button.
- **Compact workspace**: KPI tiles, cards and table typography are deliberately reduced so a whole day of operations fits on one screen.

## Importing From Your School (school code + secret key)
The import is one-way: your school's records are copied into the Tuition Room and never synced again automatically.

1. Open **Import from School** in the tuition sidebar.
2. Under the logo in your **School Admin sidebar** there is a chip showing your **school code** and the system-generated **secret key**. Click it once — both values are copied together.
3. Paste them into the import form (paste the pair into the school-code box and both fields fill in automatically) → **Look up school**.
4. The lookup verifies the secret key, then lists the school's **teachers** and **student admission records** with counts.
5. Choose what to copy → import. Existing records are never duplicated; re-run any time to bring in new people.

> The secret key is generated by the system for every school and is shown directly below the school code. It exists so that only your school can read its admission and staff records — treat it like a password and never share it outside your organisation.

## The Shared Library
- **Full-school customer** (the school also subscribes to tuition): the Tuition Room library and the school library are **one collection** — the same books, loans and reservations, opened from whichever side you are on.
- **Tuition-only centre**: the centre gets its **own independent library**.
- Either way the library opens **inside the tuition shell** — clicking Library never bounces you to the School Admin Dashboard.

## Step-by-Step Guide (School / Centre Admin)
1. **School Admin Dashboard → Tuition Management** (or `/tuition/`).
2. Subjects → Tutors → Sessions → register Students and enrol them into sessions.
3. Record **Attendance** per session; create **Assessments** and record scores.
4. Add **Fee items** per session and record **Payments** in the Finance Room.
5. Grant tutor section access in the **Admin Room**.

## Step-by-Step Guide (Control Tower)
1. Control Tower → **Tuition Management**.
2. Review live metrics: customers, active/trial/expired/suspended, renewals ≤ 30 days, students/tutors.
3. Filter the customer table (type, status, plan, renewal window, search) and open a customer.
4. Set the entitlement (status, plan, start/end date) — a reason is required to suspend/disable; changes are audited with before/after state.

## FAQ
**Q: Why is the tuition sidebar entry locked?** A: The school's entitlement is suspended/expired/not enabled — activate it from Control Tower → Tuition Management.
**Q: Does a tuition-only customer need a school subscription?** A: No — the tuition entitlement is independent of the platform subscription.
**Q: Can a tutor open the Finance Room by typing the URL?** A: No — section flags are enforced server-side; deny the `Finance` flag in the Admin Room.
**Q: Are tuition payments part of school fees?** A: No — the Tuition Room ledger is separate by design; keep reconciliation between the two manual.

## Troubleshooting
- **Redirected to "Tuition Management is not available"**: entitlement inactive — see the status shown on that page.
- **Two tutors clash on one slot**: booking is refused; pick another tutor/day/slot.
- **Reminders stopped**: entitlement lapsed or no portal link exists for the student.

## Related Modules
[Control Tower](/documentation/module/control_tower/) · [Finance](/documentation/module/finance/) · [Teacher Portal](/documentation/module/teachers/) · [Parent Portal](/documentation/module/parents/)
""",
},
{
"module": "students", "order": 1, "title": "Students & Admissions",
"content": """# Students & Admissions

## Overview
The Students module is your admissions office and student registry. It stores every learner's profile — personal details, class/stream placement, parent contacts, and the student photo — and feeds every other module (attendance, results, finance, accommodation, discipline).

## Who Can Use It
- **School Admin**: full management.
- **Teachers**: view students in their classes.
- **Parents/Students**: view their own profiles.

## Key Features
- Add/edit students with photo upload (image is previewed on the dashboard).
- Table columns: Photo, Name, Gender, Student Type, Class, Stream, DOB, Parent, Phone, Prefect, Actions.
- Filters by class, stream and search by name/admission number.
- Parent contact capture: father/mother phone **and email** (used by Communication and Finance).
- CSV-style exports where enabled.

## Step-by-Step Guide
1. Open **Students Dashboard** from the School Admin sidebar.
2. Click **+ Add Student** and complete the admission form (attach a photo if available).
3. Assign **Class** and **Stream** — these drive timetable, attendance and results.
4. Save. The student appears in the table with a photo/avatar.
5. Use **Edit** on any row to update details, transfer class, or replace the photo.

## Common Tasks
- **Promote a class at year start**: edit each student's Class field (or use Academic Hub → Classes to manage the classes first).
- **Update a parent's phone number**: edit the student → Parent section.

## FAQ
**Q: Why do I see an avatar instead of a photo?** A: No photo uploaded yet — edit the student to add one.
**Q: Can two students share an admission number?** A: Admission numbers must be unique per school.

## Troubleshooting
- **Photo not showing**: ensure the file is a JPG/PNG and re-upload; the image field accepts standard formats.
- **Cannot find a student**: clear class filters or search by admission number.

## Related Modules
[Academics](/documentation/module/academics/) · [Attendance](/documentation/module/attendance/) · [Finance](/documentation/module/finance/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "attendance", "order": 1, "title": "Attendance (Students & Teachers)",
"content": """# Attendance (Students & Teachers)

## Overview
Daily attendance registers for students and teachers. Student attendance feeds analytics and alerts; teacher attendance supports payroll and HR oversight.

## Who Can Use It
- **Teachers**: mark their class register (`can_log_attendance`).
- **School Admin**: view registers, mark attendance, view teacher attendance.
- **Control Tower**: platform-wide attendance analytics.

## Key Features
- **Students Attendance** (`/attendance/`): daily register per class/stream.
- **Teachers Attendance** (`/teachers-attendance/`): staff sign-in register.
- Attendance records viewable per student and per date range.
- Analytics use attendance rates for alerts and reports.

## Step-by-Step Guide
1. Sidebar → **Students Attendance**.
2. Choose class and date.
3. Mark each learner Present/Absent/Late.
4. Submit — the register saves for that date and can be edited the same day.

## Common Tasks
- **Correct a wrong register**: reopen the same date and re-mark.
- **Check a learner's attendance rate**: open the student profile.

## FAQ
**Q: Can we mark attendance for a past date?** A: Yes, select the date before marking.
**Q: Do parents get notified of absences?** A: Only if your school sends an SMS via the Communication module.

## Troubleshooting
- **Register empty**: ensure the class has students and the date is within the current academic year.
- **Cannot mark**: your permission `can_log_attendance` may be off — ask your admin.

## Related Modules
[Students](/documentation/module/students/) · [Reports](/documentation/module/reports/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "academics", "order": 1, "title": "Academic Hub: Classes, Subjects, Exams, Results & Uploads",
"content": """# Academic Hub: Classes, Subjects, Exams, Results & Uploads

## Overview
The Academic Hub consolidates all academic management into one dashboard with 8 tabs: Classes, Manage Stream, Subjects, Exams, Results, Upload Marks, Export Results and Grading System. All original pages remain available at their existing URLs.

## Who Can Use It
- **School Admin**: everything (`can_manage_classes`, `can_manage_subjects`, `can_manage_exams`, ...).
- **Teachers**: enter marks for their subjects, view class results.
- **Students/Parents**: view published results.

## Key Features
- **Classes & Streams**: create classes (Grade 6 East), manage streams.
- **Subjects**: per-school subject list used by timetable, marks and schemes.
- **Exams**: define exam sittings per term (e.g. "Mid Term 1", "End Term 1").
- **Upload Marks**: bulk mark entry with a confirmation step before saving.
- **Results**: per-student report cards with grade, points and remark from your school's grading system; dynamic grading legend.
- **Export Results**: Excel and PDF exports honouring filters and school branding.
- **Grading System**: tab linking to your school's active grading configuration.

## Step-by-Step Guide
1. Sidebar → **Academic Hub**.
2. **Classes tab**: create the class and its streams first.
3. **Subjects tab**: add subjects offered.
4. **Exams tab**: create an exam for the term.
5. **Upload Marks tab**: choose class, subject and exam → enter marks → confirm upload.
6. **Results tab**: filter to a class/exam to view and open report cards.
7. **Export tab**: pick filters → Excel or PDF.

## Common Tasks
- **Re-upload corrected marks**: repeat Upload Marks; the confirmation screen shows what will change.
- **Change grading mid-year**: use Grading System → create a new version; old reports keep their original grading.

## FAQ
**Q: Will changing the grading system change old report cards?** A: No — each result stores the grading version it was graded with.
**Q: Who can upload marks?** A: Teachers for their own subjects, admins for any.

## Troubleshooting
- **Marks missing in results**: check the exam and term filters match the upload.
- **Export blank**: apply at least one class/exam filter.

## Related Modules
[Grading](/documentation/module/grading/) · [Reports](/documentation/module/reports/) · [Curriculum](/documentation/module/curriculum/)
""",
},
{
"module": "grading", "order": 1, "title": "Grading System (Configurable, Per-School)",
"content": """# Grading System (Configurable, Per-School)

## Overview
Every school can run its own grading system. The Control Tower maintains built-in templates (Kenyan CBC, Percentage/Letter, Descriptor); schools copy a template, customise the rules and activate. Historical results always keep the grading they were graded with.

## Who Can Use It
- **School Admin**: create, customise, activate, archive (own school only).
- **Teachers**: read-only view of the active rules.
- **Students/Parents**: see grades + legend on reports.
- **CEO**: manages the global templates.

## Key Features
- Template gallery → "Use This Template" creates an editable draft copy.
- Rule editor: grade code, name, min–max marks, points, remark, colour.
- Server-side validation: overlapping ranges, inverted ranges, duplicate codes, uncovered 0/max, invalid passing mark — invalid systems cannot activate.
- Versioning: activating a new version archives the old one; results pin their version.
- Legacy fallback: schools without an active system keep the classic CBC behaviour.

## Step-by-Step Guide
1. Sidebar → **Academic Hub → Grading System** (or `/grading/`).
2. Pick a template → **Use This Template** (creates a draft owned by your school).
3. Edit rules (e.g. change B+ to start at 75).
4. Click **Validate** to preview errors before activating.
5. **Activate** — it becomes your school's live system instantly.

## Common Tasks
- **New year, new rules**: open the active system → **Create New Version**; edit the draft and activate.
- **See what grading a report used**: the legend on each report card shows the exact rules.

## FAQ
**Q: Can two schools share a system?** A: No — each school owns a copy; changes never leak across.
**Q: What happens to marks if I archive a system?** A: Nothing — archived systems remain available for historical reports.

## Troubleshooting
- **"Overlapping ranges" error**: two rules claim the same marks; adjust the boundaries listed in the message.
- **Activate button disabled**: fix all validation errors shown above the rules.

## Related Modules
[Acedemics](/documentation/module/academics/) · [Reports](/documentation/module/reports/) · [Control Tower](/documentation/module/control_tower/)
""",
},
{
"module": "curriculum", "order": 1, "title": "Curriculum & Planning (Schemes, Lesson Plans, Coverage)",
"content": """# Curriculum & Planning

## Overview
The Curriculum Intelligence module turns uploaded official curriculum PDFs into a searchable knowledge base, then generates grounded Schemes of Work and Lesson Plans for your school. Teachers review rather than type from scratch; admins monitor coverage.

## Who Can Use It
- **School Admin**: adopt published curriculum/calendars, approve schemes, monitor coverage.
- **Teachers**: generate schemes/lessons, mark lessons taught.
- **Control Tower**: uploads curriculum, reviews AI extraction, publishes versions, manages textbooks.

## Key Features
- **Control Tower Curriculum Centre**: Curriculum Library, Versions, Documents, Textbooks & Resources, Calendars, AI Review Queue, Adoption analytics.
- **Human-in-the-loop**: AI-extracted sections are *pending* until approved — only approved content enters planning and search.
- **Adopt Official Content**: school adopts published curriculum version + academic calendar in one click.
- **Weekly Planner**: built from the existing timetable for the current academic week.
- **Scheme of Work**: auto-generated per class/subject/term from approved content and calendar weeks.
- **Lesson Plans**: pre-filled from scheme entries; teachers can mark lessons Taught with reflection.
- **Coverage analytics**: planned vs taught vs assessed, per subject and teacher.

## Step-by-Step Guide (School Admin)
1. **Adopt content**: Curriculum & Planning → Adopt Official Content → select published version + calendar → Adopt.
2. **Approve schemes**: open Analytics → approval queue → review teacher submissions.
3. **Monitor coverage**: the dashboard shows % taught and teachers behind preparation.

## Step-by-Step Guide (Teacher)
1. Open **Curriculum & Planning** → Weekly Planner to see this week's timetable lessons.
2. Open a scheme → submit for approval when ready.
3. Open a lesson plan → edit → Mark Lesson Taught after class (status, learners reached, reflection).

## FAQ
**Q: Why does generation say "No approved curriculum content"?** A: The Control Tower has not approved sections for your grade yet.
**Q: Does regenerating one row affect the rest of the scheme?** A: No — row regeneration is targeted.

## Troubleshooting
- **Planner shows no weeks**: your school has not adopted a published calendar.
- **Scheme generation fails**: ensure a calendar with weeks is selected and approved curriculum exists for the grade.

## Related Modules
[Acedemics](/documentation/module/academics/) · [Grading](/documentation/module/grading/) · [Control Tower](/documentation/module/control_tower/)
""",
},
{
"module": "finance", "order": 1, "title": "Finance: Fees, Invoices & Payments",
"content": """# Finance: Fees, Invoices & Payments

## Overview
The finance suite manages fee structures, invoices, payments, receipts and finance dashboards. Parent-side online payment (M-Pesa STK push) lives in the separate Online Payments module.

## Who Can Use It
- **Bursar/School Admin**: fee structures, invoices, record payments.
- **Teachers**: none by default.
- **Parents**: see invoices/statements and pay online.

## Key Features
- **Fee Structure** per class and academic year.
- **Invoices** auto-generated per student with balances.
- **Record payments** with receipt numbers; receipts feed SMS/Email confirmations.
- **Finance dashboard**: collections, balances, daily reports.
- Excel/PDF exports honouring the module matrix.

## Step-by-Step Guide
1. Sidebar → **Finance**.
2. Set **Fee Structure** for the year (class → term → amount).
3. Generate **Invoices** for the term.
4. Record a payment: open the invoice → **Add Payment** → amount, method → save; the receipt number is assigned automatically.
5. Optionally tick "Also send as Email/SMS" to notify the parent.

## Common Tasks
- **Send a payment receipt**: Finance → transaction → Send Email Receipt (idempotent — safe to click twice).
- **Reconcile daily collections**: Finance → Daily report.

## FAQ
**Q: Can I edit a recorded payment?** A: Payments are immutable; record a reversal or adjustment entry instead.
**Q: Do receipts go to parents automatically?** A: Only when you enable the confirmation toggle for that payment.

## Troubleshooting
- **Invoice totals look wrong**: verify the fee structure for that class/term.
- **Parent not receiving receipts**: check the student's parent email/phone fields.

## Related Modules
[Payments](/documentation/module/payments/) · [Communication](/documentation/module/communication/) · [Students](/documentation/module/students/)
""",
},
{
"module": "payments", "order": 1, "title": "Online Payments (M-Pesa STK Push)",
"content": """# Online Payments (M-Pesa STK Push)

## Overview
Parents pay fees online via Safaricom M-Pesa Express (STK push). Transactions are created in a processing state, pushed to the provider, and confirmed by Daraja's callback — accountant feeds update in real time.

## Who Can Use It
- **Parents**: initiate payments for their children.
- **Bursar/Accountant**: monitor the live payment feed and confirmations.
- **Control Tower**: platform payment configuration (keys, environment).

## Key Features
- Parent portal **Pay Fees** → choose student → amount → phone → STK push prompt.
- Idempotent duplicate protection (one processing transaction per student per 5 minutes).
- Automatic callbacks matching payments to invoices.
- Live accountant feed of pending/successful/failed transactions.
- School-level payment settings (paybill/till, reference format, receipt prefix).

## Step-by-Step Guide (Parent)
1. Log in → **Pay Fees**.
2. Select the student and amount.
3. Enter your Safaricom number (07XX or 2547XX).
4. Confirm — an M-Pesa prompt appears on the phone; enter your PIN.
5. The receipt appears in your payment history once the callback confirms.

## Step-by-Step Guide (School Admin)
1. Settings → Payment Settings (or `/modules/payments/school/<id>/settings/`).
2. Set provider, paybill/till, reference format → save.
3. Watch the **Accountant Feed** for live transactions.

## FAQ
**Q: The parent never got the M-Pesa prompt.** A: The transaction shows *failed*; they can retry — duplicates within 5 minutes are blocked deliberately.
**Q: Who provides the M-Pesa credentials?** A: The Control Tower configures them once for the platform.

## Troubleshooting
- **"Online payments are not enabled for your school yet"**: enable payments in the school payment settings.
- **Payment stuck in processing**: Daraja callbacks are retried; if it stays stuck >30 minutes, contact support with the transaction reference.

## Related Modules
[Finance](/documentation/module/finance/) · [Settings](/documentation/module/settings/)
""",
},
{
"module": "payroll", "order": 1, "title": "Payroll & HR",
"content": """# Payroll & HR

## Overview
Payroll & HR manages staff records, pay runs, earnings/deductions, benefits, statutory deductions, leave, salary advances, departments and biometric attendance — all from one sidebar workspace.

The workspace is laid out like a modern HR product: a fixed dark sub-sidebar, a compact hero with the actions that matter, and a reduced KPI row so a whole department's status fits on the first screen. Pages are query-budgeted (see the performance tests), so HR and payroll stay fast as your staff list grows.

## Who Can Use It
- **School Admin** (HR permission).
- **Bursar**: pay runs and payment processing where granted.

## Key Features
- **Payroll runs** per period with start/end dates and closed status.
- **Pay Runs** list with View/Edit/Delete actions.
- **Staff & Teachers workspace** (combined "Teachers and Staff" sidebar entry) with add-staff and add-teacher buttons.
- Leave management, salary advances, departments, imports/exports, biometric attendance tabs.

## Step-by-Step Guide
1. Sidebar → **Payroll & HR** (opens the payroll workspace).
2. **+ Run Payroll** to create a pay run for the period.
3. Open the run → review earnings/deductions → close when finalised.
4. **Leave Management**: approve/reject staff leave applications.
5. **Salary Advances**: record advances; they deduct in the configured run.

## Common Tasks
- **Add a new staff member**: Teachers and Staff → + Add Staff.
- **Grant module permissions**: Teachers and Staff → permissions icon on a teacher row.

## FAQ
**Q: Are teachers also staff records?** A: Yes — teacher records sync into the staff registry automatically.
**Q: Can I re-open a closed pay run?** A: Closed runs are locked to protect history; create an adjustment instead.

## Troubleshooting
- **Missing staff member**: check they have a StaffRecord linked to your school.
- **Leave approvals not visible**: requires the HR permission.

## Related Modules
[Teachers and Staff](/documentation/module/students/) · [Attendance](/documentation/module/attendance/) · [Finance](/documentation/module/finance/)
""",
},
{
"module": "communication", "order": 1, "title": "Communication: SMS, Email & In-App Chat",
"content": """# Communication: SMS, Email & In-App Chat

## Overview
A unified communication hub with three channels: In-App Chat, SMS (Celcom Africa) and Email — organised as tabs. Payment confirmations can automatically notify parents, and the Control Tower gets a per-school communication report.

## Who Can Use It
- **School Admin / staff**: compose and send on all channels (permission-gated).
- **Control Tower**: platform-wide Communication Report.

## Key Features
- **In-App Chat**: conversations per school with members and messages.
- **SMS tab**: bulk send to student parents or staff using `father_phone`/`mother_phone`, deduplicated.
- **Email tab**: compose to deduplicated parent/staff email lists; payment receipts with templates and attachments.
- Payment-confirmation emails are idempotent (`payment_id + tenant_id`), so webhook retries never duplicate.
- **Communication Report** (Control Tower): per-school SMS sent/failed, emails sent/failed, in-app counts, last activity; filters, 25-per-page pagination, CSV/PDF export.

## Education News Centre
A digital education newspaper built into EduData Hub — one publication, read inside your own account.

**Control Tower → Communication → News Centre** (`/modules/communication/news/`)
- Editorial dashboard with live counts (published, draft, scheduled, archived), a recently-updated rail and a filterable, paginated story table.
- Four story modes: **original article**, **paste a release**, **external source link**, **official notice** — each with its own server-side validation.
- Compose with headline, standfirst, body, category, tags, source + URL + original date, byline, publication date, featured image (caption/credit) and audience; **Preview formatting** shows exactly the sanitised HTML readers will get.
- Lifecycle: Draft → Preview → Publish (or schedule) → Unpublish → Archive → Restore. Published stories are archived, never deleted; only drafts can be deleted.
- **Editorial access** panel grants publishing rights to a named account. Control Tower staff always have it; nobody else does unless granted.
- Categories are managed in-app (add, hide, delete) and seeded with Kenyan education beats.

**Reader** — `/modules/communication/news/read/` (School Admin and Teacher portals)
- Masthead, keyword search, period/story-type/featured filters, category rail with counts, featured stories, important updates, latest grid, browse-by-category tiles and pagination.
- Article pages: newspaper typography, byline and published/updated dates, source attribution, hero image with caption/credit, "Read Original Source" for external links, attachments, related stories, copy link and **bookmarks**.
- Unpublished, scheduled-not-due, archived and wrong-audience stories return **404** on a guessed link — reading is DB-level and tenant-scoped, never a client-side loop.

## Step-by-Step Guide (Bulk SMS)
1. Sidebar → **Communication & Alerts**.
2. Open the **SMS** tab → choose recipients (all students, a class, staff).
3. Compose → **Send**. Delivery status appears in the log.

## Step-by-Step Guide (Email)
1. Open the **Email** tab → pick recipients (emails are deduplicated automatically).
2. Choose a template or write fresh → attach a file if needed → **Send**.
3. Check the email log for delivered/bounced status.

## FAQ
**Q: Will one parent with two children get duplicate SMS?** A: No — phone numbers are deduplicated per send.
**Q: What if the email provider is down?** A: Chat and SMS continue working; emails are logged as failed and can be retried.

## Troubleshooting
- **SMS stuck in queued**: the outbox worker processes periodically; check the provider settings if it persists.
- **Email bounced**: the address is invalid or the provider was rejected; the log shows the reason.

## Related Modules
[Finance](/documentation/module/finance/) · [Control Tower](/documentation/module/control_tower/)
""",
},
{
"module": "accommodation", "order": 1, "title": "Accommodation: Dorms, Rooms, Beds & Allocations",
"content": """# Accommodation

## Overview
Boarding management: dormitories, rooms, bed types, beds and bed allocations with live occupancy analytics.

## Who Can Use It
- **School Admin / boarding staff** (Accommodation permission).

## Key Features
One pill tab bar across the module: **Overview · Bed Allocation · Dorms · Rooms · Beds · Bed Types · Reports**.
- **Overview / Bed Allocation**: allocation %, allocated/total beds, rooms and dorms, allocate or change a bed's date, vacate, and download the allocation list.
- **Dorms** (name, gender, warden, capacity), **Rooms** (number, capacity, maintenance flag), **Beds** (number, type, occupancy), **Bed Types** (single, bunk, double).
- **Reports**: occupancy by dorm, vacant and maintenance beds, and the allocation register.
- Allocate a bed to a student via modal; vacate with one click; CSV export of allocations.
- The tabs wrap on phones so every section is reachable without sideways scrolling.

## Step-by-Step Guide
1. Sidebar → **Accommodation** → Overview.
2. Create **Dorms** and **Bed Types** first, then **Rooms**, then **Beds**.
3. **+ Allocate Bed** → pick student → dorm → room → bed → save.
4. Use **Vacate** on an allocation when a student leaves.
5. Open **Reports** for occupancy and the exportable allocation register.

## FAQ
**Q: Can two students share a bed?** A: No — an active allocation is one-to-one with a bed.
**Q: What does maintenance status do?** A: Beds/rooms under maintenance cannot be allocated.

## Troubleshooting
- **Allocation percentage seems off**: occupancy counts active allocations; vacate old ones.
- **Bed missing from the picker**: it is occupied or under maintenance.

## Related Modules
[Students](/documentation/module/students/) · [Discipline](/documentation/module/discipline/)
""",
},
{
"module": "discipline", "order": 1, "title": "Discipline & Behavior Management",
"content": """# Discipline & Behavior Management

## Overview
Record and track student behavior incidents, merit/demerit points, and follow-ups, with dashboards and charts for school-wide patterns.

## Who Can Use It
- **School Admin / discipline teachers** (Discipline permission).
- **Teachers**: record incidents for their students.

## Key Features
- Incident recording per student with severity and description.
- Merit/demerit aggregation per class and student.
- Dashboard charts (bar + radar) summarising merits vs demerits.

## Step-by-Step Guide
1. Sidebar → **Discipline & Behavior**.
2. **Record incident**: choose student → type → description → severity → save.
3. Review the dashboard charts to spot trends by class.

## FAQ
**Q: Do parents get notified?** A: Only when you send an SMS/email manually from the incident.

## Troubleshooting
- **Charts show raw JSON**: refresh the page; the dashboard initialises its charts after load.

## Related Modules
[Students](/documentation/module/students/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "library", "order": 1, "title": "Library Management",
"content": """# Library Management

## Overview
Catalogue books, manage copies, issue/return loans and track overdue items.

## Who Can Use It
- **School Admin / librarian** (Library permission).

## Key Features
- Book catalogue per school with copies.
- Issue/return workflow with due dates.
- Overdue tracking and member history.

## Step-by-Step Guide
1. Sidebar → **Library Management**.
2. **Add book**: title, author, category, copies.
3. **Issue**: pick member + book → set due date.
4. **Return**: open the loan → mark returned.

## FAQ
**Q: Can a student have multiple loans?** A: Yes, within your school's limit policy.

## Troubleshooting
- **Cannot issue**: no available copies or the member is blocked.

## Related Modules
[Students](/documentation/module/students/)
""",
},
{
"module": "health", "order": 1, "title": "Health & Medical Records",
"content": """# Health & Medical Records

## Overview
Student health passports, sick-bay visits, and medical events — kept private to authorised staff.

## Who Can Use It
- **School Admin / health staff** (Health permission). Sensitive records are not shown to teachers by default.

## Key Features
- Health passport per student (conditions, allergies, emergency contact).
- Sick-bay visit log with treatment notes.

## Step-by-Step Guide
1. Sidebar → **Health & Medical**.
2. Open a student → update their health passport.
3. Record a sick-bay visit with time, complaint and action taken.

## FAQ
**Q: Who can see health data?** A: Only users with the Health permission in your school.

## Troubleshooting
- **Missing passport**: create one from the student's profile.

## Related Modules
[Students](/documentation/module/students/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "transport", "order": 1, "title": "Transport & Fleet",
"content": """# Transport & Fleet

## Overview
Manage routes, vehicles and student transport assignments.

## Who Can Use It
- **School Admin / transport staff** (Transport permission).

## Key Features
- Routes with stops and fees.
- Vehicle records and capacity.
- Assign students to routes.

## Step-by-Step Guide
1. Sidebar → **Transport & Fleet**.
2. Create routes, then vehicles, then assign students.

## FAQ
**Q: Does transport fee billing integrate with Finance?** A: Route fees appear in the finance views where enabled.

## Troubleshooting
- **Student not on a route**: assign them from their profile.

## Related Modules
[Finance](/documentation/module/finance/) · [Students](/documentation/module/students/)
""",
},
{
"module": "alumni", "order": 1, "title": "Alumni & Fundraising",
"content": """# Alumni & Fundraising

## Overview
Keep every former student connected: a verified alumni database, engagement activities, fundraising campaigns, mentorship and a legacy wall. Seven tabs sit across the top — Dashboard, Alumni Database, Engagement, Fundraising, Mentorship, Analytics and Legacy.

## Who Can Use It
- **School Admin / alumni coordinator** (Alumni permission).
- Staff the admin grants Alumni access to.

## Key Features
- **Dashboard**: alumni total, verified profiles, active campaigns, funds raised and upcoming events.
- **Alumni Database**: searchable profiles (year, career, employer, contact, verification); add or edit a profile and verify unconfirmed records.
- **Engagement**: events such as reunions, career days and homecomings, with RSVPs and attendance.
- **Fundraising**: campaigns with targets, M-Pesa STK donations, donation records and progress bars.
- **Mentorship**: match current students to alumni by career category, then track proposed, active and completed sessions with ratings.
- **Analytics**: alumni by graduation year, career category mix and campaign performance.
- **Legacy**: notable alumni and memorial records the school wants to keep.
- Tabs wrap on phones, so every section stays reachable on a phone.

## Step-by-Step Guide
1. Sidebar → **Alumni & Fundraising**.
2. Add alumni (or import them) and verify records as details are confirmed.
3. Create an engagement event and open RSVPs.
4. Start a fundraising campaign, set the target and share the donation link.
5. Run mentorship matching for a student and propose a match.

## FAQ
**Q: How do donations arrive?** A: Via M-Pesa STK push, recorded against the campaign that raised them.
**Q: Can alumni from another school appear here?** A: No — every profile, event and campaign is scoped to your school.
**Q: Can we export the register?** A: Yes, the database and analytics tabs export CSV.

## Troubleshooting
- **Donation not showing**: check the transaction reference in campaign donations; failed or cancelled STK requests are not counted.
- **A tab looks empty**: the school has no records for that tab yet — add the first record with the action button.

## Related Modules
[Payments](/documentation/module/payments/) · [Communication](/documentation/module/communication/)
""",
},
{
"module": "sports", "order": 1, "title": "Sports, Clubs & Events",
"content": """# Sports, Clubs & Events

## Overview
Sports & Clubs now opens the **EduSport workspace** — the same command centre the school admin sees, with teams, fixtures, matchdays, tournaments, clubs, equipment, facilities, scouting, certification and reports in one place. The old tab strip is gone.

## Who Can Use It
- **School Admin**: the whole workspace, plus organisation settings, members and the audit trail.
- **Teachers / sports staff**: the same workspace for your own school (Sports permission granted by the school admin). You can record teams, fixtures, clubs, equipment and results; organisation administration stays with the admin.
- **Students / parents**: their own portal views only.

## Key Features
- **Command Centre**: live counts for teams, fixtures, clubs, athletes, competitions, certificates and equipment, plus recent activity.
- **Teams & athletes**: squads, age groups, rosters, captains and player profiles.
- **Matchday Centre**: pick a squad, shape and starting eleven; record events and the final score.
- **Fixtures, tournaments & standings**: league tables and knockout brackets generated from entries.
- **Clubs & societies**: registers, patrons, meetings, attendance and budgets.
- **Equipment & facilities**: kit issue/returns, overdue alerts, venue bookings and conflict checks.
- **Certification Centre**: design, issue, verify and bulk-export certificates.
- **Calendar**: co-curricular events on the school calendar.
- **Reports**: participation and performance summaries with spreadsheet exports.
- The workspace navigation wraps on phones, so every service stays visible without horizontal scrolling.

## Step-by-Step Guide
1. School Admin: connect the school once under **EduSport** in the sidebar.
2. Teachers: open **Sports & Clubs** from your portal sidebar — you land directly in the workspace; use **← My portal** to return.
3. Pick a section on the left (or the wrapped pill bar on mobile).
4. Use the action button in the section header to add a team, fixture, club or equipment item.
5. Open the **Command Centre** for the day's picture and today's schedule.

## FAQ
**Q: Why does a teammate see the same records?** A: The workspace is scoped to your school; every teacher with Sports access shares the school's teams and fixtures, and no other school's records are visible.
**Q: Can a teacher change billing or branding?** A: No — organisation settings, members and audit stay with the school admin.
**Q: What if EduSport is not connected yet?** A: Your entry falls back to the classic sports page until the school admin activates the workspace.

## Troubleshooting
- **Sports & Clubs is locked**: the school admin has not granted the Sports permission, or the module is switched off for the school.
- **No athletes or fixtures**: these panels read learner records, so the workspace must be linked to a school.
- **A service looks locked**: your plan does not include it; the lock explains which plan does.

## Related Modules
[Attendance](/documentation/module/attendance/) · [Teacher Portal](/documentation/module/teachers/) · [Reports](/documentation/module/reports/)
""",
},
{
"module": "boardroom", "order": 1, "title": "Boardroom & Meetings",
"content": """# Boardroom & Meetings

## Overview
Board and committee meetings: schedules, agendas, minutes and attendance.

## Who Can Use It
- **School Admin / board secretary**.

## Key Features
- Meeting scheduling with agendas.
- Minutes capture and publication to members.

## Step-by-Step Guide
1. Sidebar → **Boardroom & Meetings**.
2. Schedule a meeting → build the agenda → after the meeting, record minutes.

## FAQ
**Q: Can minutes be shared outside the school?** A: Export and share the minutes document manually.

## Troubleshooting
- **Cannot edit past minutes**: editing may be locked after publication.

## Related Modules
[Control Tower](/documentation/module/control_tower/)
""",
},
{
"module": "erp", "order": 1, "title": "ERP & Operations",
"content": """# ERP & Operations

## Overview
The operational backbone of the school: procurement, suppliers, stock alerts, the asset register, depreciation, maintenance, assignments and staff exits. One dashboard with a pill tab bar — Overview, Assets, Procurement, Inventory and People.

## Who Can Use It
- **School Admin / operations staff** (ERP or Assets permission).
- **Teachers/staff** only if the admin grants the ERP permission.

## Key Features
- **Overview**: asset counts and value, purchase-order pipeline, low-stock attention list, category mix and maintenance due.
- **Assets**: register (category, location, custodian, status, cost), **depreciation** runs with straight-line values, **maintenance** records and **assignments** to staff or rooms.
- **Procurement**: supplier directory and purchase orders — draft → approve → receive (receiving updates stock) → cancel.
- **Inventory**: stock levels per item with **reorder alerts** you can acknowledge and resolve.
- **People**: exit requests (resignation/transfer/retirement) with approval and completion steps.
- Every tab wraps into rows on phones, so no section is hidden behind a sideways scroll.

## Step-by-Step Guide
1. Sidebar → **ERP & Operations**.
2. Add suppliers first, then raise a purchase order and approve it.
3. Receive the order to bring stock in; acknowledge the alert it clears.
4. Register an asset, assign it to a custodian, and run depreciation at year end.

## FAQ
**Q: Does receiving a purchase order change stock?** A: Yes — receiving posts the items into inventory and clears the matching low-stock alert.
**Q: Who can approve a purchase order?** A: The school admin or an ERP user with approval rights; approvals are audited.
**Q: Is depreciation automatic?** A: It is calculated on demand per asset, so you control the date of each run.

## Troubleshooting
- **Purchase order will not receive**: it must be approved first.
- **Stock alert keeps returning**: resolve it after receiving the delivery, not just acknowledge it.
- **Asset missing from the register**: check the category and status filters.

## Related Modules
[Finance](/documentation/module/finance/) · [Payroll & HR](/documentation/module/payroll/)
""",
},
{
"module": "reports", "order": 1, "title": "Reports & Exports",
"content": """# Reports & Exports

## Overview
PDF and Excel reporting across results, finance, attendance and more — every export respects your permissions and filters.

## Who Can Use It
- **School Admin**: all permitted reports.
- **Teachers**: results exports for their classes.
- **Bursar**: finance reports.

## Key Features
- **Analytics board exports carry the graphs**: PDF, Excel and CSV bundles embed the same charts you see on screen, and a standalone **Chart image (PNG)** export is available per card.
- **Every export respects the filters**: term, exam, class and stream are applied to the numbers, the charts and the filters note written into the file.
- **Board pack (PDF)**: every card, in your saved order, with the school logo and name.
- **Excel workbook**: one sheet per card, with its chart embedded under the table.
- **CSV bundle (ZIP)**: one CSV per card, `charts/*.png`, and `filters.txt` describing the scope.
- Report cards (PDF) with your school's grading legend, finance and attendance reports, and branded PDFs.

## Step-by-Step Guide
1. Open **Analytics** and choose the tab (Finance, Academics, Students, …).
2. Set the filters at the top — the KPI band and every card update.
3. Use **Export** for the board pack, Excel or CSV; use the card's download button for that card only.
4. In the builder (`?tab=modify`), **This card (PDF)** and **Chart image (PNG)** export the card you are editing.

## FAQ
**Q: Why is an export button missing?** A: Your role lacks that export permission.

## Troubleshooting
- **PDF looks unstyled**: ensure filters produced rows — empty exports fall back to a notice page.
- **Large exports time out**: narrow the date range or split by class.
- **A chart is missing from an export**: that card has no numeric column to plot (for example a list of names). Charts need at least one number column.
- **The exported numbers differ from last time**: the filters are read from the export link — re-open the menu after changing a filter.

## Related Modules
[Acedemics](/documentation/module/academics/) · [Finance](/documentation/module/finance/)
""",
},
{
"module": "settings", "order": 1, "title": "Settings: Branding, Payments & School Configuration",
"content": """# Settings

## Overview
School-level configuration: branding with live preview, payment/subscription management, profile and notifications.

## Who Can Use It
- **School Admin**.

## Key Features
- **Branding** (live preview): logo, favicon, displayed school name, primary and secondary colours — the preview updates as you type; nothing saves until "Save Changes".
- **Payment Settings**: current subscription card (plan, price, expiry, status), phone number for M-Pesa STK renewal, payment history, auto-renewal toggle.
- **Users & Roles**: managed under Teachers and Staff → permissions.

## Step-by-Step Guide (Branding)
1. Sidebar → **Help & Documentation → Settings → Branding** (or `/documentation/branding/`).
2. Upload a logo — the preview sidebar updates instantly via file preview.
3. Pick primary/secondary colours with the colour pickers.
4. Click **Save Changes** to apply.

## Step-by-Step Guide (Payment Settings)
1. Settings → **Payment Settings**.
2. Review the subscription card (plan, expiry, status badge).
3. Enter the phone number to bill and click **Renew Subscription** — approve the M-Pesa prompt.
4. Payment history lists every attempt with its transaction reference.

## FAQ
**Q: Where does the logo appear?** A: In the sidebar/header preview and on branded exports where supported.

## Troubleshooting
- **Preview not updating**: ensure your browser allows local file previews; colours update without saving.

## Related Modules
[Payments](/documentation/module/payments/) · [Control Tower](/documentation/module/control_tower/)
""",
},
{
"module": "teachers", "order": 1, "title": "Teacher Portal",
"content": """# Teacher Portal

## Overview
Everything a teacher needs daily: their classes, attendance, marks entry, curriculum planner, communication and the school's sports workspace.

## Who Can Use It
- **Teachers** (permissions granted by the school admin).

## Key Features
- Teacher dashboard with classes and timetable.
- Attendance marking, marks upload (Academic Hub), report viewing.
- Curriculum & Planning: schemes, lesson plans, weekly planner, mark-as-taught.
- Communication tools where granted.
- **Sports & Clubs** opens the current **EduSport workspace** — the same command centre the school admin uses, scoped to your school. Use **← My portal** to come back.
- The sidebar and the workspace navigation both wrap on phones, so no granted feature disappears on a small screen.

## Step-by-Step Guide
1. Log in → Teacher Dashboard.
2. **Mark attendance** for your class (if permitted).
3. **Upload marks** via Academic Hub → Upload Marks.
4. Open **Curriculum & Planning** → Weekly Planner to see today's lessons and generate/complete lesson plans.

## FAQ
**Q: Why can't I see another teacher's scheme?** A: Schemes are private to their owner; admins can view all.

## Troubleshooting
- **Missing sidebar items**: the school admin controls per-teacher permissions.
- **Sports & Clubs shows the old page**: the school has not activated the EduSport workspace yet — the school admin can connect it from **EduSport**.
- **A sports action is read-only**: only the school admin manages organisation settings, members and branding; teachers record teams, fixtures and results.

## Related Modules
[Academics](/documentation/module/academics/) · [Curriculum](/documentation/module/curriculum/) · [Attendance](/documentation/module/attendance/) · [Sports](/documentation/module/sports/)
""",
},
{
"module": "parents", "order": 1, "title": "Parent Portal",
"content": """# Parent Portal

## Overview
Parents follow their children's school life: fees and online payments, results, attendance and school communication.

## Who Can Use It
- **Parents** (linked to one or more students).

## Key Features
- **Pay Fees** (M-Pesa STK push) with payment history.
- Fee statements and invoices.
- Results view for your children.
- School SMS/email notifications.

## Step-by-Step Guide
1. Log in → Parent dashboard.
2. **Pay Fees**: choose the student, amount and phone → approve the M-Pesa prompt.
3. View statements and receipts under payments history.

## FAQ
**Q: I paid but the balance is unchanged.** A: Wait a minute and refresh — the provider callback confirms payments; the receipt appears with its reference.
**Q: Can I see all my children?** A: Yes, students linked to your account appear as selectable profiles.

## Troubleshooting
- **Child not listed**: contact the school office to link your account.
- **No results showing**: results may not be published for the selected exam yet.

## Related Modules
[Payments](/documentation/module/payments/) · [Finance](/documentation/module/finance/)
""",
},
]


class Command(BaseCommand):
    help = "Seed draft documentation for every module (Phase 0). Idempotent."

    def handle(self, *args, **options):
        from django.utils.text import slugify

        created = updated = unchanged = 0
        for spec in DOCS:
            slug = slugify(spec["title"])[:240]
            article = DocumentationArticle.objects.filter(slug=slug).first()
            if article is None:
                article = DocumentationArticle.objects.create(
                    title=spec["title"],
                    slug=slug,
                    module=spec["module"],
                    content=spec["content"],
                    status="draft",
                    visible_to_schools=False,
                    order=spec["order"],
                )
                DocumentationVersion.objects.create(
                    article=article, version_number=1,
                    content_snapshot=spec["content"], title_snapshot=spec["title"],
                )
                created += 1
            elif article.content != spec["content"]:
                # Editing a published article snapshots the outgoing content
                # first, mirroring the Documentation Manager (views.py) so the
                # restore UI sees the same version numbering either way.
                if article.status == "published":
                    existing_max = (
                        article.versions.order_by("-version_number")
                        .values_list("version_number", flat=True).first() or 0
                    )
                    snapshot_number = (existing_max + 1
                                       if existing_max >= article.version
                                       else article.version)
                    DocumentationVersion.objects.create(
                        article=article, version_number=snapshot_number,
                        content_snapshot=article.content,
                        title_snapshot=article.title,
                    )
                    article.version = snapshot_number + 1
                article.content = spec["content"]
                article.module = spec["module"]
                article.order = spec["order"]
                article.save()
                updated += 1
            else:
                unchanged += 1
        self.stdout.write(self.style.SUCCESS(
            f"Documentation seed complete: {created} created, {updated} updated, "
            f"{unchanged} unchanged ({len(DOCS)} total articles)."
        ))
