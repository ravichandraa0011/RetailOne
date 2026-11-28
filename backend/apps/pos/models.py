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
    POS_RETURN_CREATE = "POS_RETURN_CREATE", "POS Return Create"
    POS_RETURN_UPDATE = "POS_RETURN_UPDATE", "POS Return Update"
    POS_RETURN_CANCEL = "POS_RETURN_CANCEL", "POS Return Cancel"
    POS_RETURN_INSPECT = "POS_RETURN_INSPECT", "POS Return Inspect"
    POS_RETURN_APPROVE = "POS_RETURN_APPROVE", "POS Return Approve"
    POS_REFUND_REQUEST = "POS_REFUND_REQUEST", "POS Refund Request"
    POS_REFUND_APPROVE = "POS_REFUND_APPROVE", "POS Refund Approve"
    POS_REFUND_RECORD_MANUAL = "POS_REFUND_RECORD_MANUAL", "POS Refund Record Manual"
    POS_REFUND_CONFIRM_EXTERNAL = "POS_REFUND_CONFIRM_EXTERNAL", "POS Refund Confirm External"
    POS_REFUND_FAIL = "POS_REFUND_FAIL", "POS Refund Fail"
    POS_REFUND_CANCEL = "POS_REFUND_CANCEL", "POS Refund Cancel"
    POS_RETURN_COMPLETE = "POS_RETURN_COMPLETE", "POS Return Complete"


class POSReturnStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    INSPECTED = "INSPECTED", "Inspected"
    APPROVED = "APPROVED", "Approved"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class POSReturnRefundStatus(models.TextChoices):
    UNREFUNDED = "UNREFUNDED", "Unrefunded"
    PENDING = "PENDING", "Pending Approval / Payout"
    PARTIALLY_RECORDED = "PARTIALLY_RECORDED", "Partially Recorded"
    PARTIALLY_SETTLED = "PARTIALLY_SETTLED", "Partially Settled"
    AWAITING_EXTERNAL_CONFIRMATION = "AWAITING_EXTERNAL_CONFIRMATION", "Awaiting External Confirmation"
    SETTLED = "SETTLED", "Settled"
    FAILED = "FAILED", "Refund Failed"


class POSReturnDetailCondition(models.TextChoices):
    NEW_UNWORN_TAGGED = "NEW_UNWORN_TAGGED", "New / Unworn / Tagged"
    OPENED_SELLABLE = "OPENED_SELLABLE", "Opened / Sellable"
    DEFECTIVE = "DEFECTIVE", "Defective"
    CUSTOMER_DAMAGED = "CUSTOMER_DAMAGED", "Customer Damaged"
    USED_UNTAGGED = "USED_UNTAGGED", "Used / Untagged"


class POSReturnCondition(models.TextChoices):
    UNINSPECTED = "UNINSPECTED", "Uninspected"
    NEW_UNWORN_TAGGED = "NEW_UNWORN_TAGGED", "New / Unworn / Tagged"
    OPENED_SELLABLE = "OPENED_SELLABLE", "Opened / Sellable"
    DEFECTIVE = "DEFECTIVE", "Defective"
    CUSTOMER_DAMAGED = "CUSTOMER_DAMAGED", "Customer Damaged"
    USED_UNTAGGED = "USED_UNTAGGED", "Used / Untagged"
    MIXED = "MIXED", "Mixed Conditions"


class POSReturnDisposition(models.TextChoices):
    RESTOCK_SELLABLE = "RESTOCK_SELLABLE", "Restock as Sellable"
    QUARANTINE_REVIEW = "QUARANTINE_REVIEW", "Quarantine for Review"
    DAMAGED_UNSELLABLE = "DAMAGED_UNSELLABLE", "Damaged / Unsellable"
    RETURN_TO_SUPPLIER = "RETURN_TO_SUPPLIER", "Return to Supplier"
    DISPOSE_WRITEOFF = "DISPOSE_WRITEOFF", "Dispose / Write-off"


class POSRefundStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    APPROVED = "APPROVED", "Approved"
    RECORDED_MANUAL = "RECORDED_MANUAL", "Manually Recorded"
    CONFIRMED_EXTERNAL = "CONFIRMED_EXTERNAL", "Staff-Confirmed External Settlement"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class ShopPOSCounter(models.Model):
    """
    Per-shop locked sequence counter for concurrency-safe sale, receipt, return, and return-receipt allocation.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="pos_counter",
    )
    next_sale_seq = models.PositiveIntegerField(default=1)
    next_receipt_seq = models.PositiveIntegerField(default=1)
    next_return_seq = models.PositiveIntegerField(default=1)
    next_return_receipt_seq = models.PositiveIntegerField(default=1)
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
            models.CheckConstraint(
                condition=Q(next_return_seq__gte=1),
                name="pos_counter_return_seq_positive",
            ),
            models.CheckConstraint(
                condition=Q(next_return_receipt_seq__gte=1),
                name="pos_counter_return_receipt_seq_positive",
            ),
        ]

    def __str__(self):
        return (
            f"{self.shop.code}: sale={self.next_sale_seq}, rcpt={self.next_receipt_seq}, "
            f"ret={self.next_return_seq}, rrc={self.next_return_receipt_seq}"
        )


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
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pos_sales",
    )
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


class POSSaleItemSerial(models.Model):
    """Links an individual ItemSerialNumber to a POS draft/completed sale item."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_sale_serial_links",
    )
    sale = models.ForeignKey(
        POSSale,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    sale_item = models.ForeignKey(
        POSSaleItem,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    serial_item = models.ForeignKey(
        "catalog.ItemSerialNumber",
        on_delete=models.PROTECT,
        related_name="pos_sale_links",
    )
    serial_number_snapshot = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pos_sale_item_serial"
        verbose_name = "POS Sale Item Serial"
        verbose_name_plural = "POS Sale Item Serials"
        ordering = ["serial_number_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["sale", "serial_item"],
                name="unique_serial_per_pos_sale",
            ),
        ]

    def __str__(self):
        return f"{self.sale.sale_number}: {self.serial_number_snapshot}"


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


class POSReturn(models.Model):
    """
    Same-branch customer return against a completed POSSale.
    Sellable units restock strictly via inventory.services.record_customer_return upon COMPLETED transition.
    Zero-refund returns are disallowed in Phase 7B2.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_returns",
    )
    original_sale = models.ForeignKey(
        POSSale,
        on_delete=models.PROTECT,
        related_name="returns",
    )
    sale_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="sale_origin_returns",
    )
    return_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="branch_pos_returns",
    )
    inventory_operation = models.ForeignKey(
        "inventory.InventoryOperation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pos_returns",
    )
    return_number = models.CharField(max_length=40)
    return_receipt_number = models.CharField(max_length=40, blank=True)
    status = models.CharField(
        max_length=20,
        choices=POSReturnStatus.choices,
        default=POSReturnStatus.DRAFT,
        db_index=True,
    )
    refund_status = models.CharField(
        max_length=32,
        choices=POSReturnRefundStatus.choices,
        default=POSReturnRefundStatus.UNREFUNDED,
        db_index=True,
    )
    currency = models.CharField(max_length=3, default="INR")
    return_subtotal_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    approved_refund_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    recorded_refund_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    settled_refund_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_configured = models.BooleanField(default=False)
    restock_total_quantity = models.PositiveIntegerField(default=0)
    window_override_used = models.BooleanField(default=False)
    window_override_reason = models.TextField(blank=True)
    reconciliation_required = models.BooleanField(default=False, db_index=True)
    reconciliation_reason = models.TextField(blank=True)
    customer = models.ForeignKey(
        "customers.Customer",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pos_returns",
    )
    customer_name = models.CharField(max_length=120, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    return_reason = models.TextField(blank=True)
    notes = models.TextField(blank=True)
    cancellation_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_pos_returns",
    )
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inspected_pos_returns",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_pos_returns",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="completed_pos_returns",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cancelled_pos_returns",
    )
    inspected_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pos_return"
        verbose_name = "POS Return"
        verbose_name_plural = "POS Returns"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "return_branch", "created_at"], name="pos_ret_shop_br_created_idx"),
            models.Index(fields=["shop", "original_sale", "created_at"], name="pos_ret_shop_sale_created_idx"),
            models.Index(fields=["shop", "status", "created_at"], name="pos_ret_shop_st_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "return_number"],
                name="unique_pos_return_number_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "return_receipt_number"],
                condition=~Q(return_receipt_number=""),
                name="unique_pos_return_receipt_per_shop",
            ),
            models.CheckConstraint(
                condition=Q(sale_branch=F("return_branch")),
                name="pos_return_same_branch_only",
            ),
            models.CheckConstraint(condition=Q(return_subtotal_amount__gt=0), name="pos_return_subtotal_positive"),
            models.CheckConstraint(condition=Q(approved_refund_amount__gte=0), name="pos_return_approved_non_neg"),
            models.CheckConstraint(condition=Q(recorded_refund_amount__gte=0), name="pos_return_recorded_non_neg"),
            models.CheckConstraint(condition=Q(settled_refund_amount__gte=0), name="pos_return_settled_non_neg"),
            models.CheckConstraint(condition=Q(tax_amount=0) & Q(tax_configured=False), name="pos_return_no_tax_in_7b2"),
            models.CheckConstraint(
                condition=Q(approved_refund_amount__lte=F("return_subtotal_amount")),
                name="pos_return_approved_lte_subtotal",
            ),
            models.CheckConstraint(
                condition=Q(recorded_refund_amount__lte=F("approved_refund_amount")),
                name="pos_return_recorded_lte_approved",
            ),
            models.CheckConstraint(
                condition=Q(settled_refund_amount__lte=F("recorded_refund_amount")),
                name="pos_return_settled_lte_recorded",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status__in=[POSReturnStatus.APPROVED, POSReturnStatus.COMPLETED])
                    | Q(approved_refund_amount__gt=0)
                ),
                name="pos_return_approved_positive_refund",
            ),
            models.CheckConstraint(
                condition=(
                    Q(window_override_used=False)
                    | GreaterThan(Length(Trim("window_override_reason")), 0)
                ),
                name="pos_return_window_override_reason_req",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSReturnStatus.COMPLETED)
                    | (
                        ~Q(return_receipt_number="")
                        & Q(reconciliation_required=False)
                        & Q(approved_refund_amount__gt=0)
                        & Q(settled_refund_amount=F("approved_refund_amount"))
                        & Q(refund_status=POSReturnRefundStatus.SETTLED)
                        & (Q(restock_total_quantity=0) | Q(inventory_operation__isnull=False))
                    )
                ),
                name="pos_return_completed_invariants",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.return_number} ({self.status})"


class POSReturnItem(models.Model):
    """Line item belonging to a POSReturn with immutable snapshots from POSSaleItem."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    pos_return = models.ForeignKey(
        POSReturn,
        on_delete=models.CASCADE,
        related_name="items",
    )
    sale_item = models.ForeignKey(
        POSSaleItem,
        on_delete=models.PROTECT,
        related_name="return_items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="pos_return_items",
    )
    product_code_snapshot = models.CharField(max_length=40)
    product_name_snapshot = models.CharField(max_length=255)
    sku_snapshot = models.CharField(max_length=64)
    barcode_snapshot = models.CharField(max_length=64, blank=True)
    size_snapshot = models.CharField(max_length=32)
    color_snapshot = models.CharField(max_length=64)
    original_unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    returned_quantity = models.PositiveIntegerField()
    is_inspected = models.BooleanField(default=False)
    inspection_condition = models.CharField(
        max_length=32,
        choices=POSReturnCondition.choices,
        default=POSReturnCondition.UNINSPECTED,
    )
    qty_restock_sellable = models.PositiveIntegerField(default=0)
    qty_quarantine = models.PositiveIntegerField(default=0)
    qty_damaged = models.PositiveIntegerField(default=0)
    qty_return_to_supplier = models.PositiveIntegerField(default=0)
    qty_dispose = models.PositiveIntegerField(default=0)
    refund_line_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        db_table = "pos_return_item"
        verbose_name = "POS Return Item"
        verbose_name_plural = "POS Return Items"
        ordering = ["sku_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["pos_return", "sale_item"],
                name="unique_sale_item_per_pos_return",
            ),
            models.CheckConstraint(condition=Q(returned_quantity__gt=0), name="pos_return_item_qty_positive"),
            models.CheckConstraint(condition=Q(original_unit_price__gt=0), name="pos_return_item_price_positive"),
            models.CheckConstraint(condition=Q(refund_line_amount__gte=0), name="pos_return_item_refund_non_neg"),
            models.CheckConstraint(
                condition=Q(refund_line_amount__lte=F("returned_quantity") * F("original_unit_price")),
                name="pos_return_item_refund_lte_line_value",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        is_inspected=False,
                        inspection_condition=POSReturnCondition.UNINSPECTED,
                        qty_restock_sellable=0,
                        qty_quarantine=0,
                        qty_damaged=0,
                        qty_return_to_supplier=0,
                        qty_dispose=0,
                    )
                    | (
                        Q(
                            is_inspected=True,
                            returned_quantity=(
                                F("qty_restock_sellable")
                                + F("qty_quarantine")
                                + F("qty_damaged")
                                + F("qty_return_to_supplier")
                                + F("qty_dispose")
                            ),
                        )
                        & ~Q(inspection_condition=POSReturnCondition.UNINSPECTED)
                    )
                ),
                name="pos_return_item_disposition_state_matches_qty",
            ),
        ]

    def __str__(self):
        return f"{self.pos_return.return_number}: {self.sku_snapshot} x {self.returned_quantity}"


