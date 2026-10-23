"""Billing models: immutable ledger, payment attempts, invoices, automation.

Naming note: the school-fee ``results.Invoice`` model predates this module, so
subscription invoices are ``SubscriptionInvoice`` — fee flows are untouched.

``LedgerEntry`` is append-only double-entry accounting: every success creates
exactly two rows (debit + credit) inside one transaction and rows can never be
updated or deleted afterwards. ``School`` subscription fields remain the
denormalised read cache they have always been; SchoolSubscription stays the
source of truth for dates.
"""
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone


class LedgerEntry(models.Model):
    """One side of an immutable double-entry journal.

    Every financial movement creates exactly two rows — debit on one account,
    credit on another — inside a single transaction (see ``create_double_entry``).
    Rows are append-only: ``save()`` refuses updates and deletes are blocked by
    an override, so reversals are recorded as new entries instead.
    """

    ACCOUNTS = [
        ("accounts_receivable", "Accounts Receivable"),
        ("revenue", "Revenue"),
        ("cash_mpesa", "Cash — M-Pesa"),
        ("cash_kcb", "Cash — KCB Buni"),
        ("cash_stripe", "Cash — Stripe"),
        ("fee_income", "Fee Income"),
        ("refund_expense", "Refund Expense"),
        ("adjustment", "Adjustment"),
    ]
    REFERENCE_TYPES = [
        ("subscription", "Subscription"),
        ("fee_payment", "Fee Payment"),
        ("refund", "Refund"),
        ("adjustment", "Adjustment"),
    ]
    PAYMENT_METHODS = [
        ("mpesa_stk", "M-Pesa STK"),
        ("mpesa_c2b", "M-Pesa Paybill"),
        ("kcb_stk", "KCB Buni STK"),
        ("bank_transfer", "Bank Transfer"),
        ("stripe", "Stripe"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(
        "results.School", on_delete=models.PROTECT, related_name="ledger_entries",
        db_index=True,
    )
    account = models.CharField(max_length=32, choices=ACCOUNTS)
    debit_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    credit_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="KES")
    reference_type = models.CharField(max_length=24, choices=REFERENCE_TYPES)
    reference_id = models.CharField(max_length=64, blank=True)
    transaction_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    payment_method = models.CharField(max_length=24, choices=PAYMENT_METHODS, blank=True)
    description = models.TextField(blank=True)
    posted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="ledger_entries",
    )

    class Meta:
        ordering = ["-posted_at"]
        indexes = [
            models.Index(fields=["school", "posted_at"]),
            models.Index(fields=["account", "posted_at"]),
            models.Index(fields=["reference_type", "reference_id"]),
        ]

    def __str__(self):
        return f"{self.account} D{self.debit_amount}/C{self.credit_amount} {self.reference_type}"

    # ---- immutability ------------------------------------------------------
    def save(self, *args, **kwargs):
        if self.pk and LedgerEntry.objects.filter(pk=self.pk).exists():
            raise ValidationError("LedgerEntry is immutable — post a reversal entry instead.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("LedgerEntry is immutable — post a reversal entry instead.")

    # ---- double-entry factory ---------------------------------------------
    @classmethod
    def create_double_entry(cls, *, school, debit_account, credit_account, amount,
                            reference_type, reference_id, method="", transaction_id="",
                            description="", currency="KES", created_by=None):
        """Atomically create the debit and credit sides of one movement.

        Raises ValueError if the accounts are the same (a no-op movement) or
        the amount is not positive — money must never be booked to itself.
        """
        from decimal import Decimal, InvalidOperation

        try:
            amount = Decimal(str(amount)).quantize(Decimal("0.01"))
        except (InvalidOperation, TypeError):
            raise ValueError(f"Cannot book non-numeric amount: {amount!r}")
        if amount <= 0:
            raise ValueError("Double-entry amount must be positive.")
        if debit_account == credit_account:
            raise ValueError("Debit and credit accounts must differ.")

        base = dict(
            school=school, currency=currency, reference_type=reference_type,
            reference_id=str(reference_id or ""), payment_method=method or "",
            transaction_id=transaction_id or "", description=description or "",
            created_by=created_by,
        )
        with transaction.atomic():
            debit = cls.objects.create(
                account=debit_account, debit_amount=amount, credit_amount=0, **base)
            credit = cls.objects.create(
                account=credit_account, debit_amount=0, credit_amount=amount, **base)
        return debit, credit

    # ---- reconciliation helper --------------------------------------------
    @classmethod
    def transaction_ids_for(cls, month_start=None, month_end=None):
        qs = cls.objects.exclude(transaction_id="").values_list("transaction_id", flat=True)
        if month_start:
            qs = qs.filter(posted_at__gte=month_start)
        if month_end:
            qs = qs.filter(posted_at__lte=month_end)
        return set(qs)


class PaymentAttempt(models.Model):
    """The journey of one payment attempt, from initiation to settlement."""

    STATUS = [
        ("initiated", "Initiated"),
        ("pending", "Pending"),
        ("succeeded", "Succeeded"),
        ("failed", "Failed"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]
    PROVIDERS = [
        ("daraja", "M-Pesa (Daraja)"),
        ("kcb_buni", "KCB Buni"),
        ("stripe", "Stripe"),
    ]
    METHODS = [
        ("mpesa_stk", "M-Pesa STK"),
        ("mpesa_c2b", "M-Pesa Paybill"),
        ("kcb_stk", "KCB Buni STK"),
        ("bank_transfer", "Bank Transfer"),
        ("stripe", "Stripe"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    school = models.ForeignKey(
        "results.School", on_delete=models.PROTECT, related_name="payment_attempts",
        db_index=True,
    )
    invoice = models.ForeignKey(
        "SubscriptionInvoice", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payment_attempts",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=8, default="KES")
    payment_method = models.CharField(max_length=24, choices=METHODS, default="mpesa_stk")
    provider = models.CharField(max_length=24, choices=PROVIDERS, default="daraja")
    status = models.CharField(max_length=16, choices=STATUS, default="initiated", db_index=True)
    provider_reference = models.CharField(max_length=128, blank=True, default="", db_index=True)
    provider_response = models.JSONField(default=dict, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    initiated_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    retry_count = models.IntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=128, unique=True)
    meta = models.JSONField(default=dict, blank=True)
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="payment_attempts",
    )

    class Meta:
        ordering = ["-initiated_at"]
        indexes = [
            models.Index(fields=["school", "-initiated_at"]),
            models.Index(fields=["status", "-initiated_at"]),
        ]

    def __str__(self):
        return f"{self.school_id} {self.payment_method} {self.amount} {self.status}"


class PaymentProviderConfig(models.Model):
    """Orchestration config for one payment provider (credentials included)."""

    TYPES = [
        ("mobile_money", "Mobile Money"),
        ("bank", "Bank"),
        ("card", "Card"),
    ]

    name = models.CharField(max_length=32, unique=True)
    display_name = models.CharField(max_length=80)
    provider_type = models.CharField(max_length=20, choices=TYPES, default="mobile_money")
    is_active = models.BooleanField(default=True)
    priority = models.IntegerField(default=100, help_text="Lower = tried first.")
    config = models.JSONField(default=dict, blank=True)
    supported_currencies = models.JSONField(default=list)
    supports_recurring = models.BooleanField(default=False)
    supports_refunds = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["priority", "name"]

    def __str__(self):
        return self.display_name or self.name

    @property
    def masked_config(self):
        """Config safe to render in a UI: secret-ish values get masked."""
        secrets = {"consumer_key", "consumer_secret", "passkey", "api_key",
                   "secret_key", "password", "token"}
        out = {}
        for key, value in (self.config or {}).items():
            if key in secrets and value:
                shown = str(value)
                out[key] = shown[:3] + "*" * max(4, len(shown) - 3)
            else:
                out[key] = value
        return out


class SubscriptionInvoice(models.Model):
    """A subscription invoice for one school + plan + billing cycle.

    Distinct from ``results.Invoice`` (student fees). ``payment_reference``
    embeds school/plan/epoch so M-Pesa AccountReference and KCB invoiceNumber
    can both carry it, and the detector can resolve a callback in one lookup.
    """

    STATUS = [
        ("draft", "Draft"),
        ("sent", "Sent"),
        ("paid", "Paid"),
        ("overdue", "Overdue"),
        ("void", "Void"),
    ]
    CYCLES = [
        ("monthly", "Monthly"),
        ("per_term", "Per Term"),
        ("yearly", "Yearly"),
    ]

    invoice_number = models.CharField(max_length=32, unique=True)
    payment_reference = models.CharField(max_length=64, unique=True, db_index=True)
    school = models.ForeignKey(
        "results.School", on_delete=models.PROTECT, related_name="subscription_invoices",
        db_index=True,
    )
    plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="subscription_invoices",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=8, default="KES")
    billing_cycle = models.CharField(max_length=12, choices=CYCLES, default="monthly")
    status = models.CharField(max_length=12, choices=STATUS, default="draft", db_index=True)
    issued_at = models.DateTimeField(auto_now_add=True)
    due_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    description = models.TextField(blank=True)
    line_items = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-issued_at"]
        indexes = [models.Index(fields=["school", "-issued_at"])]

    def __str__(self):
        return f"{self.invoice_number} — {self.school_id} ({self.status})"

    # ---- factories ---------------------------------------------------------
    @classmethod
    def _next_number(cls):
        year = timezone.now().year
        prefix = f"INV-{year}-"
        last = (
            cls.objects.filter(invoice_number__startswith=prefix)
            .order_by("-invoice_number").values_list("invoice_number", flat=True).first()
        )
        seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{seq:05d}"

    @classmethod
    def create_for(cls, *, school, plan, amount=None, currency="KES", cycle=None,
                   due_days=7, description=""):
        """Build a sent-state invoice with a unique embedded payment reference.

        Retries on the (per-second) timestamp reference colliding — two
        invoices for the same school+plan inside the same second are rare but
        legal (e.g. bulk imports).
        """
        cycle = cycle or plan.billing_cycle
        cycle = {"term": "per_term", "quarterly": "per_term"}.get(cycle, cycle)
        amount = amount if amount is not None else plan.price
        from decimal import Decimal as D
        amount = D(str(amount)).quantize(D("0.01"))
        from django.db import IntegrityError
        for attempt in range(5):
            reference = f"SUB-{school.pk}-{plan.pk}-{int(timezone.now().timestamp() * 1000)}"
            try:
                with transaction.atomic():
                    return cls.objects.create(
                        invoice_number=cls._next_number(),
                        payment_reference=reference,
                        school=school,
                        plan=plan,
                        amount=amount,
                        currency=currency,
                        billing_cycle=cycle,
                        status="sent",
                        due_at=timezone.now() + timedelta(days=due_days),
                        description=description or f"{plan.name} plan — {cycle.replace('_', ' ')}",
                        line_items=[{
                            "label": plan.name,
                            "qty": 1,
                            "unit_amount": str(amount),
                            "total": str(amount),
                        }],
                    )
            except IntegrityError:
                if attempt == 4:
                    raise
                continue

    def mark_paid(self, transaction_id=""):
        if self.status != "paid":
            self.status = "paid"
            self.paid_at = timezone.now()
            self.save(update_fields=["status", "paid_at"])


class PendingActivation(models.Model):
    """A payment that could not be auto-matched — resolved by the Control Tower."""

    STATUS = [("pending", "Pending"), ("resolved", "Resolved"), ("rejected", "Rejected")]

    school = models.ForeignKey(
        "results.School", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="pending_activations",
    )
    plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="pending_activations",
    )
    invoice = models.ForeignKey(
        SubscriptionInvoice, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="pending_activations",
    )
    raw_payload = models.JSONField(default=dict)
    provider = models.CharField(max_length=32, blank=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS, default="pending", db_index=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="resolutions",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Pending {self.provider} {self.amount} ({self.status})"


class PlanActivationLog(models.Model):
    """Immutable audit trail of every automated plan activation."""

    school = models.ForeignKey(
        "results.School", on_delete=models.PROTECT, related_name="activation_logs",
    )
    plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True,
        related_name="activation_logs",
    )
    invoice = models.ForeignKey(
        SubscriptionInvoice, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="activation_logs",
    )
    payment_attempt = models.ForeignKey(
        PaymentAttempt, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="activation_logs",
    )
    activated_by = models.CharField(max_length=64, default="system")
    previous_plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="previous_activations",
    )
    previous_expiry = models.DateTimeField(null=True, blank=True)
    new_expiry = models.DateTimeField()
    amount_paid = models.DecimalField(max_digits=12, decimal_places=2)
    payment_method = models.CharField(max_length=24, blank=True)
    activated_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-activated_at"]

    def __str__(self):
        return f"{self.school_id} → {self.plan} ({self.activated_at:%Y-%m-%d})"


class UpgradeDowngrade(models.Model):
    """One row per plan upgrade/downgrade decision (proration + scheduling).

    Upgrades are charged prorated immediately; downgrades are scheduled for
    the end of the current billing cycle and applied by the daily task.
    """

    class Direction(models.TextChoices):
        UPGRADE = "upgrade", "Upgrade"
        DOWNGRADE = "downgrade", "Downgrade"

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="plan_changes",
        db_index=True,
    )
    direction = models.CharField(max_length=12, choices=Direction.choices)
    from_plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True,
        related_name="changes_from",
    )
    to_plan = models.ForeignKey(
        "results.SubscriptionPlan", on_delete=models.SET_NULL, null=True,
        related_name="changes_to",
    )
    prorated_credit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount_charged = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    scheduled_for = models.DateField(null=True, blank=True)
    applied = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    applied_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.school_id} {self.direction} → {self.to_plan}"

    @classmethod
    def record(cls, **kwargs):
        return cls.objects.create(**kwargs)


