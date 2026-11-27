import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class OperationType(models.TextChoices):
    RECEIPT = "RECEIPT", "Stock Receipt"
    ADJUSTMENT = "ADJUSTMENT", "Stock Adjustment"
    TRANSFER_CREATE = "TRANSFER_CREATE", "Transfer Create"
    TRANSFER_EDIT = "TRANSFER_EDIT", "Transfer Edit"
    TRANSFER_CANCEL = "TRANSFER_CANCEL", "Transfer Cancel"
    TRANSFER_DISPATCH = "TRANSFER_DISPATCH", "Transfer Dispatch"
    TRANSFER_RECEIVE = "TRANSFER_RECEIVE", "Transfer Receive"
    TRANSFER_RETURN = "TRANSFER_RETURN", "Transfer Return"
    TRANSFER_REDIRECT = "TRANSFER_REDIRECT", "Transfer Redirect"
    REVERSAL = "REVERSAL", "Movement Reversal"
    SALE_DEDUCTION = "SALE_DEDUCTION", "Sale Deduction"
    CUSTOMER_RETURN = "CUSTOMER_RETURN", "Customer Return"
    MKT_ORDER_RESERVE = "MKT_ORDER_RESERVE", "Marketplace Order Reserve"
    MKT_ORDER_RELEASE = "MKT_ORDER_RELEASE", "Marketplace Order Release"
    MKT_ORDER_FULFILL = "MKT_ORDER_FULFILL", "Marketplace Order Fulfill"
    SERIAL_REGISTER = "SERIAL_REGISTER", "Serial Registration"
    SERIAL_RESERVE = "SERIAL_RESERVE", "Serial Reservation"
    SERIAL_RELEASE = "SERIAL_RELEASE", "Serial Release"
    SERIAL_DAMAGE = "SERIAL_DAMAGE", "Serial Damage Retirement"
    POS_DRAFT_RESERVE = "POS_DRAFT_RESERVE", "POS Draft Reserve"
    POS_DRAFT_RELEASE = "POS_DRAFT_RELEASE", "POS Draft Release"


class MovementType(models.TextChoices):
    OPENING_STOCK = "OPENING_STOCK", "Opening Stock"
    PURCHASE_RECEIPT = "PURCHASE_RECEIPT", "Purchase Receipt"
    ADJUSTMENT_IN = "ADJUSTMENT_IN", "Adjustment In"
    ADJUSTMENT_OUT = "ADJUSTMENT_OUT", "Adjustment Out"
    TRANSFER_OUT = "TRANSFER_OUT", "Transfer Out"
    TRANSFER_IN = "TRANSFER_IN", "Transfer In"
    REVERSAL_IN = "REVERSAL_IN", "Reversal In"
    REVERSAL_OUT = "REVERSAL_OUT", "Reversal Out"
    SALE_DEDUCTION = "SALE_DEDUCTION", "Sale Deduction"
    CUSTOMER_RETURN = "CUSTOMER_RETURN", "Customer Return"
    ONLINE_ORDER_OUT = "ONLINE_ORDER_OUT", "Online Order Outflow"


INFLOW_MOVEMENT_TYPES = [
    MovementType.OPENING_STOCK,
    MovementType.PURCHASE_RECEIPT,
    MovementType.ADJUSTMENT_IN,
    MovementType.TRANSFER_IN,
    MovementType.REVERSAL_IN,
    MovementType.CUSTOMER_RETURN,
]

OUTFLOW_MOVEMENT_TYPES = [
    MovementType.ADJUSTMENT_OUT,
    MovementType.TRANSFER_OUT,
    MovementType.REVERSAL_OUT,
    MovementType.SALE_DEDUCTION,
    MovementType.ONLINE_ORDER_OUT,
]

REVERSAL_MOVEMENT_TYPES = [
    MovementType.REVERSAL_IN,
    MovementType.REVERSAL_OUT,
]


