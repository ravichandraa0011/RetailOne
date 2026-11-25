import uuid
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Lower, Trim
from django.db.models.lookups import GreaterThan


class SupplierStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    INACTIVE = "INACTIVE", "Inactive"


class PurchaseOrderStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    PARTIALLY_RECEIVED = "PARTIALLY_RECEIVED", "Partially Received"
    RECEIVED = "RECEIVED", "Received"
    CANCELLED = "CANCELLED", "Cancelled"
    CLOSED_SHORT = "CLOSED_SHORT", "Closed Short"


class PurchasingOperationType(models.TextChoices):
    SUPPLIER_CREATE = "SUPPLIER_CREATE", "Supplier Create"
    SUPPLIER_UPDATE = "SUPPLIER_UPDATE", "Supplier Update"
    SUPPLIER_ACTIVATE = "SUPPLIER_ACTIVATE", "Supplier Activate"
    SUPPLIER_DEACTIVATE = "SUPPLIER_DEACTIVATE", "Supplier Deactivate"
    SUPPLIER_PRODUCT_CREATE = "SUPPLIER_PRODUCT_CREATE", "Supplier Product Map"
    SUPPLIER_PRODUCT_UPDATE = "SUPPLIER_PRODUCT_UPDATE", "Supplier Product Update"
    SUPPLIER_PRODUCT_DELETE = "SUPPLIER_PRODUCT_DELETE", "Supplier Product Remove"
    PO_CREATE = "PO_CREATE", "Purchase Order Create"
    PO_EDIT = "PO_EDIT", "Purchase Order Edit"
    PO_SUBMIT = "PO_SUBMIT", "Purchase Order Submit"
    PO_APPROVE = "PO_APPROVE", "Purchase Order Approve"
    PO_CANCEL = "PO_CANCEL", "Purchase Order Cancel"
    PO_CLOSE_SHORT = "PO_CLOSE_SHORT", "Purchase Order Close Short"
    PO_RECEIVE = "PO_RECEIVE", "Purchase Order Receive"


class Supplier(models.Model):
    """Shop-scoped vendor / garment supplier record."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="suppliers",
    )
    supplier_code = models.CharField(max_length=32)
    name = models.CharField(max_length=255)
    legal_name = models.CharField(max_length=255, blank=True)
    contact_person = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    tax_identifier = models.CharField(max_length=50, blank=True)
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, default="India")
    payment_terms = models.CharField(max_length=120, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=SupplierStatus.choices,
        default=SupplierStatus.ACTIVE,
        db_index=True,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_suppliers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "purchasing_supplier"
        verbose_name = "Supplier"
        verbose_name_plural = "Suppliers"
        ordering = ["name", "id"]
        indexes = [
            models.Index(fields=["shop", "status"], name="sup_shop_status_idx"),
            models.Index(fields=["shop", "created_at"], name="sup_shop_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "supplier_code"],
                name="unique_supplier_code_per_shop",
            ),
            models.UniqueConstraint(
                "shop",
                Lower("name"),
                name="unique_supplier_name_ci_per_shop",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.supplier_code} - {self.name}"


class SupplierProduct(models.Model):
    """Shop-scoped mapping between a Supplier and a Catalog ProductVariant."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="supplier_products",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.CASCADE,
        related_name="supplier_products",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="supplier_links",
    )
    supplier_sku = models.CharField(max_length=64, blank=True)
    last_cost_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    min_order_quantity = models.PositiveIntegerField(default=1)
    is_preferred = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "purchasing_supplier_product"
        verbose_name = "Supplier Product"
        verbose_name_plural = "Supplier Products"
        ordering = ["supplier", "variant__sku", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["supplier", "variant"],
                name="unique_variant_per_supplier",
            ),
            models.CheckConstraint(
                condition=Q(last_cost_price__isnull=True) | Q(last_cost_price__gte=0),
                name="supplier_product_cost_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(min_order_quantity__gte=1),
                name="supplier_product_moq_positive",
            ),
        ]

    def __str__(self):
        return f"{self.supplier.supplier_code} -> {self.variant.sku}"


