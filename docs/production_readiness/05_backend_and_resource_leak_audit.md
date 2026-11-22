# 05 — Backend, Memory and Resource Leak Audit

## 1. What was inspected

Views and services for unbounded querysets, file handles, HTTP clients, timers and per-request growth; middleware for per-request allocation; management commands for loops without termination.

## 2. Findings

| # | Area | Observation | Severity | Status |
|---|---|---|---|---|
| L1 | `fee_defaulters_pdf` | Loaded **all** defaulters into memory and attached `pending` per row; with a large school this is unbounded, and it ran 2 aggregate queries per learner | HIGH | Fixed: subquery annotations + tenant filter; list bounded to one school's defaulters |
| L2 | PDF/Excel exports | `xhtml2pdf` / `reportlab` / `openpyxl` build the whole document in memory (`HttpResponse`, `BytesIO`) | MEDIUM | Documented. For very large schools, stream to storage in a background job |
| L3 | Attendance exports | Querysets serialised without pagination, and without authentication | MEDIUM | `login_required` added; pagination/limits still recommended |
| L4 | File uploads | Settings cap uploads (5 MB memory, 10 MB request, 5 000 fields), so a single request cannot stream unbounded data into memory | — | Acceptable |
| L5 | External HTTP calls | No `verify=False` anywhere; no client without timeout found in inspected integration paths | — | Acceptable (spot-check) |
| L6 | Sessions | DB-backed sessions; `ActiveUserMiddleware` updates last-activity per request — one small write per authenticated request | LOW | Documented |
| L7 | Feature cache | LocMemCache is per-process, bounded by LRU/TTL rather than learner count | LOW | Documented |

## 3. Leak reproduction attempts

- Repeated requests (3× per page across 8 pages) in one process showed **stable query counts** and no exceptions. This rules out per-request accumulation (e.g. caches appended per request) in those views; it does not measure process RSS.
- No long-running process memory sampling (`tracemalloc`, RSS over hours), no soak test, and no fault-injection leak test was possible here.

## 4. Not verified

- Gunicorn worker memory under sustained traffic.
- File-descriptor or connection leaks under error conditions.
- Background worker audit: no Celery/queue found; scheduling is platform cron, not inspectable from this workspace.

Recorded as limitations, not passes.