class ReasonCode(models.TextChoices):
    INITIAL_LOAD = "INITIAL_LOAD", "Initial Stock Load"
    SUPPLIER_RECEIPT = "SUPPLIER_RECEIPT", "Supplier Receipt"
    PHYSICAL_COUNT = "PHYSICAL_COUNT", "Physical Count"
    DAMAGE = "DAMAGE", "Damage"
    LOSS = "LOSS", "Loss / Shrinkage"
    FOUND = "FOUND", "Found Stock"
    CORRECTION = "CORRECTION", "Manual Correction"
    BRANCH_TRANSFER = "BRANCH_TRANSFER", "Branch Transfer"
    TRANSFER_RECOVERY = "TRANSFER_RECOVERY", "Transfer Recovery"
    MOVEMENT_REVERSAL = "MOVEMENT_REVERSAL", "Movement Reversal"


class TransferStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    DISPATCHED = "DISPATCHED", "Dispatched"
    RECEIVED = "RECEIVED", "Received"
    RETURNED = "RETURNED", "Returned"
    CANCELLED = "CANCELLED", "Cancelled"


class BranchInventory(models.Model):
    """
    Branch-level discrete SKU inventory balance.
    `reserved` stays 0 in Phase 6 (schema hook for future Phases 8/10 POS and Orders).
    `available` is derived as `on_hand - reserved`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="branch_inventories",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.CASCADE,
        related_name="inventories",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.CASCADE,
        related_name="branch_inventories",
    )
    on_hand = models.PositiveIntegerField(default=0)
    reserved = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_branch_inventory"
        verbose_name = "Branch Inventory"
        verbose_name_plural = "Branch Inventories"
        indexes = [
            models.Index(fields=["shop", "variant"], name="inv_shop_variant_idx"),
            models.Index(fields=["shop", "branch"], name="inv_shop_branch_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["branch", "variant"],
                name="unique_inventory_per_branch_variant",
            ),
            models.CheckConstraint(
                condition=Q(on_hand__gte=0),
                name="inventory_on_hand_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(reserved__gte=0),
                name="inventory_reserved_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(reserved__lte=F("on_hand")),
                name="inventory_reserved_lte_on_hand",
            ),
        ]

    @property
    def available(self) -> int:
        return self.on_hand - self.reserved

    def __str__(self):
        return f"{self.branch.code} / {self.variant.sku}: on_hand={self.on_hand}, reserved={self.reserved}"


class InventoryOperation(models.Model):
    """
    Append-only atomic operation & idempotency envelope for all mutating inventory actions.
    One InventoryOperation produces 0..N immutable StockMovement entries inside the same transaction.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="inventory_operations",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inventory_operations",
    )
    operation_type = models.CharField(
        max_length=24,
        choices=OperationType.choices,
        db_index=True,
    )
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    response_status = models.PositiveSmallIntegerField(default=201)
    response_payload = models.JSONField(default=dict)
    reference_type = models.CharField(max_length=32, blank=True)
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference_code = models.CharField(max_length=64, blank=True)
    reason = models.TextField(blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="inventory_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "inventory_operation"
        verbose_name = "Inventory Operation"
        verbose_name_plural = "Inventory Operations"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                name="unique_inventory_op_idempotency_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="inventory_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("InventoryOperation records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("InventoryOperation records are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.shop.code} / {self.operation_type} ({self.idempotency_key})"


class StockMovement(models.Model):
    """
    Append-only, immutable historical stock movement ledger.
    Reversals append a new StockMovement linked via OneToOneField `reversed_movement`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    operation = models.ForeignKey(
        InventoryOperation,
        on_delete=models.PROTECT,
        related_name="movements",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    movement_type = models.CharField(
        max_length=24,
        choices=MovementType.choices,
        db_index=True,
    )
    quantity_delta = models.IntegerField()
    before_on_hand = models.PositiveIntegerField()
    after_on_hand = models.PositiveIntegerField()
    reversed_movement = models.OneToOneField(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="reversal_movement",
    )
    reason_code = models.CharField(max_length=24, choices=ReasonCode.choices, blank=True)
    reason = models.TextField()
    reference_type = models.CharField(max_length=32, db_index=True)
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference_code = models.CharField(max_length=64, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="stock_movements",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "inventory_stock_movement"
        verbose_name = "Stock Movement"
        verbose_name_plural = "Stock Movements"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "created_at"], name="mov_shop_created_idx"),
            models.Index(fields=["shop", "branch", "created_at"], name="mov_shop_branch_created_idx"),
            models.Index(fields=["shop", "variant", "created_at"], name="mov_shop_variant_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(quantity_delta=0),
                name="movement_quantity_delta_non_zero",
            ),
            models.CheckConstraint(
                condition=Q(after_on_hand__gte=0),
                name="movement_after_on_hand_non_negative",
            ),
            models.CheckConstraint(
                condition=Q(after_on_hand=F("before_on_hand") + F("quantity_delta")),
                name="movement_balance_equation_holds",
            ),
            models.CheckConstraint(
                condition=(
                    Q(movement_type__in=INFLOW_MOVEMENT_TYPES, quantity_delta__gt=0)
                    | Q(movement_type__in=OUTFLOW_MOVEMENT_TYPES, quantity_delta__lt=0)
                ),
                name="movement_type_matches_delta_sign",
            ),
            models.CheckConstraint(
                condition=(
                    Q(movement_type__in=REVERSAL_MOVEMENT_TYPES, reversed_movement__isnull=False)
                    | (~Q(movement_type__in=REVERSAL_MOVEMENT_TYPES) & Q(reversed_movement__isnull=True))
                ),
                name="movement_reversal_link_matches_type",
            ),
            models.CheckConstraint(
                condition=Q(reversed_movement__isnull=True) | ~Q(reversed_movement=F("id")),
                name="movement_cannot_reverse_self",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("StockMovement ledger entries are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("StockMovement ledger entries are immutable and cannot be deleted.")

    def __str__(self):
        return f"{self.branch.code} / {self.variant.sku} {self.movement_type} ({self.quantity_delta:+d})"


class BranchTransfer(models.Model):
    """
    Intra-shop stock transfer lifecycle:
    DRAFT -> DISPATCHED -> RECEIVED (or RETURNED recovery, or CANCELLED from DRAFT).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="branch_transfers",
    )
    transfer_number = models.CharField(max_length=40)
    source_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="outgoing_transfers",
    )
    destination_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="incoming_transfers",
    )
    received_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="received_transfers",
    )
    status = models.CharField(
        max_length=20,
        choices=TransferStatus.choices,
        default=TransferStatus.DRAFT,
        db_index=True,
    )
    notes = models.TextField(blank=True)
    recovery_reason = models.TextField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_transfers",
    )
    dispatched_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="dispatched_transfers",
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="received_transfers",
    )
    returned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="returned_transfers",
    )
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="cancelled_transfers",
    )
    dispatched_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    returned_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "inventory_branch_transfer"
        verbose_name = "Branch Transfer"
        verbose_name_plural = "Branch Transfers"
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "transfer_number"],
                name="unique_transfer_number_per_shop",
            ),
            models.CheckConstraint(
                condition=~Q(source_branch=F("destination_branch")),
                name="transfer_source_ne_destination",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.transfer_number} ({self.status})"


