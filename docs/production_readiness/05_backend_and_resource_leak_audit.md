# 05 — Backend and Resource-Leak Audit

## 1. Scope and method

Static inspection of all Python modules plus runtime observation during the 1,762-test suite and 28-route probe. No long-running soak test or heap profiler was available, so leak conclusions are limited to code-level evidence and bounded-growth design choices.

## 2. Findings

| ID | Area | Finding | Severity | Status |
|---|---|---|---|---|
| RL-01 | Outbound HTTP | All 12 `requests.get/post` calls pass an explicit `timeout` (15–20 s); `urlopen` in library preview uses `timeout=5` | — | Verified safe |
| RL-02 | File handles | Mailgun attachments are opened per send and closed in a `finally`-style loop after the request | — | Verified safe |
| RL-03 | Token cache | Alumni Daraja OAuth token cached in a module dict with expiry refreshed 5 minutes early; bounded to one token | — | Verified safe |
| RL-04 | Worker memory | Gunicorn `max_requests=1000` + jitter 100 recycles workers, bounding slow growth | LOW | Verified configuration |
| RL-05 | Database connections | `conn_max_age=600` with `conn_health_checks=True`; SQLite uses a single process-local connection | — | Verified configuration |
| RL-06 | Unbounded querysets | Some Control Tower/audit pages operate on whole-school or whole-platform sets. `AuditLog` has no retention/pruning command and grows forever | MEDIUM | Open — see DB-06 |
| RL-07 | Presence/audit middleware | `ActiveUserMiddleware` and `AuditMiddleware` write on requests; frequency and table growth must be monitored | MEDIUM | Open — no production metrics |
| RL-08 | In-request integration work | Email/SMS outbox processing runs inline (`process_outbox(limit=10)`), so a slow provider consumes a request thread | MEDIUM | Bounded by limit and timeouts; no worker available |
| RL-09 | SQLite WAL | WAL files grow until checkpoint; no explicit checkpoint schedule | LOW | SQLite is dev/preview only |
| RL-10 | Temporary files | PDF/XLSX exports use in-memory `BytesIO`/buffers rather than temp files; no temp-file leak found | — | Verified safe |
| RL-11 | Browser listeners | Inline JS adds document-level listeners once per page load; no SPA router that would accumulate them | LOW | Not browser-tested |

## 3. Exceptions and error handling

- Broad `except Exception` blocks exist around integrations (email, SMS, payment callbacks) but they **log with `logger.exception`** and deliberately keep the user flow alive. This is correct for non-critical notifications; it must not be copied into payment authorisation.
- Payment callback handlers return an ACK even on invalid JSON (provider retry semantics). Invalid payloads are logged, not silently dropped.
- `django.request` ERROR logs are mailed to admins when the email backend is configured; otherwise they remain on stdout.
- No bare `except:` or `eval`/`exec`/`pickle.loads`/`yaml.load` was found in application code.

## 4. Concurrency and blocking

- No async worker or WebSocket server is deployed; all work is synchronous under Gunicorn `gthread`.
- External calls are bounded, but a provider outage can still occupy up to 20 seconds per request thread. With 2 workers × 4 threads this is a plausible saturation path under a payment-provider outage.
- Recommendation: move outbox processing to a scheduled command or a managed queue, and add circuit-breaker behaviour (skip provider for N minutes after repeated failures).

## 5. What was not verified

- No memory profile over thousands of requests; no RSS trend measurement.
- No production file-descriptor or connection-pool metrics.
- No concurrency/soak test (doc 14).
- No browser-side listener/timer audit (no browser session was used).