class PurchaseOrder(models.Model):
    """
    Shop-scoped purchase order targeting one supplier and one destination branch.
    Creating, editing, submitting, or approving a PO never modifies BranchInventory.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )
    supplier = models.ForeignKey(
        Supplier,
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )
    destination_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="purchase_orders",
    )
    po_number = models.CharField(max_length=40)
    status = models.CharField(
        max_length=24,
        choices=PurchaseOrderStatus.choices,
        default=PurchaseOrderStatus.DRAFT,
        db_index=True,
    )
    supplier_reference = models.CharField(max_length=64, blank=True)
    expected_delivery_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default="INR")
    subtotal_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_configured = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    close_short_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_purchase_orders",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="submitted_purchase_orders",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_purchase_orders",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cancelled_purchase_orders",
    )
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="closed_purchase_orders",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "purchasing_purchase_order"
        verbose_name = "Purchase Order"
        verbose_name_plural = "Purchase Orders"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"], name="po_shop_status_created_idx"),
            models.Index(fields=["shop", "destination_branch", "created_at"], name="po_shop_branch_created_idx"),
            models.Index(fields=["shop", "supplier", "created_at"], name="po_shop_supplier_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "po_number"],
                name="unique_po_number_per_shop",
            ),
            models.CheckConstraint(
                condition=Q(subtotal_amount__gte=0),
                name="po_subtotal_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(tax_amount__gte=0),
                name="po_tax_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(total_amount__gte=0),
                name="po_total_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(total_amount=F("subtotal_amount") + F("tax_amount")),
                name="po_total_equals_subtotal_plus_tax",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.po_number} ({self.status})"


class PurchaseOrderItem(models.Model):
    """Line item belonging to a PurchaseOrder with cumulative receipt counters."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="purchase_order_items",
    )
    ordered_quantity = models.PositiveIntegerField()
    unit_cost = models.DecimalField(max_digits=12, decimal_places=2)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    line_total = models.DecimalField(max_digits=12, decimal_places=2)
    received_accepted_quantity = models.PositiveIntegerField(default=0)
    received_damaged_quantity = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "purchasing_purchase_order_item"
        verbose_name = "Purchase Order Item"
        verbose_name_plural = "Purchase Order Items"
        ordering = ["variant__sku", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["purchase_order", "variant"],
                name="unique_variant_per_po",
            ),
            models.CheckConstraint(
                condition=Q(ordered_quantity__gt=0),
                name="po_item_ordered_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(unit_cost__gte=0),
                name="po_item_unit_cost_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(tax_amount__gte=0),
                name="po_item_tax_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(line_total__gte=0),
                name="po_item_line_total_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(received_accepted_quantity__gte=0) & Q(received_damaged_quantity__gte=0),
                name="po_item_received_qtys_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(
                    ordered_quantity__gte=F("received_accepted_quantity") + F("received_damaged_quantity")
                ),
                name="po_item_received_lte_ordered",
            ),
        ]

    @property
    def remaining_quantity(self) -> int:
        return self.ordered_quantity - (self.received_accepted_quantity + self.received_damaged_quantity)

    def __str__(self):
        return f"{self.purchase_order.po_number}: {self.variant.sku} x {self.ordered_quantity}"


class PurchaseReceipt(models.Model):
    """
    Append-only immutable record of a physical delivery against a PurchaseOrder.
    Accepted stock enters BranchInventory solely via inventory.services.record_stock_receipt.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="purchase_receipts",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.PROTECT,
        related_name="receipts",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="purchase_receipts",
    )
    inventory_operation = models.ForeignKey(
        "inventory.InventoryOperation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchase_receipts",
    )
    receipt_number = models.CharField(max_length=40)
    supplier_invoice_number = models.CharField(max_length=64, blank=True)
    delivery_notes = models.TextField(blank=True)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="received_purchase_receipts",
    )
    received_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "purchasing_receipt"
        verbose_name = "Purchase Receipt"
        verbose_name_plural = "Purchase Receipts"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "purchase_order", "created_at"], name="grn_shop_po_created_idx"),
            models.Index(fields=["shop", "branch", "created_at"], name="grn_shop_branch_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "receipt_number"],
                name="unique_grn_number_per_shop",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("PurchaseReceipt records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("PurchaseReceipt records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.shop.code} / {self.receipt_number} ({self.purchase_order.po_number})"


class PurchaseReceiptItem(models.Model):
    """Immutable line item capturing accepted, damaged, and rejected quantities per delivery."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt = models.ForeignKey(
        PurchaseReceipt,
        on_delete=models.CASCADE,
        related_name="items",
    )
    purchase_order_item = models.ForeignKey(
        PurchaseOrderItem,
        on_delete=models.PROTECT,
        related_name="receipt_items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="purchase_receipt_items",
    )
    accepted_quantity = models.PositiveIntegerField(default=0)
    damaged_quantity = models.PositiveIntegerField(default=0)
    rejected_quantity = models.PositiveIntegerField(default=0)
    discrepancy_reason = models.TextField(blank=True)
    unit_cost_snapshot = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "purchasing_receipt_item"
        verbose_name = "Purchase Receipt Item"
        verbose_name_plural = "Purchase Receipt Items"
        ordering = ["variant__sku", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["receipt", "purchase_order_item"],
                name="unique_po_item_per_receipt",
            ),
            models.CheckConstraint(
                condition=Q(accepted_quantity__gt=0) | Q(damaged_quantity__gt=0) | Q(rejected_quantity__gt=0),
                name="receipt_item_total_qty_positive",
            ),
            models.CheckConstraint(
                condition=Q(unit_cost_snapshot__gte=0),
                name="receipt_item_cost_non_negative",
            ),
            models.CheckConstraint(
                condition=(Q(damaged_quantity=0, rejected_quantity=0) | ~Q(discrepancy_reason="")),
                name="receipt_item_discrepancy_requires_reason",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("PurchaseReceiptItem records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("PurchaseReceiptItem records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.receipt.receipt_number}: {self.variant.sku} (+{self.accepted_quantity} ok, {self.damaged_quantity} dmg)"


class PurchasingOperation(models.Model):
    """
    Append-only atomic operation & idempotency envelope for purchasing mutations.
    Supports both non-stock PO transitions and stock-affecting / zero-accepted deliveries.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="purchasing_operations",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="purchasing_operations",
    )
    operation_type = models.CharField(
        max_length=32,
        choices=PurchasingOperationType.choices,
        db_index=True,
    )
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(default=201)
    response_payload = models.JSONField(default=dict)
    reference_type = models.CharField(max_length=32, blank=True)
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference_code = models.CharField(max_length=64, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="purchasing_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "purchasing_operation"
        verbose_name = "Purchasing Operation"
        verbose_name_plural = "Purchasing Operations"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                name="unique_purchasing_op_idempotency_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="purchasing_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("PurchasingOperation records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("PurchasingOperation records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.shop.code} / {self.operation_type} ({self.idempotency_key})"