class KcbBuniSettings(models.Model):
    """KCB Buni collection settings (Control Tower singleton).

    Where the platform owner receives school subscription payments: the
    settlement account (bank account / paybill / till) plus the Buni API
    credentials entered in Control Tower → System Settings → Integrations.
    Secrets are encrypted at rest (same Fernet scheme as WhatsAppSettings);
    the billing adapter resolves them as a fallback after config JSON and
    environment variables, so values entered in the UI go live immediately.
    """

    ENVIRONMENT_CHOICES = [
        ("uat", "UAT (testing)"),
        ("production", "Production"),
    ]
    ACCOUNT_CHOICES = [
        ("bank_account", "Bank account"),
        ("paybill", "Paybill"),
        ("till", "Till / Poshi"),
    ]

    enabled = models.BooleanField(
        default=False,
        help_text="Offer KCB Buni STK push as a payment option for schools.",
    )
    environment = models.CharField(
        max_length=20, choices=ENVIRONMENT_CHOICES, default="uat"
    )

    # Settlement — where the collected school payments land.
    account_kind = models.CharField(
        max_length=20, choices=ACCOUNT_CHOICES, default="bank_account"
    )
    account_number = models.CharField(
        max_length=40, blank=True,
        help_text="Bank account / paybill / till number receiving the funds.",
    )
    bank_name = models.CharField(
        max_length=120, blank=True, help_text="e.g. KCB Bank Kenya"
    )

    merchant_code = models.CharField(
        max_length=60, blank=True,
        help_text="KCB Buni merchant code (carried on every STK push).",
    )

    # Buni API credentials — encrypted at rest via set_/get_ helpers.
    consumer_key_encrypted = models.TextField(blank=True)
    consumer_secret_encrypted = models.TextField(blank=True)
    api_key_encrypted = models.TextField(blank=True)

    # Optional endpoint overrides (defaults come from the adapter by env).
    api_base = models.URLField(max_length=200, blank=True)
    stk_path = models.CharField(max_length=200, blank=True)
    callback_url = models.URLField(max_length=300, blank=True)

    updated_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kcb_settings_updated",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "KCB Buni settings"

    def __str__(self):
        return "KCB Buni Settings"

    @classmethod
    def load(cls):
        """Return the singleton row, creating it on first access."""
        obj = cls.objects.first()
        return obj or cls.objects.create()

    # -- encrypted secrets -------------------------------------------------
    def _set_secret(self, field, raw):
        from modules.sms.crypto import encrypt_secret
        setattr(self, field, encrypt_secret(raw) if raw else "")

    def _get_secret(self, field):
        from modules.sms.crypto import decrypt_secret
        return decrypt_secret(getattr(self, field)) if getattr(self, field) else ""

    def set_consumer_key(self, raw):
        self._set_secret("consumer_key_encrypted", raw)

    def set_consumer_secret(self, raw):
        self._set_secret("consumer_secret_encrypted", raw)

    def set_api_key(self, raw):
        self._set_secret("api_key_encrypted", raw)

    @property
    def consumer_key(self):
        return self._get_secret("consumer_key_encrypted")

    @property
    def consumer_secret(self):
        return self._get_secret("consumer_secret_encrypted")

    @property
    def api_key(self):
        return self._get_secret("api_key_encrypted")

    @property
    def is_configured(self):
        """Enough to attempt a collection: merchant code + at least one auth.

        Falls back to KCB_* environment variables (deployment-level secrets)
        so a panel that only fills the merchant code still counts as
        configured when the keys live in the environment.
        """
        import os

        merchant = self.merchant_code or os.environ.get("KCB_MERCHANT_CODE", "")
        auth = (
            self.api_key or os.environ.get("KCB_API_KEY", "")
            or (
                (self.consumer_key and self.consumer_secret)
                or (
                    os.environ.get("KCB_CONSUMER_KEY", "")
                    and os.environ.get("KCB_CONSUMER_SECRET", "")
                )
            )
        )
        return bool(merchant and auth)

    def effective_config(self):
        """Config-dict shape consumed by the KCB adapter.

        Environment picks sensible endpoint defaults (UAT uses Buni's
        documented MpesaExpress path); explicit overrides win.
        """
        if self.environment == "uat":
            defaults = {
                "api_base": "https://uat.buni.kcbgroup.com",
                # WSO2 gateway resource (probed live): version context alone
                # returns 404 — the STK resource is /stkpush.
                "stk_path": "/mm/api/request/1.0.0/stkpush",
            }
        else:
            defaults = {}
        cfg = {
            "environment": "production" if self.environment == "production" else "uat",
            "merchant_code": self.merchant_code,
            "consumer_key": self.consumer_key,
            "consumer_secret": self.consumer_secret,
            "api_key": self.api_key,
            "callback_url": self.callback_url,
        }
        cfg.update({k: v for k, v in defaults.items() if v})
        if self.api_base:
            cfg["api_base"] = self.api_base
        if self.stk_path:
            cfg["stk_path"] = self.stk_path
        return {k: v for k, v in cfg.items() if v}