class POSReturnItemSerial(models.Model):
    """Links a sold ItemSerialNumber returned through a POSReturn, recording per-serial inspection."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_return_serial_links",
    )
    pos_return = models.ForeignKey(
        POSReturn,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    return_item = models.ForeignKey(
        POSReturnItem,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    sale_item_serial = models.ForeignKey(
        POSSaleItemSerial,
        on_delete=models.PROTECT,
        related_name="return_links",
    )
    serial_item = models.ForeignKey(
        "catalog.ItemSerialNumber",
        on_delete=models.PROTECT,
        related_name="pos_return_links",
    )
    serial_number_snapshot = models.CharField(max_length=64)
    condition = models.CharField(
        max_length=32,
        choices=POSReturnDetailCondition.choices,
        blank=True,
        default="",
    )
    disposition = models.CharField(
        max_length=32,
        choices=POSReturnDisposition.choices,
        blank=True,
        default="",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "pos_return_item_serial"
        verbose_name = "POS Return Item Serial"
        verbose_name_plural = "POS Return Item Serials"
        ordering = ["serial_number_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["pos_return", "serial_item"],
                name="unique_serial_per_pos_return",
            ),
        ]

    def __str__(self):
        return f"{self.pos_return.return_number}: {self.serial_number_snapshot}"


class POSReturnItemInspectionDetail(models.Model):
    """Structured per-(condition, disposition) breakdown for a POSReturnItem."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    return_item = models.ForeignKey(
        POSReturnItem,
        on_delete=models.CASCADE,
        related_name="inspection_details",
    )
    condition = models.CharField(max_length=32, choices=POSReturnDetailCondition.choices)
    disposition = models.CharField(max_length=32, choices=POSReturnDisposition.choices)
    quantity = models.PositiveIntegerField()
    reason_code = models.CharField(max_length=40, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "pos_return_item_inspection_detail"
        verbose_name = "POS Return Item Inspection Detail"
        verbose_name_plural = "POS Return Item Inspection Details"
        ordering = ["condition", "disposition", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["return_item", "condition", "disposition"],
                name="unique_condition_disposition_per_return_item",
            ),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="pos_return_detail_qty_positive"),
            models.CheckConstraint(
                condition=(
                    Q(
                        condition=POSReturnDetailCondition.NEW_UNWORN_TAGGED,
                        disposition__in=[
                            POSReturnDisposition.RESTOCK_SELLABLE,
                            POSReturnDisposition.QUARANTINE_REVIEW,
                        ],
                    )
                    | Q(
                        condition=POSReturnDetailCondition.OPENED_SELLABLE,
                        disposition__in=[
                            POSReturnDisposition.RESTOCK_SELLABLE,
                            POSReturnDisposition.QUARANTINE_REVIEW,
                        ],
                    )
                    | Q(
                        condition=POSReturnDetailCondition.DEFECTIVE,
                        disposition__in=[
                            POSReturnDisposition.QUARANTINE_REVIEW,
                            POSReturnDisposition.DAMAGED_UNSELLABLE,
                            POSReturnDisposition.RETURN_TO_SUPPLIER,
                            POSReturnDisposition.DISPOSE_WRITEOFF,
                        ],
                    )
                    | Q(
                        condition=POSReturnDetailCondition.CUSTOMER_DAMAGED,
                        disposition__in=[
                            POSReturnDisposition.QUARANTINE_REVIEW,
                            POSReturnDisposition.DAMAGED_UNSELLABLE,
                            POSReturnDisposition.DISPOSE_WRITEOFF,
                        ],
                    )
                    | Q(
                        condition=POSReturnDetailCondition.USED_UNTAGGED,
                        disposition__in=[
                            POSReturnDisposition.QUARANTINE_REVIEW,
                            POSReturnDisposition.DAMAGED_UNSELLABLE,
                            POSReturnDisposition.DISPOSE_WRITEOFF,
                        ],
                    )
                ),
                name="pos_return_detail_valid_condition_disposition",
            ),
        ]

    def __str__(self):
        return f"{self.return_item.sku_snapshot}: {self.condition}/{self.disposition} x {self.quantity}"


