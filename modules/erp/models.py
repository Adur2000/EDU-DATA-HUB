"""
Module 1: Advanced School ERP (Operations & Inventory)
Extends the existing results app Store/HR/Asset models with:
- Purchase Orders & Supplier management
- Stock Alerts
- Staff Performance Reviews
- Exit Requests
- Depreciation schedules
"""
from django.db import models
from django.utils import timezone
from decimal import Decimal


# ─── SUPPLIERS (enhanced) ────────────────────────────────────────────────────

class Supplier(models.Model):
    CATEGORY_CHOICES = [
        ("stationery", "Stationery & Books"),
        ("food", "Food & Kitchen"),
        ("lab", "Lab Equipment"),
        ("it", "IT & Electronics"),
        ("furniture", "Furniture & Fixtures"),
        ("uniforms", "Uniforms & Clothing"),
        ("maintenance", "Maintenance & Repairs"),
        ("other", "Other"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="erp_suppliers"
    )
    name = models.CharField(max_length=200)
    contact_person = models.CharField(max_length=150, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default="other")
    tax_id = models.CharField(max_length=100, blank=True, help_text="KRA PIN / VAT number")
    payment_terms = models.CharField(
        max_length=100, blank=True, help_text="e.g. Net 30, Cash on Delivery"
    )
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


# ─── PURCHASE ORDERS ─────────────────────────────────────────────────────────

class PurchaseOrder(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("submitted", "Submitted"),
        ("approved", "Approved"),
        ("received", "Received"),
        ("cancelled", "Cancelled"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="purchase_orders"
    )
    po_number = models.CharField(max_length=50, unique=True)
    supplier = models.ForeignKey(
        Supplier, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="purchase_orders"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft")
    order_date = models.DateField(default=timezone.now)
    expected_delivery = models.DateField(null=True, blank=True)
    delivery_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True,
        related_name="purchase_orders_created"
    )
    approved_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="purchase_orders_approved"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-order_date"]

    def __str__(self):
        return f"PO-{self.po_number} ({self.get_status_display()})"

    @property
    def total_amount(self):
        return sum(i.line_total for i in self.items.all())

    def save(self, *args, **kwargs):
        if not self.po_number:
            last = PurchaseOrder.objects.filter(school=self.school).count()
            self.po_number = f"{self.school.code}-PO-{last + 1:04d}"
        super().save(*args, **kwargs)


class PurchaseOrderItem(models.Model):
    order = models.ForeignKey(
        PurchaseOrder, on_delete=models.CASCADE, related_name="items"
    )
    item_name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    quantity_ordered = models.PositiveIntegerField()
    quantity_received = models.PositiveIntegerField(default=0)
    unit = models.CharField(max_length=50, default="units")
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["item_name"]

    def __str__(self):
        return f"{self.item_name} × {self.quantity_ordered}"

    @property
    def line_total(self):
        return Decimal(str(self.quantity_ordered)) * self.unit_price

    @property
    def is_fully_received(self):
        return self.quantity_received >= self.quantity_ordered


# ─── STOCK ALERTS ────────────────────────────────────────────────────────────

class StockAlert(models.Model):
    ALERT_TYPE_CHOICES = [
        ("low_stock", "Low Stock"),
        ("expired", "Expired"),
        ("expiring_soon", "Expiring Soon"),
        ("out_of_stock", "Out of Stock"),
    ]
    STATUS_CHOICES = [
        ("active", "Active"),
        ("acknowledged", "Acknowledged"),
        ("resolved", "Resolved"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="erp_stock_alerts"
    )
    item_name = models.CharField(max_length=200)
    alert_type = models.CharField(max_length=20, choices=ALERT_TYPE_CHOICES)
    current_quantity = models.PositiveIntegerField(default=0)
    reorder_level = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="acknowledged_alerts"
    )
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.get_alert_type_display()}: {self.item_name}"


# ─── STAFF PERFORMANCE REVIEWS ───────────────────────────────────────────────

class StaffPerformanceReview(models.Model):
    RATING_CHOICES = [
        (1, "1 – Needs Improvement"),
        (2, "2 – Below Expectations"),
        (3, "3 – Meets Expectations"),
        (4, "4 – Exceeds Expectations"),
        (5, "5 – Outstanding"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="performance_reviews"
    )
    staff = models.ForeignKey(
        "results.StaffRecord", on_delete=models.CASCADE,
        related_name="performance_reviews",
    )
    review_period = models.CharField(
        max_length=100, help_text="e.g. Term 1 2024, Annual 2024"
    )
    overall_rating = models.PositiveSmallIntegerField(choices=RATING_CHOICES)
    teaching_quality = models.PositiveSmallIntegerField(choices=RATING_CHOICES, null=True, blank=True)
    punctuality = models.PositiveSmallIntegerField(choices=RATING_CHOICES, null=True, blank=True)
    teamwork = models.PositiveSmallIntegerField(choices=RATING_CHOICES, null=True, blank=True)
    communication = models.PositiveSmallIntegerField(choices=RATING_CHOICES, null=True, blank=True)
    strengths = models.TextField(blank=True)
    areas_for_improvement = models.TextField(blank=True)
    goals_next_period = models.TextField(blank=True)
    reviewer_comments = models.TextField(blank=True)
    reviewed_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True,
        related_name="reviews_conducted"
    )
    review_date = models.DateField(default=timezone.now)
    staff_acknowledged = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-review_date"]
        unique_together = [("staff", "review_period")]

    def __str__(self):
        return f"Review: {self.staff} – {self.review_period} ({self.get_overall_rating_display()})"


# ─── EXIT / OFFBOARDING ──────────────────────────────────────────────────────

class ExitRequest(models.Model):
    EXIT_TYPE_CHOICES = [
        ("resignation", "Resignation"),
        ("termination", "Termination"),
        ("retirement", "Retirement"),
        ("contract_end", "Contract End"),
        ("transfer", "Transfer"),
    ]
    STATUS_CHOICES = [
        ("submitted", "Submitted"),
        ("approved", "Approved"),
        ("clearance_pending", "Clearance Pending"),
        ("completed", "Completed"),
        ("rejected", "Rejected"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="exit_requests"
    )
    # HR's staff registry, not the legacy ``results.Staff`` table, which is
    # no longer populated. That empty table is why the Employee dropdown on
    # Exit Requests listed nobody.
    staff = models.ForeignKey(
        "results.StaffRecord", on_delete=models.CASCADE, related_name="exit_requests"
    )
    exit_type = models.CharField(max_length=20, choices=EXIT_TYPE_CHOICES)
    requested_exit_date = models.DateField()
    reason = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="submitted")
    approved_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="exit_approvals"
    )
    exit_interview_notes = models.TextField(blank=True)
    clearance_completed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Exit: {self.staff} ({self.get_exit_type_display()})"