class BranchTransferItem(models.Model):
    """Discrete unit transfer line item."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    transfer = models.ForeignKey(
        BranchTransfer,
        on_delete=models.CASCADE,
        related_name="items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="transfer_items",
    )
    quantity = models.PositiveIntegerField()

    class Meta:
        db_table = "inventory_branch_transfer_item"
        verbose_name = "Branch Transfer Item"
        verbose_name_plural = "Branch Transfer Items"
        constraints = [
            models.UniqueConstraint(
                fields=["transfer", "variant"],
                name="unique_variant_per_transfer",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gt=0),
                name="transfer_item_quantity_positive",
            ),
        ]

    def __str__(self):
        return f"{self.transfer.transfer_number}: {self.variant.sku} x {self.quantity}"


class BranchTransferItemSerial(models.Model):
    """Exact ItemSerialNumber allocated/in-transit for a BranchTransferItem."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="transfer_serial_links",
    )
    transfer = models.ForeignKey(
        BranchTransfer,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    transfer_item = models.ForeignKey(
        BranchTransferItem,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    serial_item = models.ForeignKey(
        "catalog.ItemSerialNumber",
        on_delete=models.PROTECT,
        related_name="transfer_links",
    )
    serial_number_snapshot = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "inventory_branch_transfer_item_serial"
        verbose_name = "Branch Transfer Item Serial"
        verbose_name_plural = "Branch Transfer Item Serials"
        ordering = ["serial_number_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["transfer", "serial_item"],
                name="unique_serial_per_transfer",
            ),
        ]

    def __str__(self):
        return f"{self.transfer.transfer_number}: {self.serial_number_snapshot}"
