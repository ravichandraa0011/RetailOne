import uuid
from decimal import Decimal
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class POSSaleStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class SalePaymentStatus(models.TextChoices):
    UNPAID = "UNPAID", "Unpaid"
    PARTIAL = "PARTIAL", "Partially Paid"
    FAILED = "FAILED", "Payment Failed"
    PAID = "PAID", "Paid"


class POSPaymentMethod(models.TextChoices):
    CASH = "CASH", "Cash"
    EXTERNAL_UPI = "EXTERNAL_UPI", "External UPI"
    EXTERNAL_CARD = "EXTERNAL_CARD", "External Card"


class POSPaymentStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Confirmation"
    CONFIRMED = "CONFIRMED", "Confirmed Received"
    FAILED = "FAILED", "Failed / Declined"
    CANCELLED = "CANCELLED", "Cancelled"


class POSOperationType(models.TextChoices):
    POS_DRAFT_CREATE = "POS_DRAFT_CREATE", "POS Draft Create"
    POS_DRAFT_UPDATE = "POS_DRAFT_UPDATE", "POS Draft Update"
    POS_DRAFT_CANCEL = "POS_DRAFT_CANCEL", "POS Draft Cancel"
    POS_PAYMENT_RECORD = "POS_PAYMENT_RECORD", "POS Payment Record"
    POS_PAYMENT_CONFIRM = "POS_PAYMENT_CONFIRM", "POS Payment Confirm"
    POS_PAYMENT_FAIL = "POS_PAYMENT_FAIL", "POS Payment Fail"
    POS_SALE_COMPLETE = "POS_SALE_COMPLETE", "POS Sale Complete"
    POS_CHECKOUT = "POS_CHECKOUT", "POS Fast Checkout"


class ShopPOSCounter(models.Model):
    """
    Per-shop locked sequence counter for concurrency-safe sale_number and receipt_number allocation.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="pos_counter",
    )
    next_sale_seq = models.PositiveIntegerField(default=1)
    next_receipt_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pos_shop_counter"
        verbose_name = "Shop POS Counter"
        verbose_name_plural = "Shop POS Counters"
        constraints = [
            models.CheckConstraint(
                condition=Q(next_sale_seq__gte=1),
                name="pos_counter_sale_seq_positive",
            ),
            models.CheckConstraint(
                condition=Q(next_receipt_seq__gte=1),
                name="pos_counter_receipt_seq_positive",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code}: sale={self.next_sale_seq}, rcpt={self.next_receipt_seq}"


class POSSale(models.Model):
    """
    Branch-based counter POS sale.
    Stock deducts strictly via inventory.services.record_sale_deduction upon COMPLETED transition.
    Tax and discount remain 0.00 in Phase 7B1 (non-statutory Sales Receipt only).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_sales",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="pos_sales",
    )
    inventory_operation = models.ForeignKey(
        "inventory.InventoryOperation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pos_sales",
    )
    sale_number = models.CharField(max_length=40)
    receipt_number = models.CharField(max_length=40, blank=True)
    status = models.CharField(
        max_length=20,
        choices=POSSaleStatus.choices,
        default=POSSaleStatus.DRAFT,
        db_index=True,
    )
    payment_status = models.CharField(
        max_length=20,
        choices=SalePaymentStatus.choices,
        default=SalePaymentStatus.UNPAID,
        db_index=True,
    )
    currency = models.CharField(max_length=3, default="INR")
    subtotal_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    confirmed_paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    cash_change_given = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_configured = models.BooleanField(default=False)
    reconciliation_required = models.BooleanField(default=False, db_index=True)
    reconciliation_reason = models.TextField(blank=True)
    customer_name = models.CharField(max_length=120, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    notes = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    cashier = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cashier_pos_sales",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="completed_pos_sales",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cancelled_pos_sales",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pos_sale"
        verbose_name = "POS Sale"
        verbose_name_plural = "POS Sales"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "branch", "created_at"], name="pos_shop_br_created_idx"),
            models.Index(fields=["shop", "status", "created_at"], name="pos_shop_st_created_idx"),
            models.Index(fields=["shop", "payment_status", "created_at"], name="pos_shop_pay_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "sale_number"],
                name="unique_pos_sale_number_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "receipt_number"],
                condition=~Q(receipt_number=""),
                name="unique_pos_receipt_number_per_shop",
            ),
            models.CheckConstraint(condition=Q(subtotal_amount__gte=0), name="pos_sale_subtotal_non_neg"),
            models.CheckConstraint(condition=Q(discount_amount__gte=0), name="pos_sale_discount_non_neg"),
            models.CheckConstraint(condition=Q(tax_amount__gte=0), name="pos_sale_tax_non_neg"),
            models.CheckConstraint(condition=Q(total_amount__gte=0), name="pos_sale_total_non_neg"),
            models.CheckConstraint(condition=Q(confirmed_paid_amount__gte=0), name="pos_sale_paid_non_neg"),
            models.CheckConstraint(condition=Q(cash_change_given__gte=0), name="pos_sale_change_non_neg"),
            models.CheckConstraint(
                condition=Q(discount_amount__lte=F("subtotal_amount")),
                name="pos_sale_discount_lte_subtotal",
            ),
            models.CheckConstraint(
                condition=Q(total_amount=F("subtotal_amount") - F("discount_amount") + F("tax_amount")),
                name="pos_sale_total_equation_holds",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSSaleStatus.COMPLETED)
                    | (
                        ~Q(receipt_number="")
                        & Q(confirmed_paid_amount=F("total_amount"))
                        & Q(reconciliation_required=False)
                        & Q(inventory_operation__isnull=False)
                    )
                ),
                name="pos_completed_sale_invariants",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.sale_number} ({self.status})"


