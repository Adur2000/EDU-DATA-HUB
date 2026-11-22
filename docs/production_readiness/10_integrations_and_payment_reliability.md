# 10 — Integrations and Payment Reliability

## 1. Integration inventory

| Integration | Direction | Call sites | Timeout | Retry / idempotency | Authentication |
|---|---|---|---|---|---|
| Safaricom Daraja (M-Pesa) | outbound + callback | `modules/payments/providers.py`, `modules/billing/services/providers/daraja.py`, `modules/alumni/services.py` | 20 s (token 15 s, STK 30 s) | Idempotent settlement by checkout/reference | OAuth consumer key/secret; callback unsigned |
| KCB Buni | outbound + callback | `modules/billing/services/providers/kcb.py` | 20–30 s | Reference matching in orchestrator | Control Tower credentials, encrypted at rest |
| Celcom Africa SMS | outbound | `modules/sms/providers.py` | 20 s | Status code checked; failures logged, not retried automatically | Encrypted DB credentials |
| Resend (Anymail) | outbound | Django email backend | provider default | Email idempotency key (unique, DB-indexed) | `RESEND_API_KEY` |
| Mailgun API | outbound | `modules/email/providers.py` | 20 s | Same email outbox/idempotency key | DB credentials |
| SMTP | outbound | `modules/email/providers.py` | configured by Django | Same | DB credentials |
| Email provider webhook | inbound | `modules/email/views.py` | n/a | Suppression is idempotent (`get_or_create`) | Token only if `EMAIL_WEBHOOK_TOKEN` set |
| WhatsApp Cloud API | outbound + webhook | `modules/communication/whatsapp.py`, `whatsapp_views.py` | 15 s | Message log | Bearer token; `X-Hub-Signature-256` verified when `WHATSAPP_APP_SECRET` set |
| La Suite Meet | outbound (JWT) | meeting services | SDK/HTTP default | n/a | API key/secret, optional |
| OpenAI | outbound | curriculum RAG | SDK default | n/a | `OPENAI_API_KEY`, optional |
| GPS device ingest | inbound | `modules/transport/views.py` | n/a | Appends `VehiclePosition`, upserts location | Shared token only if `GPS_DEVICE_TOKEN` set |

## 2. Verified controls

- **All 12 outbound `requests` calls pass an explicit timeout** (15–30 seconds). No unbounded HTTP call exists in application code.
- Payment settlement is centralised in `PaymentOrchestrator.handle_callback`, which matches a provider reference to a `PaymentAttempt` and is idempotent under duplicate callbacks.
- Fee payments and subscription payments share the Daraja endpoint but cannot cross-match: fee settlement looks for fee records, billing looks for `PaymentAttempt` rows.
- Email delivery has a unique `idempotency_key` (`db_index=True`), preventing duplicate receipts on retries or duplicate signals.
- Email suppression (`EmailSuppression.get_or_create`) makes bounce/complaint handling idempotent.
- WhatsApp webhook signatures use constant-time `hmac.compare_digest` when a secret is configured.
- Provider failures in notification paths are caught and logged; they do not crash fee saving or messaging.
- Payment callbacks always ACK 200 so providers stop retrying, while errors are logged for reconciliation.

## 3. Open risks

| ID | Risk | Severity | Recommendation |
|---|---|---|---|
| INT-01 | Daraja/KCB callbacks are unauthenticated and unsigned; settlement trusts the payload | MEDIUM | Verify transaction status through the provider query API before finalising, or restrict by provider egress |
| INT-02 | Email and GPS webhooks fail open when their token env var is unset | MEDIUM | Set secrets in production, then make the code fail closed |
| INT-03 | Outbox processing happens inside the request thread | MEDIUM | Move to a scheduled command/worker; cap work per request |
| INT-04 | No automatic retry/backoff for failed SMS/email beyond the next outbox run | LOW | Add bounded retries with backoff and a dead-letter state |
| INT-05 | No circuit breaker: a 20 s provider timeout can occupy all gunicorn threads during an outage | MEDIUM | Add a short-lived circuit breaker keyed by provider |
| INT-06 | Payment reconciliation reporting is not verified against a live provider | MEDIUM | Run sandbox end-to-end tests (STK success, cancel, timeout, duplicate callback) |
| INT-07 | No alerting on callback failures or settlement mismatches | MEDIUM | Emit metrics/alerts for failed callbacks and unmatched payments |

## 4. Payment integrity assessment

- No subscription is activated from a browser redirect; activation requires a stored, matched attempt/callback.
- Amounts are compared during settlement (provider amount vs expected amount) in the orchestrator; this was inspected, not changed.
- Duplicate callback handling is idempotent.
- Financial values use `DecimalField`, not floats.

**Not verified:** no live or sandbox transaction was executed in this audit; no credentials or provider access were available. Duplicate-charge behaviour under real network retries therefore remains unproven in this environment.

## 5. Test coverage

Existing suites: `modules.payments.tests`, `modules.billing.tests`, `modules.sms.tests`, `modules.email.tests`, `modules.communication.tests`, `modules.transport.tests`. After adding the missing `cryptography` dependency, the SMS/email/billing/payments suites run **145 tests, all passing**.
