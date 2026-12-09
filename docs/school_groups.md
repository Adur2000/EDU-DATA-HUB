# School groups (multi-campus accounts)

A **school group** is one commercial account that owns several schools — a
chain, a franchise network or a campus cluster. It is the billing and
entitlement boundary for multi-campus customers, so a group pays once and
every campus is unlocked together.

## Where it lives

| Task | Screen |
| --- | --- |
| Create a group, see every group | Control Tower → **Add School → School groups** tab (`/ceo/school/add/`), or `/ceo/groups/` directly |
| Plan, payment, campuses, logins, module unlocks | Group page (`/ceo/groups/<id>/`) |
| Group plan catalogue | System Settings → **Subscription Plans** (`audience = School group`) |
| Put a new school in a group | Control Tower → **Add School** → *School group* |
| Create a group login | Control Tower → **Add User** → role **Group Admin** → *School group* |
| What the group's director sees | **Group Console** (`/group/`), read-only |

## The rules the code enforces

1. **One plan per group.** Only plans with `audience = "group"` may be assigned
   (`results.groups.validate_plan_for_group`). A single-school plan is refused,
   and a group plan can never reach a school that has no group.
2. **`SubscriptionPlan.max_schools` is a hard cap.** 0 means unlimited. Adding
   one campus more raises `GroupPlanError` and the school stays where it was —
   both on the group page and on Add School. Lowering the allowance of a plan
   in use asks for explicit confirmation before saving.
3. **Payment cascades.** `apply_plan_to_group()` stamps the group's paid period
   and then calls `apply_plan_to_school()` for every member inside one
   transaction, so `SchoolSubscription` and the `SchoolFeatureAccess` matrix —
   the gates every sidebar, module lock and report already read — flip together.
4. **Joining a live group provisions immediately.** `attach_school()` applies
   the group's current plan (dates included) to the joining school.
5. **No double billing.** A grouped school's `SchoolBillingConfig`
   subscription fee is 0; the group's payment carries the group price.
6. **Group logins are group-scoped.** `User.role = "group_admin"` with
   `User.school_group` set; the login resolver sends them to the Group Console
   and they never see a single school's dashboard. Removing a school from a
   group leaves its own subscription and records untouched.

## Model

`SchoolGroup` — name, code (`GRP0001…`, generated), type, director, contact
details, `plan`, status (trial/active/suspended/expired), paid period,
auto-renew, last payment (amount, reference, date).

Links: `School.group` (nullable — `NULL` = standalone customer) and
`User.school_group`.

## Seed catalogue

`results.plans.DEFAULT_PLANS` seeds three group tiers, so the product is usable
immediately; they are ordinary catalogue rows and can be edited or disabled:

| Plan | Schools | Price | Cycle |
| --- | --- | --- | --- |
| Group Starter | 3 | KES 45,000 | per term |
| Group Growth | 10 | KES 120,000 | per term |
| Group Enterprise | Unlimited | KES 350,000 | yearly |

Prices must stay unique across active plans because the payment detector
matches by amount.

## Group staff access (head office, accountant, store, kitchen, teacher)

A login linked to a `SchoolGroup` works across every campus of that group with
the same screens a campus user gets.

### Roles in Group members

The **Group members** page (`/group/members/`) offers these login roles. The
head office picks the role, names a campus where the role needs one, and the
system creates the record the role needs — no second step.

| Role in Group members | Login role | Record created | Desk it opens |
| --- | --- | --- | --- |
| Group head office | `group_admin` | none — never tied to one school | Group Head Office (`/group/`) |
| Group accountant | `staff` | StaffRecord *Accountant* at the chosen campus | Group Accountant Dashboard (`/group/finance/`) |
| Group store manager | `staff` | StaffRecord *Store Manager* at the chosen campus | Group Store Overview (`/group/store/`) |
| Group chef | `staff` | StaffRecord *School Chef* at the chosen campus | Group Kitchen Overview (`/group/kitchen/`) |
| School admin | `admin` | none | School admin dashboard for that school |
| Staff | `staff` | StaffRecord at the chosen campus, with the staff role you pick — *Accountant* (bursar), *Secretary*, *Support Staff*, *Mentor* or *Herdsman* | Staff portal for that school |
| Teacher | `teacher` | Teacher record plus StaffRecord *Teacher* at the chosen campus | Teacher portal for that school |

