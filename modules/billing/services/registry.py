"""Adapter registry — maps PaymentProviderConfig rows to adapter instances.

The orchestrator works exclusively through this registry, so views and tasks
never import a concrete adapter (the "never call Daraja/KCB directly" rule).
"""
from ..models import PaymentProviderConfig
from .providers.base import PaymentAdapterError, PaymentProviderInterface
from .providers.daraja import DarajaAdapter
from .providers.kcb import KcbBuniAdapter
from .providers.stripe import StripeAdapter

ADAPTER_CLASSES = {
    DarajaAdapter.code: DarajaAdapter,
    KcbBuniAdapter.code: KcbBuniAdapter,
    StripeAdapter.code: StripeAdapter,
}


def get_adapter(config_row):
    """Instantiate the adapter for a PaymentProviderConfig row."""
    cls = ADAPTER_CLASSES.get(config_row.name)
    if not cls:
        raise PaymentAdapterError(f"No adapter registered for provider '{config_row.name}'.")
    return cls(config_row)


def get_adapter_by_name(name):
    """Adapter for a named provider.

    A PaymentProviderConfig row is preferred; when none exists yet (fresh
    installs, demos) a transient config is synthesized so the callback can
    still be translated neutrally — payments only settle against a real
    PaymentAttempt row, so this cannot fabricate money.
    """
    row = PaymentProviderConfig.objects.filter(name=name, is_active=True).first()
    if row is None:
        from types import SimpleNamespace

        row = SimpleNamespace(name=name, config={})
    return get_adapter(row)
