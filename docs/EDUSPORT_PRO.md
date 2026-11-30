# EduSport Professional — audit, architecture and delivery plan

This document records what the codebase already does, what this change added, and
what the remaining phases of the EduSport Professional brief still need. It is
deliberately honest: nothing is listed as delivered unless it works end to end.

## 1. The existing system (audit)

| Area | Status before this change | Notes |
| --- | --- | --- |
| Multi-tenant organisations (`modules/edusport`) | **Works** | `SportsOrganisation` (13 org types, parent hierarchy), memberships with roles, invitations, branding, settings, audit log, organisation switcher, subscription/plan/entitlements, Control Tower, school activation by code + secret. |
| Tenant isolation | **Works** | `org_access` decorator resolves the tenant server-side, checks membership, school entitlement bridge, plan features and status. Panels re-scope every queried row by organisation/school (`panels.scoped`). |
| Sports engine (`modules/sports`) | **Works** | Teams, squad members, matches, lineups, matchday squad planner, match events, tournaments (knockout/league), certificates + public verification, clubs, events, facilities + bookings, equipment + checkouts, scouting, parent feedback. |
| Competition management | **Partial** | Only knockout or single league; no groups, no round-robin fixture generation, no result approval, no official/live split, no group→knockout progression. Standings came from `Match` rows and were football-only. |
| Athlete registry | **Partial** | Athletes are `TeamMember` → `results.Student`. No independent athlete profile for clubs/federations, no passport, no transfer history. |
| Matchday | **Partial** | Squad planner + football events. No per-sport scoring engine, no live centre beyond football, no result verification workflow. |
| Facilities / equipment | **Works (basic)** | Registry, bookings, checkouts, maintenance flags. No utilisation analytics or work orders. |
| Finance / transport / welfare / public portal / analytics | **Missing** | No sports finance ledger, no sports transport, no medical/welfare records, no public competition pages, no analytics dashboards. |

### Duplication and risk findings

* `Match` is single-sided (`team` + `opponent` text), so it cannot represent a
  neutral fixture between two participating organisations. The competition
  engine therefore owns its own `TournamentMatch` fixtures — not a second match
  store, but the bracket/league layer that already existed.
* `standings()` in `modules/sports/services.py` assumed football points and one
  team per row. It remains for legacy team pages; the new engine uses
  `modules/sports/competition.py`.
* Medical, guardian and minor-consent data do not exist yet, so there is no
  privacy exposure — but also no welfare module.

## 2. What this change delivers

### 2.1 Sports registry (`modules/sports/registry.py`)

22 sports with their own rules: squad size, starters, periods, period length,
whether draws are allowed, positions and officials, plus a scoring model
(`goals`, `sets`, `points`, `runs`, `tries`, `timed`, `frames`). Competition
rows store `ruleset_version`, so a future rule change never rewrites history.

### 2.2 Competition engine (`modules/sports/competition.py`)

* Formats: single round robin, double round robin, single-elimination knockout,
  groups only, groups → knockout.
* Deterministic draws using the circle method (round robin) and seeded snake
  groups; byes advance automatically; a draw is generated once and never
  overwrites played fixtures.
* `TournamentMatch` now records stage (league/group/knockout), group, kickoff,
  venue, both entries (so visiting sides work), and a result workflow:
  `scheduled → submitted → approved` (plus `disputed`).
* **Official standings use approved results only.** A live preview
  (`official=False`) can show submitted scores without moving the table.
* Points for win/draw/loss are per competition. Tie-breaks: points, goal
  difference, goals for, name.
* Knockout ties must be decisive; approving a tie writes the winner into the
  next round and completes the competition when the final is approved.
* Group → knockout refuses to start until every group result is approved, then
  seeds qualifiers into the bracket.

### 2.3 Competition centre UI

* `?panel=tournaments` — competition cards with progress, KPI strip and a create
  form (name, sport, format, season, age, gender, groups, qualifiers, venue).
* `?panel=competition&competition=<id>` — participants, per-group or league
  table with form guide and qualification shading, knockout bracket, fixtures
  with inline score entry and one-click approval, publish/unpublish, "start
  knockout" for group formats.
* All writes go through tenant-scoped panel actions, are permission-checked and
  audit-logged.

### 2.4 Dashboard (Command Centre)

Rebuilt to the reference layout: KPI strip (teams, players, games, venues),
Upcoming games, Standings, Recent results, Competitions with real progress, and
alerts. Standalone clubs/federations now read their own engine rows instead of
being told they need a school link.

### 2.5 Branding

The EduSport landing hero uses a stadium photograph with the navy/blue brand
gradient. Design tokens (navy sidebar, blue primary, emerald/amber/red status)
are unchanged and shared with the existing Sports & Clubs pages.

## 3. Verification

* `manage.py test modules.sports modules.edusport` → **181 tests, OK**.
* New suites: `modules/sports/tests_competition.py` (14 tests: draws, points
  rules, approval gating, live vs official, knockout byes/progression,
  group qualification) and `modules/edusport/tests_competition_ui.py`
  (4 tests: full league workflow through the workspace, knockout progression,
  cross-tenant refusal, publish toggle).
* Visual check at 1440 px on a seeded standalone club: dashboard, competition
  centre, league table and knockout bracket render without horizontal overflow.

## 4. Delivered phases

All seven phases below are implemented on top of the competition engine.

1. **Athlete registry for non-students** — `sports.Athlete` with membership
   number, guardian/consent, minors flag, affiliations and transfers; school
   athletes can still link a `results.Student`. Panel: `?panel=registry`.
2. **Sport-specific live scoring** — `LiveMatch` + append-only `ScoreEvent`
   per scoring mode (sets/points/runs/timed), scoreboard panel (`?panel=live`),
   offline localStorage queue with `client_event_id` idempotency, undo replay
   and finish-to-submit for approval.
3. **Officials & appointments** — `Official` and `MatchAppointment` registry,
   confirmation/decline/completion and match fees. Panel: `?panel=officials`.
4. **Training & welfare** — `TrainingSession` with planned load and attendance,
   `WelfareRecord` for injury/illness/consent with restricted notes and
   return-to-play. Panel: `?panel=training`.
5. **Finance & transport** — `SportsTransaction` ledger and `MpesaMessage`
   import/auto-reconciliation (`?panel=sports_finance`); `TransportTrip` planning
   with drivers, seats, cost and status (`?panel=transport`).
6. **Public portal** — login-free `/edusport/public/<org-slug>/` pages showing
   only `published` competitions, approved results, tables and brackets.
7. **Analytics & AI assistance** — participation, competition, finance and
   welfare analytics plus rule-based advisory insights (`?panel=insights`);
   advice never approves results or makes medical decisions.

## 5. How to extend safely

* New sport: add an entry to `registry.SPORTS` and bump `RULESET_VERSION`.
* New format: add to `Tournament.FORMAT_CHOICES`, `registry.FORMATS`, and a
  branch in `competition.generate_draw`.
* New panel: register a builder in `panels.BUILDERS`, map its entitlement in
  `PANEL_FEATURES`, add a sidebar `NavItem`, and (for writes) an action in
  `panel_actions.ACTIONS`.
* Every new queryset must go through `panels.scoped` (or `tournament__organisation`
  for `TournamentMatch`, which has no direct organisation column); every write
  must record an audit entry.