# ─── DEPRECIATION SCHEDULE ───────────────────────────────────────────────────

class DepreciationRecord(models.Model):
    """Annual straight-line depreciation for assets."""
    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="depreciation_records"
    )
    asset = models.ForeignKey(
        "results.Asset", on_delete=models.CASCADE, related_name="depreciation_records"
    )
    financial_year = models.CharField(max_length=20, help_text="e.g. 2024")
    opening_value = models.DecimalField(max_digits=14, decimal_places=2)
    depreciation_amount = models.DecimalField(max_digits=14, decimal_places=2)
    closing_value = models.DecimalField(max_digits=14, decimal_places=2)
    depreciation_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("20.00"),
        help_text="Annual depreciation rate %"
    )
    notes = models.TextField(blank=True)
    calculated_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True,
        related_name="depreciation_records_calculated"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-financial_year"]
        unique_together = [("asset", "financial_year")]

    def __str__(self):
        return f"Depreciation: {self.asset} – {self.financial_year}"


# ─── KITCHEN (menu, requisitions, meals served, recipes, waste) ─────────────
#
# The kitchen never owns stock. Every ingredient is a ``StoreItem`` with the
# kitchen/food category, and issuing a requisition records ordinary
# ``StoreConsumption`` rows through ``results.store_services``. That keeps one
# ledger: what the store shows on the shelf is exactly what the kitchen sees.


class KitchenRecipe(models.Model):
    """A dish the kitchen cooks, with the ingredients one batch needs."""

    MEAL_CHOICES = [
        ("breakfast", "Breakfast"),
        ("lunch", "Lunch"),
        ("supper", "Supper"),
        ("snack", "Snack"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_recipes"
    )
    name = models.CharField(max_length=200)
    meal_type = models.CharField(max_length=20, choices=MEAL_CHOICES, default="lunch")
    base_portions = models.PositiveIntegerField(
        default=100, help_text="Portions the ingredient quantities below produce."
    )
    notes = models.TextField(blank=True)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_recipes_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("school", "name")]

    def __str__(self):
        return f"{self.name} ({self.get_meal_type_display()})"

    @property
    def ingredient_count(self):
        return self.ingredients.count()


