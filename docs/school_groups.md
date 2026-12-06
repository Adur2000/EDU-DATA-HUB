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

## Checks

`results/tests_groups.py` covers the plan/audience guardrail, the payment
cascade, the seat cap, immediate provisioning on join, detach, group-admin
scoping and rendering of every group screen plus System Settings.