class POSSaleItem(models.Model):
    """Line item belonging to a POSSale with immutable product/variant & unit-price snapshots."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sale = models.ForeignKey(
        POSSale,
        on_delete=models.CASCADE,
        related_name="items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="pos_sale_items",
    )
    product_code_snapshot = models.CharField(max_length=40)
    product_name_snapshot = models.CharField(max_length=255)
    sku_snapshot = models.CharField(max_length=64)
    barcode_snapshot = models.CharField(max_length=64, blank=True)
    size_snapshot = models.CharField(max_length=32)
    color_snapshot = models.CharField(max_length=64)
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "pos_sale_item"
        verbose_name = "POS Sale Item"
        verbose_name_plural = "POS Sale Items"
        ordering = ["sku_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(fields=["sale", "variant"], name="unique_variant_per_pos_sale"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="pos_sale_item_qty_positive"),
            models.CheckConstraint(condition=Q(unit_price__gte=0), name="pos_sale_item_unit_price_non_neg"),
            models.CheckConstraint(condition=Q(line_total__gte=0), name="pos_sale_item_line_total_non_neg"),
        ]

    def __str__(self):
        return f"{self.sale.sale_number}: {self.sku_snapshot} x {self.quantity}"


class POSPayment(models.Model):
    """
    Auditable counter payment record for CASH, EXTERNAL_UPI, or EXTERNAL_CARD.
    External payments are confirmed only on explicit cashier confirmation; no gateway integration.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_payments",
    )
    sale = models.ForeignKey(
        POSSale,
        on_delete=models.CASCADE,
        related_name="payments",
    )
    payment_method = models.CharField(max_length=24, choices=POSPaymentMethod.choices)
    status = models.CharField(
        max_length=20,
        choices=POSPaymentStatus.choices,
        default=POSPaymentStatus.PENDING,
        db_index=True,
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    tendered_amount = models.DecimalField(max_digits=12, decimal_places=2)
    change_given = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    external_reference = models.CharField(max_length=128, blank=True)
    confirmation_notes = models.CharField(max_length=255, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_pos_payments",
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="confirmed_pos_payments",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pos_payment"
        verbose_name = "POS Payment"
        verbose_name_plural = "POS Payments"
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="pos_payment_amount_positive"),
            models.CheckConstraint(
                condition=Q(tendered_amount__gte=F("amount")),
                name="pos_payment_tendered_gte_amount",
            ),
            models.CheckConstraint(
                condition=Q(change_given=F("tendered_amount") - F("amount")),
                name="pos_payment_change_equation_holds",
            ),
            models.CheckConstraint(
                condition=Q(payment_method=POSPaymentMethod.CASH) | Q(change_given=0),
                name="pos_payment_external_zero_change",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSPaymentStatus.CONFIRMED)
                    | (Q(confirmed_by__isnull=False) & Q(confirmed_at__isnull=False))
                ),
                name="pos_payment_confirmed_metadata_required",
            ),
        ]

    def __str__(self):
        return f"{self.sale.sale_number}: {self.payment_method} {self.amount} ({self.status})"


class POSOperation(models.Model):
    """
    Append-only idempotency envelope for POS mutations scoped per shop.
    Prevents cross-operation replay and caches exact replay payloads.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_operations",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pos_operations",
    )
    operation_type = models.CharField(
        max_length=32,
        choices=POSOperationType.choices,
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
        related_name="pos_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "pos_operation"
        verbose_name = "POS Operation"
        verbose_name_plural = "POS Operations"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                name="unique_pos_op_idempotency_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="pos_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("POSOperation records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("POSOperation records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.shop.code} / {self.operation_type} ({self.idempotency_key})"