class KitchenRecipeIngredient(models.Model):
    """One ingredient line: quantity for the recipe's ``base_portions``."""

    recipe = models.ForeignKey(
        KitchenRecipe, on_delete=models.CASCADE, related_name="ingredients"
    )
    item = models.ForeignKey(
        "results.StoreItem", on_delete=models.CASCADE, related_name="recipe_lines"
    )
    quantity = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Quantity needed for the recipe's base portions.",
    )

    class Meta:
        ordering = ["item__name"]
        unique_together = [("recipe", "item")]

    def __str__(self):
        return f"{self.item.name} × {self.quantity:g}"

    def quantity_for(self, portions):
        """Scale this line to a number of portions (never negative)."""
        base = self.recipe.base_portions or 0
        if not base:
            return Decimal("0")
        return (self.quantity * Decimal(portions) / Decimal(base)).quantize(Decimal("0.01"))


class KitchenMenu(models.Model):
    """One dish planned for one meal on one day."""

    MEAL_CHOICES = KitchenRecipe.MEAL_CHOICES
    STATUS_CHOICES = [
        ("planned", "Planned"),
        ("preparing", "Preparing"),
        ("served", "Served"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_menu"
    )
    date = models.DateField()
    meal = models.CharField(max_length=20, choices=MEAL_CHOICES, default="lunch")
    dish = models.CharField(max_length=200)
    recipe = models.ForeignKey(
        KitchenRecipe, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="menu_entries",
    )
    expected_students = models.PositiveIntegerField(default=0)
    expected_staff = models.PositiveIntegerField(default=0)
    boarders = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="planned")
    served_portions = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_menu_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "kitchen menu entry"
        verbose_name_plural = "kitchen menu"
        ordering = ["date", "meal"]
        unique_together = [("school", "date", "meal")]

    def __str__(self):
        return f"{self.date} {self.get_meal_display()}: {self.dish}"

    @property
    def expected_portions(self):
        """Every diner this dish covers — never boarders instead of them.

        The old shortcut returned the boarders count alone whenever it was
        set, silently dropping day scholars and staff from the quantities the
        store was asked to issue.
        """
        return (self.expected_students or 0) + (self.expected_staff or 0) \
            + (self.boarders or 0)

    @property
    def has_recipe(self):
        return bool(self.recipe_id)


class KitchenRequisition(models.Model):
    """A kitchen request for ingredients, approved and issued by the store."""

    STATUS_CHOICES = [
        ("awaiting_approval", "Awaiting approval"),
        ("ready_to_issue", "Ready to issue"),
        ("received", "Received"),
        ("changes_requested", "Changes requested"),
        ("rejected", "Rejected"),
        ("closed", "Closed"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_requisitions"
    )
    number = models.CharField(max_length=30)
    menu = models.ForeignKey(
        KitchenMenu, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="requisitions",
    )
    date = models.DateField()
    meal = models.CharField(max_length=20, choices=KitchenRecipe.MEAL_CHOICES, default="lunch")
    requested_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_requisitions_requested",
    )
    status = models.CharField(
        max_length=25, choices=STATUS_CHOICES, default="awaiting_approval"
    )
    note = models.TextField(blank=True)
    decision_note = models.CharField(max_length=255, blank=True)
    decided_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_requisitions_decided",
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    issued_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_requisitions_issued",
    )
    issued_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    purchase_order = models.ForeignKey(
        PurchaseOrder, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_requisitions",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = [("school", "number")]

    def __str__(self):
        return f"{self.number} ({self.get_status_display()})"

    @classmethod
    def next_number(cls, school):
        last = (cls.objects.filter(school=school)
                .order_by("-id").values_list("number", flat=True).first())
        seq = 1
        if last:
            try:
                seq = int(last.rsplit("-", 1)[-1]) + 1
            except ValueError:
                seq = cls.objects.filter(school=school).count() + 1
        return f"REQ-{seq:04d}"

    @property
    def is_open(self):
        return self.status in ("awaiting_approval", "ready_to_issue")

    @property
    def step_index(self):
        """Where the five-step tracker stops (1 = Requested … 5 = Closed)."""
        return {
            "awaiting_approval": 2,
            "changes_requested": 2,
            "rejected": 2,
            "ready_to_issue": 3,
            "received": 4,
            "closed": 5,
        }.get(self.status, 1)

    @property
    def total_value(self):
        return sum((line.value for line in self.lines.all()), Decimal("0.00"))

    @property
    def short_lines(self):
        return [line for line in self.lines.all() if line.shortfall > 0]


class KitchenRequisitionLine(models.Model):
    requisition = models.ForeignKey(
        KitchenRequisition, on_delete=models.CASCADE, related_name="lines"
    )
    item = models.ForeignKey(
        "results.StoreItem", on_delete=models.CASCADE, related_name="requisition_lines"
    )
    requested_qty = models.DecimalField(max_digits=12, decimal_places=2)
    approved_qty = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="What the store will actually issue. Blank until approved.",
    )
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["item__name"]
        unique_together = [("requisition", "item")]

    def __str__(self):
        return f"{self.item.name} × {self.requested_qty:g}"

    @property
    def quantity(self):
        return self.approved_qty if self.approved_qty is not None else self.requested_qty

    @property
    def value(self):
        return (self.quantity or Decimal("0")) * (self.item.unit_value or Decimal("0"))

    @property
    def available(self):
        from results.store_services import item_available
        return item_available(self.item)

    @property
    def shortfall(self):
        """How much of the requested quantity the store cannot cover."""
        gap = self.quantity - self.available
        return gap if gap > 0 else Decimal("0")