Every role except **group head office** must name a campus: group accountant,
group store manager, group chef, school admin, staff and teacher. Their staff
or teacher record belongs to a real school in the group, and that record is
what opens their desk. The form refuses the save and says why when the campus
is empty. A group persona still works across the group: its overview covers
every campus, and the campus selector drills into one school.

Every new login must choose a new password on first sign-in. The head office
can reset a member's username or password, and turn sign-in on or off, from
the same page.

Teacher logins created before the Teacher record was added can lack that
record, so the teacher portal cannot find them. Fix them with a one-time,
safe command:

```bash
python manage.py backfill_group_teacher_records            # report only
python manage.py backfill_group_teacher_records --apply    # create them
python manage.py backfill_group_teacher_records --group "Group Of School" --apply
```

It prints each login it fixed (group, school, login handle) and a total, sets
the email to empty when another teacher already uses it, and is safe to run
again: a login that already has a record is skipped, and each login is saved
in its own transaction.

### What each persona sees

* **Group head (`group_admin`)** — opens the **Group Head Office** (`/group/`)
  with the whole-group overview, and the ordinary **School Admin Dashboard**
  scoped to the campus it is working in. It carries admin rights (students,
  staff, fees, accounting, ERP, library, transport) and the campus switcher in
  the header changes the data for every page.
* **Group accountant** (`role=staff` + StaffRecord role *Accountant* + group) —
  lands on the **Group Accountant Dashboard** (`/group/finance/`): billed,
  collected, outstanding, debtors and recent payments for every campus, one
  row per school and a *Accountant desk* link that opens that campus's
  Accountant Dashboard with the same rights its own accountant has. The
  finance gate recognises the accountant role even before an admin grants
  individual flags.
* **Group store manager** — lands on the **Store overview** (`/group/store/`):
  stock items, low and out-of-stock counts, open purchase orders and kitchen
  requests across the group, with a *Store desk* link per campus that opens
  that school's store with full store-manager rights.
* **Group chef** — lands on **Kitchen overview** (`/group/kitchen/`): meals
  served today, menus planned, requisitions awaiting approval and waste value
  per campus, with a *Kitchen* link per campus that opens that school's chef
  console with full chef rights.
* **Group teacher** — the **Teacher portal** opens for the campus that holds the
  teacher record.

## Group head office

`/group/` is the head-office dashboard. It keeps the top-bar **Scope** selector
(All campuses or one campus) and shows, for the whole group in one screen:
campuses against the seat allowance, students, teachers, attendance (last 30
days), mean score, fees collected and outstanding, a per-campus performance
table with status (**On track / Watch / Critical**), collection against billing
bars and a **Needs attention** list (attendance below 85%, overdue invoices,
large balances, results awaiting approval). Every figure is a grouped query, so
the page does not get slower as campuses are added.

The sidebar is the school-dashboard menu, extended group-wide, and every entry
carries the selected campus where the work is campus-level:

* **Collective pages** — `Group overview` (`/group/`), `Campuses`,
  `Group members` (`/group/members/`), `Group reports` (`/group/reports/`,
  printable), `Group audit` (`/group/audit/`), `Admissions`
  (`/group/students/`, every learner), `Teachers and Staff` (`/group/staff/`),
  `Academic Hub` (`/group/academics/`), `Attendance Overview`
  (`/group/attendance/`), `Accountant Dashboard` (`/group/finance/`,
  collections, debtors and recent payments), `Store overview`
  (`/group/store/`, stock and open orders) and `Kitchen overview`
  (`/group/kitchen/`, meals, menus, requests and waste).
* **Campus tools** — timetable, teacher attendance, payroll, accounts, ERP,
  library, transport, health, sports, communication, news, calendar, alumni,
  documents, help and settings open the chosen campus desk with `?campus=<id>`.
  A module the group plan does not include stays visible but locked (it opens
  the upgrade explanation, exactly like the school dashboard, never a login
  bounce), and the group head passes each module's own permission gate as a
  school admin would — but only while the login is really linked to a group.

