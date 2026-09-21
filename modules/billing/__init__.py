"""Billing & Payments — production-grade payment ledger + plan automation.

Single source of truth for subscription money movement:

    Invoice → PaymentOrchestrator → provider adapter → callback
        → LedgerEntry (double-entry) → PlanDetector → PlanActivator
        → async email + PDF → PlanLimitMiddleware enforcement

All financial events live in the immutable LedgerEntry (double-entry); the
existing School subscription fields stay as a denormalised read cache.
"""