class KitchenMealService(models.Model):
    """How many people were actually fed at one meal."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_meal_services"
    )
    date = models.DateField()
    meal = models.CharField(max_length=20, choices=KitchenRecipe.MEAL_CHOICES, default="lunch")
    students = models.PositiveIntegerField(default=0)
    staff = models.PositiveIntegerField(default=0)
    boarders = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_meals_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "meal"]
        unique_together = [("school", "date", "meal")]

    def __str__(self):
        return f"{self.date} {self.get_meal_display()}: {self.total_served} served"

    @property
    def total_served(self):
        return self.students + self.staff + self.boarders


class KitchenWasteLog(models.Model):
    REASON_CHOICES = [
        ("spoiled", "Spoiled"),
        ("overproduction", "Overproduction"),
        ("expired", "Expired"),
        ("dropped", "Dropped / spilled"),
        ("other", "Other"),
    ]

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_waste"
    )
    date = models.DateField()
    item = models.ForeignKey(
        "results.StoreItem", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_waste",
    )
    description = models.CharField(
        max_length=200, blank=True, help_text="What was wasted, if no stock item applies."
    )
    quantity = models.DecimalField(max_digits=12, decimal_places=2)
    unit = models.CharField(max_length=20, default="kg")
    reason = models.CharField(max_length=20, choices=REASON_CHOICES, default="spoiled")
    estimated_value = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"),
        help_text="Value of the wasted food at the store's unit price.",
    )
    notes = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(
        "results.User", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="kitchen_waste_recorded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "-created_at"]

    def __str__(self):
        label = self.description or (self.item.name if self.item_id else "Waste")
        return f"{label} — {self.quantity:g} {self.unit}"


class KitchenBudget(models.Model):
    """The kitchen's food budget for one term, used for the cost card."""

    school = models.ForeignKey(
        "results.School", on_delete=models.CASCADE, related_name="kitchen_budgets"
    )
    academic_year = models.CharField(max_length=9, help_text="e.g. 2026")
    term = models.CharField(max_length=20, help_text="e.g. Term 2")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal("0.00"))
    notes = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-academic_year", "term"]
        unique_together = [("school", "academic_year", "term")]

    def __str__(self):
        return f"{self.academic_year} {self.term}: KES {self.amount:,.0f}"


class KitchenApprovalSetting(models.Model):
    """Who the school admin has put in charge of approving kitchen requisitions.

    One row per school. With nobody assigned the console keeps its default
    behaviour (any ERP user may approve up to ``kitchen.APPROVAL_LIMIT``).
    Once the school admin names approvers, only those people — plus school
    admins, CEOs and superusers — can approve, so the store no longer has to
    guess whose desk a requisition belongs on.
    """

    school = models.OneToOneField(
        "results.School", on_delete=models.CASCADE,
        related_name="kitchen_approval_setting",
    )
    approvers = models.ManyToManyField(
        "results.User", blank=True, related_name="kitchen_approval_schools",
        help_text="Staff who may approve kitchen requisitions for this school.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Kitchen approvers — {self.school.name}"