The overview also carries the school dashboard's **campus quick actions**
(analytics, exam results, teacher records, attendance records, elections,
upload summary, exam approval). A campus selector on the card rewrites those
links, so the same seven buttons serve every campus. Below them sit the
portfolio charts — subject performance, performance trend, performance-level
distribution, top and weakest learners, fees collection, 30-day attendance and
teacher workload — all aggregated with grouped queries for the whole group or
for the scoped campus. Cards keep fixed chart heights and scroll their lists
internally, so adding campuses or learners cannot stretch or break the grid.

On any campus desk, a slim **Group head office** bar offers a campus selector
and a *Head office* link. Changing the campus reloads the same page for that
campus (the choice is validated against the group), so the head office can
drill from any page across every campus and back.

Non-head personas see only the desks they own: the group accountant gets the
overview, reports and the group finance desk; the store manager keeps the
store overview, reports and every campus store; the chef keeps the kitchen
overview, reports and every campus kitchen. Head office, accountant, store
manager and chef all carry the rights of the matching school role on the
campus they drill into.

The middleware (`results.middleware.GroupCampusMiddleware`) resolves the campus
from `?campus=<id>` (validated against the group), the session choice, the
login's own campus, then the group's first campus — and pins
`request.user.school` to it for that request only. A campus outside the group is
never honoured, so switching cannot reach another tenant. `group_campus_switch`
remembers the choice and sends the login straight to the chosen desk.

## Portfolio view

Control Tower → **Group Portfolio** (`/ceo/groups/`) is the single monitoring
screen for every group: its plan, **seats used against the plan allowance**
(campuses), students, teachers, **subscription revenue collected** (credited
`revenue` ledger rows booked against the group), expiry with days left, and
whether a group is expiring within 30 days or still has no plan. The KPI strip
and table footer total the whole portfolio. Per-group numbers are aggregated in
four queries, so the page does not slow down as groups are added. There is no
separate *School Groups* sidebar item; the portfolio is reached from the Add
School page's School Groups tab and from System Settings.

## Adding a school: standalone or group

The Add School form asks for the **billing arrangement** explicitly:

* **Standalone school** — a normal customer with its own plan and invoice; any
  group selection is ignored.
* **Group of schools** — the group picker appears and is required; the campus is
  attached to that group, inherits its paid plan and allowance, and gets no
  separate billing. The choice is validated *before* anything is written, so a
  missing group or a full allowance returns an error and creates no school.

## Group subscription payments

A group is billed like a school, but the invoice is issued against the group:

1. **Issue it** on the group page → *Invoices & automatic collection*.
   `SubscriptionInvoice.create_for_group()` writes an invoice whose
   `payment_reference` starts `GRP-…` and whose `school` is empty.
   Optionally enter a phone number and the same page sends the M-Pesa STK push.
2. **The customer pays** by STK prompt, paybill (quoting the reference) or bank
   transfer. The Daraja/KCB callback reaches
   `PaymentOrchestrator.handle_callback`, which resolves the attempt by
   `provider_reference` exactly as it does for a school.
3. **Settlement**: one cash→revenue double-entry is booked against the group
   (`LedgerEntry.group`, `school` empty), the invoice is marked paid, and
   `PlanDetector` resolves the invoice reference to the **group**.
4. **Activation**: `PlanActivator.activate_group()` validates the plan audience
   and campus allowance, then calls `apply_plan_to_group()`, which cascades the
   plan to every member school's subscription and module matrix in one
   transaction. One `PlanActivationLog` row records the payment (school empty,
   group set), each campus gets an in-app notification, and the group director
   receives the confirmation email + PDF invoice.

Renewals extend from the group's current expiry, duplicate callbacks are
idempotent, and a payment that would push the group past its plan's
`max_schools` is refused before any campus is changed. Unmatched attempts still
land in Control Tower → Pending Activations.

The manual *Plan & payment* form on the group page remains as an operational
override (bank slip recorded by hand); the normal path is the invoice above.

## Checks

`results/tests_groups.py` covers the plan/audience guardrail, the payment
cascade, the seat cap, immediate provisioning on join, detach, group-admin
scoping and rendering of every group screen plus System Settings.
