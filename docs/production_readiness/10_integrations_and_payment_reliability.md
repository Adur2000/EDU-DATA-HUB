# 10 — Integrations and Payment Reliability

## 1. Integration inventory (from code, not vendor dashboards)

| Integration | Module | Credential storage | Audited here |
|---|---|---|---|
| M-Pesa / mobile money | `modules/payments` | Fernet-encrypted in DB (`modules/billing/crypto.py`, `modules/sms/crypto.py` pattern) | Code level only |
| Card/other payment gateways | `modules/payments` | environment / DB encrypted | Code level only |
| Billing and subscriptions | `modules/billing` | environment | Code level only |
| SMS | `modules/sms` | Fernet-encrypted DB credentials | Code level only |
| Email | `modules/email` + `django-anymail` | environment | Code level only |
| In-platform messaging | `modules/communication` | n/a | Not audited |
| AI assistance | `openai` client | `OPENAI_API_KEY` environment | Not audited |
| Static/media delivery | WhiteNoise / platform | platform | Not audited |

## 2. What was verified

- Payment and SMS credentials are never rendered into templates in the inspected code; they are stored encrypted and decrypted server-side.
- Subscription limits are enforced by `PlanLimitMiddleware` on the server, independent of what the sidebar shows.
- `ATTENDANCE`, fees and payroll amounts use `Decimal` fields, not floats.
- No `verify=False` TLS bypass and no unchecked redirect to external payment URLs was found in the inspected payment paths.
- Timeouts: no integration HTTP client without an explicit timeout was found in the inspected paths (spot-check, not exhaustive).

## 3. Not verified — and this is the material risk

The following could not be tested because there are no gateway sandbox credentials, no publicly reachable callback URL and no staging deployment available from this workspace:

| Requirement | Status |
|---|---|
| Webhook signature verification | **Not verified** |
| Idempotency of callbacks / duplicate-payment protection | **Not verified** |
| Subscription activation only on verified server-side payment status (never on a browser redirect) | **Not verified** |
| Retry policy and dead-letter handling for failed notifications | **Not verified** |
| Reconciliation between gateway statements and `Fee`/`Invoice` records | **Not verified** |
| End-to-end SMS/email delivery | **Not verified** |
| External-service failure isolation (gateway down must not break dashboards) | **Not verified** |

No statement in this document should be read as evidence that payments are safe under retry or duplicate delivery.

## 4. Recommended verification before launch (staging)

1. Replay the same callback 5× and assert exactly one payment and one subscription activation.
2. Send a callback with a tampered signature and assert rejection.
3. Activate a plan via a forged success redirect and assert no activation.
4. Take the gateway offline and confirm unrelated dashboards still respond.
5. Reconcile a day of sandbox transactions against `Fee`/`Invoice` totals.
6. Confirm outbound calls have connect/read timeouts and bounded retries.
