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
    staff = models.ForeignKey(
        "results.Staff", on_delete=models.CASCADE, related_name="exit_requests"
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