class POSReturnInspectionLog(models.Model):
    """
    Append-only (ORM-enforced) inspection history preserving each inspection round per item.
    Limitations: save()/delete() raise ValidationError; raw SQL/QuerySet updates are not trigger-blocked.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_return_inspection_logs",
    )
    pos_return = models.ForeignKey(
        POSReturn,
        on_delete=models.PROTECT,
        related_name="inspection_logs",
    )
    return_item = models.ForeignKey(
        POSReturnItem,
        on_delete=models.PROTECT,
        related_name="inspection_logs",
    )
    inspection_round = models.PositiveIntegerField()
    summary_condition = models.CharField(max_length=32, choices=POSReturnCondition.choices)
    qty_restock_sellable = models.PositiveIntegerField(default=0)
    qty_quarantine = models.PositiveIntegerField(default=0)
    qty_damaged = models.PositiveIntegerField(default=0)
    qty_return_to_supplier = models.PositiveIntegerField(default=0)
    qty_dispose = models.PositiveIntegerField(default=0)
    details_snapshot = models.JSONField(default=list)
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pos_return_inspection_logs",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "pos_return_inspection_log"
        verbose_name = "POS Return Inspection Log"
        verbose_name_plural = "POS Return Inspection Logs"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["pos_return", "return_item", "created_at"], name="pos_ret_insp_log_idx"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("POSReturnInspectionLog records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("POSReturnInspectionLog records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.pos_return.return_number} / {self.return_item.sku_snapshot} round {self.inspection_round}"


class POSRefund(models.Model):
    """
    Auditable refund linked strictly to a confirmed original POSPayment.
    Cash settles at RECORDED_MANUAL; external UPI/card requires staff CONFIRMED_EXTERNAL (not gateway verification).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="pos_refunds",
    )
    pos_return = models.ForeignKey(
        POSReturn,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    original_payment = models.ForeignKey(
        POSPayment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    refund_method = models.CharField(max_length=24, choices=POSPaymentMethod.choices)
    status = models.CharField(
        max_length=24,
        choices=POSRefundStatus.choices,
        default=POSRefundStatus.REQUESTED,
        db_index=True,
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method_override_reason = models.TextField(blank=True)
    external_reference = models.CharField(max_length=128, blank=True)
    payout_notes = models.CharField(max_length=255, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="requested_pos_refunds",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_pos_refunds",
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="recorded_pos_refunds",
    )
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="confirmed_pos_refunds",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    recorded_at = models.DateTimeField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pos_refund"
        verbose_name = "POS Refund"
        verbose_name_plural = "POS Refunds"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["shop", "original_payment", "status"], name="pos_refund_orig_pay_idx"),
            models.Index(fields=["pos_return", "created_at"], name="pos_refund_ret_created_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["pos_return", "original_payment"],
                condition=~Q(status__in=[POSRefundStatus.FAILED, POSRefundStatus.CANCELLED]),
                name="unique_active_refund_per_return_payment",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="pos_refund_amount_positive"),
            models.CheckConstraint(
                condition=~(Q(refund_method=POSPaymentMethod.CASH) & Q(status=POSRefundStatus.CONFIRMED_EXTERNAL)),
                name="pos_refund_cash_never_confirmed_external",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSRefundStatus.APPROVED)
                    | (Q(approved_by__isnull=False) & Q(approved_at__isnull=False))
                ),
                name="pos_refund_approved_metadata_required",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSRefundStatus.RECORDED_MANUAL)
                    | (
                        Q(approved_by__isnull=False)
                        & Q(approved_at__isnull=False)
                        & Q(recorded_by__isnull=False)
                        & Q(recorded_at__isnull=False)
                    )
                ),
                name="pos_refund_recorded_metadata_required",
            ),
            models.CheckConstraint(
                condition=(
                    ~Q(status=POSRefundStatus.CONFIRMED_EXTERNAL)
                    | (
                        Q(approved_by__isnull=False)
                        & Q(approved_at__isnull=False)
                        & Q(recorded_by__isnull=False)
                        & Q(recorded_at__isnull=False)
                        & Q(confirmed_by__isnull=False)
                        & Q(confirmed_at__isnull=False)
                    )
                ),
                name="pos_refund_confirmed_metadata_required",
            ),
        ]

    def __str__(self):
        return f"{self.pos_return.return_number}: {self.refund_method} {self.amount} ({self.status})"

