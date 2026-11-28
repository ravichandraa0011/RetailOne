import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class FulfillmentType(models.TextChoices):
    DELIVERY = "DELIVERY", "Delivery"
    PICKUP = "PICKUP", "Store Pickup"


class OrderPaymentMethod(models.TextChoices):
    CASH_ON_DELIVERY = "CASH_ON_DELIVERY", "Cash on Delivery"
    PAY_AT_PICKUP = "PAY_AT_PICKUP", "Pay at Pickup"
    ONLINE_PREPAID = "ONLINE_PREPAID", "Online Prepaid (PA)"


class MarketplacePaymentMethodSummary(models.TextChoices):
    CASH_ON_DELIVERY = "CASH_ON_DELIVERY", "Cash on Delivery"
    PAY_AT_PICKUP = "PAY_AT_PICKUP", "Pay at Pickup"
    ONLINE_PREPAID = "ONLINE_PREPAID", "Online Prepaid (PA)"
    MIXED = "MIXED", "Mixed Offline Methods"


class OrderPaymentStatus(models.TextChoices):
    UNPAID = "UNPAID", "Unpaid"
    PAYMENT_PENDING = "PAYMENT_PENDING", "Payment Pending"
    AUTHORIZED = "AUTHORIZED", "Authorized"
    PAID = "PAID", "Paid"
    FAILED = "FAILED", "Payment Failed"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "Partially Refunded"
    REFUNDED = "REFUNDED", "Refunded"


class ShopOrderStatus(models.TextChoices):
    PLACED = "PLACED", "Placed"
    CONFIRMED = "CONFIRMED", "Confirmed"
    PACKED = "PACKED", "Packed"
    READY_FOR_PICKUP = "READY_FOR_PICKUP", "Ready for Pickup"
    DISPATCHED = "DISPATCHED", "Dispatched"
    DELIVERED = "DELIVERED", "Delivered"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED_BY_BUYER = "CANCELLED_BY_BUYER", "Cancelled by Buyer"
    CANCELLED_BY_SELLER = "CANCELLED_BY_SELLER", "Cancelled by Seller"


class MarketplaceOrderStatus(models.TextChoices):
    PLACED = "PLACED", "Placed"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    PARTIALLY_CANCELLED = "PARTIALLY_CANCELLED", "Partially Cancelled"
    PARTIALLY_COMPLETED = "PARTIALLY_COMPLETED", "Partially Completed"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class OrderActorRole(models.TextChoices):
    BUYER = "BUYER", "Buyer"
    SELLER = "SELLER", "Seller"
    SYSTEM = "SYSTEM", "System"


class BuyerOrderOperationType(models.TextChoices):
    MKT_CHECKOUT = "MKT_CHECKOUT", "Marketplace Checkout"
    MKT_ORDER_CANCEL = "MKT_ORDER_CANCEL", "Marketplace Order Cancel"
    MKT_SHOP_ORDER_CANCEL = "MKT_SHOP_ORDER_CANCEL", "Marketplace Shop Order Cancel"
    MKT_ORDER_RETURN_CREATE = "MKT_ORDER_RETURN_CREATE", "Marketplace Order Return Create"


class ShopOrderOperationType(models.TextChoices):
    SHOP_ORDER_CONFIRM = "SHOP_ORDER_CONFIRM", "Confirm Shop Order"
    SHOP_ORDER_PACK = "SHOP_ORDER_PACK", "Pack Shop Order"
    SHOP_ORDER_READY_PICKUP = "SHOP_ORDER_READY_PICKUP", "Mark Ready for Pickup"
    SHOP_ORDER_DISPATCH = "SHOP_ORDER_DISPATCH", "Dispatch Shop Order"
    SHOP_ORDER_DELIVER = "SHOP_ORDER_DELIVER", "Mark Delivered"
    SHOP_ORDER_COMPLETE = "SHOP_ORDER_COMPLETE", "Complete Shop Order"
    SHOP_ORDER_CANCEL = "SHOP_ORDER_CANCEL", "Seller Cancel Shop Order"
    SHOP_ORDER_ASSIGN_SERIALS = "SHOP_ORDER_ASSIGN_SERIALS", "Assign Shop Order Serials"
    SHOP_ORDER_RETURN_INSPECT = "SHOP_ORDER_RETURN_INSPECT", "Inspect Order Return"
    SHOP_ORDER_RETURN_COMPLETE = "SHOP_ORDER_RETURN_COMPLETE", "Complete Order Return"


class ShopOrderReturnStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    INSPECTED = "INSPECTED", "Inspected"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class OrderReturnDisposition(models.TextChoices):
    RESTOCK_SELLABLE = "RESTOCK_SELLABLE", "Restock as Sellable"
    DAMAGED_UNSELLABLE = "DAMAGED_UNSELLABLE", "Damaged / Unsellable"
    QUARANTINE_REVIEW = "QUARANTINE_REVIEW", "Quarantine / Hold for Review"


class Cart(models.Model):
    """Persistent shopping cart owned by a consumer User across multiple shops."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="marketplace_cart",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_cart"
        verbose_name = "Marketplace Cart"
        verbose_name_plural = "Marketplace Carts"

    def __str__(self):
        return f"Cart({self.user.email})"


class CartItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cart = models.ForeignKey(
        Cart,
        on_delete=models.CASCADE,
        related_name="items",
    )
    listing_variant = models.ForeignKey(
        "marketplace.MarketplaceListingVariant",
        on_delete=models.CASCADE,
        related_name="cart_items",
    )
    quantity = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_cart_item"
        verbose_name = "Cart Item"
        verbose_name_plural = "Cart Items"
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["cart", "listing_variant"],
                name="unique_cart_listing_variant",
            ),
            models.CheckConstraint(
                condition=Q(quantity__gte=1),
                name="cart_item_quantity_positive",
            ),
        ]


class MarketplaceOrderCounter(models.Model):
    """Locked singleton counter allocating global parent MarketplaceOrder numbers."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    next_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_marketplace_counter"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="orders_marketplace_counter_singleton"),
            models.CheckConstraint(condition=Q(next_seq__gte=1), name="orders_marketplace_counter_positive"),
        ]


class ShopOrderCounter(models.Model):
    """Locked per-shop counter allocating concurrency-safe ShopOrder & ShopOrderReturn numbers."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="order_counter",
    )
    next_order_seq = models.PositiveIntegerField(default=1)
    next_return_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_shop_counter"
        constraints = [
            models.CheckConstraint(condition=Q(next_order_seq__gte=1), name="orders_shop_counter_positive"),
            models.CheckConstraint(condition=Q(next_return_seq__gte=1), name="orders_shop_counter_ret_positive"),
        ]


class MarketplaceOrder(models.Model):
    """
    Parent multi-shop consumer order envelope. Splits cleanly into one child ShopOrder
    per participating shop. Always remains UNPAID in Phase 9 (no gateway or settlement).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_number = models.CharField(max_length=32, unique=True)
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="marketplace_orders",
    )
    status = models.CharField(
        max_length=24,
        choices=MarketplaceOrderStatus.choices,
        default=MarketplaceOrderStatus.PLACED,
        db_index=True,
    )
    payment_method_summary = models.CharField(
        max_length=24,
        choices=MarketplacePaymentMethodSummary.choices,
    )
    payment_status = models.CharField(
        max_length=20,
        choices=OrderPaymentStatus.choices,
        default=OrderPaymentStatus.UNPAID,
    )
    currency = models.CharField(max_length=3, default="INR")
    subtotal_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)

    buyer_name = models.CharField(max_length=150)
    buyer_email = models.EmailField()
    buyer_phone = models.CharField(max_length=30)

    shipping_recipient_name = models.CharField(max_length=150, blank=True, default="")
    shipping_phone = models.CharField(max_length=30, blank=True, default="")
    shipping_address_line1 = models.CharField(max_length=255, blank=True, default="")
    shipping_address_line2 = models.CharField(max_length=255, blank=True, default="")
    shipping_city = models.CharField(max_length=100, blank=True, default="")
    shipping_state = models.CharField(max_length=100, blank=True, default="")
    shipping_postal_code = models.CharField(max_length=20, blank=True, default="")
    shipping_country = models.CharField(max_length=100, blank=True, default="India")
    buyer_notes = models.TextField(blank=True, default="")

    placed_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_marketplace_order"
        verbose_name = "Marketplace Order"
        verbose_name_plural = "Marketplace Orders"
        ordering = ["-placed_at", "-id"]
        indexes = [
            models.Index(fields=["buyer", "placed_at"], name="mkt_order_buyer_placed_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method_summary__in=[
                            MarketplacePaymentMethodSummary.CASH_ON_DELIVERY,
                            MarketplacePaymentMethodSummary.PAY_AT_PICKUP,
                            MarketplacePaymentMethodSummary.MIXED,
                        ],
                        payment_status=OrderPaymentStatus.UNPAID,
                    )
                    | Q(payment_method_summary=MarketplacePaymentMethodSummary.ONLINE_PREPAID)
                ),
                name="mkt_order_payment_method_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(subtotal_amount__gt=0) & Q(total_amount=F("subtotal_amount")),
                name="mkt_order_totals_positive_no_shipping",
            ),
        ]

    def __str__(self):
        return f"{self.order_number} ({self.status})"


class ShopOrder(models.Model):
    """Shop-isolated child order allocated to the shop's single default fulfillment branch."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    marketplace_order = models.ForeignKey(
        MarketplaceOrder,
        on_delete=models.PROTECT,
        related_name="shop_orders",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="online_orders",
    )
    fulfillment_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="fulfillment_orders",
    )
    order_number = models.CharField(max_length=40)
    fulfillment_type = models.CharField(max_length=16, choices=FulfillmentType.choices)
    payment_method = models.CharField(max_length=24, choices=OrderPaymentMethod.choices)
    payment_status = models.CharField(
        max_length=20,
        choices=OrderPaymentStatus.choices,
        default=OrderPaymentStatus.UNPAID,
    )
    status = models.CharField(
        max_length=24,
        choices=ShopOrderStatus.choices,
        default=ShopOrderStatus.PLACED,
        db_index=True,
    )
    currency = models.CharField(max_length=3, default="INR")
    shop_name_snapshot = models.CharField(max_length=255)
    branch_name_snapshot = models.CharField(max_length=255)
    branch_code_snapshot = models.CharField(max_length=32)
    pickup_address_snapshot = models.TextField(blank=True, default="")
    subtotal_amount = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    buyer_notes = models.TextField(blank=True, default="")
    seller_notes = models.TextField(blank=True, default="")
    cancellation_reason = models.TextField(blank=True, default="")

    confirmed_at = models.DateTimeField(null=True, blank=True)
    packed_at = models.DateTimeField(null=True, blank=True)
    ready_for_pickup_at = models.DateTimeField(null=True, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_shop_order"
        verbose_name = "Shop Order"
        verbose_name_plural = "Shop Orders"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"], name="shop_order_status_idx"),
            models.Index(fields=["shop", "fulfillment_branch", "status"], name="shop_order_branch_status_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "order_number"],
                name="unique_shop_order_number_per_shop",
            ),
            models.UniqueConstraint(
                fields=["marketplace_order", "shop"],
                name="unique_shop_order_per_marketplace_order_shop",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        payment_method__in=[
                            OrderPaymentMethod.CASH_ON_DELIVERY,
                            OrderPaymentMethod.PAY_AT_PICKUP,
                        ],
                        payment_status=OrderPaymentStatus.UNPAID,
                    )
                    | Q(payment_method=OrderPaymentMethod.ONLINE_PREPAID)
                ),
                name="shop_order_payment_method_status_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        fulfillment_type=FulfillmentType.DELIVERY,
                        payment_method__in=[
                            OrderPaymentMethod.CASH_ON_DELIVERY,
                            OrderPaymentMethod.ONLINE_PREPAID,
                        ],
                    )
                    | Q(
                        fulfillment_type=FulfillmentType.PICKUP,
                        payment_method__in=[
                            OrderPaymentMethod.PAY_AT_PICKUP,
                            OrderPaymentMethod.ONLINE_PREPAID,
                        ],
                    )
                ),
                name="shop_order_fulfillment_payment_pairing",
            ),
            models.CheckConstraint(
                condition=Q(subtotal_amount__gt=0) & Q(total_amount=F("subtotal_amount")),
                name="shop_order_totals_positive_no_shipping",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.order_number} [{self.status}]"


class ShopOrderItem(models.Model):
    """Immutable line snapshot with reservation balance tracking per ShopOrder line."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop_order = models.ForeignKey(
        ShopOrder,
        on_delete=models.PROTECT,
        related_name="items",
    )
    listing_variant = models.ForeignKey(
        "marketplace.MarketplaceListingVariant",
        on_delete=models.PROTECT,
        related_name="order_items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="marketplace_order_items",
    )
    allocated_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="allocated_order_items",
    )
    product_name_snapshot = models.CharField(max_length=255)
    sku_snapshot = models.CharField(max_length=100)
    size_snapshot = models.CharField(max_length=32, blank=True, default="")
    color_snapshot = models.CharField(max_length=64, blank=True, default="")
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    quantity = models.PositiveIntegerField()
    reserved_quantity = models.PositiveIntegerField()
    line_total = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "orders_shop_order_item"
        verbose_name = "Shop Order Item"
        verbose_name_plural = "Shop Order Items"
        ordering = ["sku_snapshot", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(unit_price__gt=0), name="shop_order_item_unit_price_positive"),
            models.CheckConstraint(condition=Q(quantity__gte=1), name="shop_order_item_quantity_positive"),
            models.CheckConstraint(
                condition=Q(reserved_quantity__lte=F("quantity")),
                name="shop_order_item_reserved_lte_qty",
            ),
        ]


class ShopOrderItemSerial(models.Model):
    """Links a specific ItemSerialNumber reserved or sold on a ShopOrderItem."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="order_serial_links",
    )
    shop_order = models.ForeignKey(
        ShopOrder,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    shop_order_item = models.ForeignKey(
        ShopOrderItem,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    serial_item = models.ForeignKey(
        "catalog.ItemSerialNumber",
        on_delete=models.PROTECT,
        related_name="shop_order_links",
    )
    serial_number_snapshot = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "orders_shop_order_item_serial"
        verbose_name = "Shop Order Item Serial"
        verbose_name_plural = "Shop Order Item Serials"
        ordering = ["serial_number_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop_order", "serial_item"],
                name="unique_serial_per_shop_order",
            ),
        ]

    def __str__(self):
        return f"{self.shop_order.order_number}: {self.serial_number_snapshot}"


class ShopOrderReturn(models.Model):
    """Customer return against a delivered/completed marketplace ShopOrder."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="order_returns",
    )
    shop_order = models.ForeignKey(
        ShopOrder,
        on_delete=models.PROTECT,
        related_name="returns",
    )
    marketplace_order = models.ForeignKey(
        MarketplaceOrder,
        on_delete=models.PROTECT,
        related_name="order_returns",
    )
    return_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        related_name="order_returns",
    )
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="marketplace_order_returns",
    )
    inventory_operation = models.ForeignKey(
        "inventory.InventoryOperation",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_returns",
    )
    return_number = models.CharField(max_length=40)
    status = models.CharField(
        max_length=20,
        choices=ShopOrderReturnStatus.choices,
        default=ShopOrderReturnStatus.REQUESTED,
        db_index=True,
    )
    reason = models.TextField(blank=True, default="")
    notes = models.TextField(blank=True, default="")
    inspection_notes = models.TextField(blank=True, default="")
    inspected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="inspected_order_returns",
    )
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="completed_order_returns",
    )
    inspected_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "orders_shop_order_return"
        verbose_name = "Shop Order Return"
        verbose_name_plural = "Shop Order Returns"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "return_number"],
                name="unique_order_return_number_per_shop",
            ),
        ]

    def __str__(self):
        return f"{self.return_number} ({self.shop_order.order_number})"


class ShopOrderReturnItem(models.Model):
    """Line item belonging to a ShopOrderReturn."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order_return = models.ForeignKey(
        ShopOrderReturn,
        on_delete=models.CASCADE,
        related_name="items",
    )
    shop_order_item = models.ForeignKey(
        ShopOrderItem,
        on_delete=models.PROTECT,
        related_name="return_items",
    )
    variant = models.ForeignKey(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="order_return_items",
    )
    product_name_snapshot = models.CharField(max_length=255)
    sku_snapshot = models.CharField(max_length=100)
    quantity = models.PositiveIntegerField()
    qty_restock = models.PositiveIntegerField(default=0)
    qty_damaged = models.PositiveIntegerField(default=0)
    qty_quarantine = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default="")

    class Meta:
        db_table = "orders_shop_order_return_item"
        verbose_name = "Shop Order Return Item"
        verbose_name_plural = "Shop Order Return Items"
        ordering = ["sku_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order_return", "shop_order_item"],
                name="unique_order_item_per_order_return",
            ),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="shop_order_return_item_qty_positive"),
        ]


class ShopOrderReturnItemSerial(models.Model):
    """Links an individual returned serial to a ShopOrderReturnItem and its inspection disposition."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="order_return_serial_links",
    )
    order_return = models.ForeignKey(
        ShopOrderReturn,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    return_item = models.ForeignKey(
        ShopOrderReturnItem,
        on_delete=models.CASCADE,
        related_name="serial_links",
    )
    shop_order_item_serial = models.ForeignKey(
        ShopOrderItemSerial,
        on_delete=models.PROTECT,
        related_name="return_links",
    )
    serial_item = models.ForeignKey(
        "catalog.ItemSerialNumber",
        on_delete=models.PROTECT,
        related_name="order_return_links",
    )
    serial_number_snapshot = models.CharField(max_length=64)
    disposition = models.CharField(
        max_length=32,
        choices=OrderReturnDisposition.choices,
        blank=True,
        default="",
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "orders_shop_order_return_item_serial"
        verbose_name = "Shop Order Return Item Serial"
        verbose_name_plural = "Shop Order Return Item Serials"
        ordering = ["serial_number_snapshot", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["order_return", "serial_item"],
                name="unique_serial_per_order_return",
            ),
        ]


class OrderStatusHistory(models.Model):
    """Append-only status audit trail for every ShopOrder transition."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop_order = models.ForeignKey(
        ShopOrder,
        on_delete=models.PROTECT,
        related_name="status_history",
    )
    from_status = models.CharField(max_length=24, blank=True, default="")
    to_status = models.CharField(max_length=24)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="order_status_events",
    )
    actor_role = models.CharField(max_length=16, choices=OrderActorRole.choices)
    reason = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "orders_status_history"
        verbose_name = "Order Status History"
        verbose_name_plural = "Order Status Histories"
        ordering = ["created_at", "id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("OrderStatusHistory records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("OrderStatusHistory records are immutable and cannot be deleted.")


class BuyerOrderOperation(models.Model):
    """Buyer-scoped persisted idempotency envelope for marketplace checkout and cancellations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="buyer_order_operations",
    )
    marketplace_order = models.ForeignKey(
        MarketplaceOrder,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="buyer_operations",
    )
    operation_type = models.CharField(max_length=32, choices=BuyerOrderOperationType.choices, db_index=True)
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    is_finalized = models.BooleanField(default=False, db_index=True)
    response_status = models.PositiveSmallIntegerField(default=201)
    response_payload = models.JSONField(default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="acted_buyer_order_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "orders_buyer_operation"
        verbose_name = "Buyer Order Operation"
        verbose_name_plural = "Buyer Order Operations"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["buyer", "idempotency_key"],
                name="unique_buyer_order_op_idempotency",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="buyer_order_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("BuyerOrderOperation records are immutable and cannot be updated via save().")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("BuyerOrderOperation records are immutable and cannot be deleted.")


class ShopOrderOperation(models.Model):
    """Shop-scoped persisted idempotency envelope for seller order fulfillment and cancellations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="shop_order_operations",
    )
    shop_order = models.ForeignKey(
        ShopOrder,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="seller_operations",
    )
    operation_type = models.CharField(max_length=32, choices=ShopOrderOperationType.choices, db_index=True)
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    is_finalized = models.BooleanField(default=False, db_index=True)
    response_status = models.PositiveSmallIntegerField(default=200)
    response_payload = models.JSONField(default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="acted_shop_order_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "orders_shop_operation"
        verbose_name = "Shop Order Operation"
        verbose_name_plural = "Shop Order Operations"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "idempotency_key"],
                name="unique_shop_order_op_idempotency",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="shop_order_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("ShopOrderOperation records are immutable and cannot be updated via save().")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("ShopOrderOperation records are immutable and cannot be deleted.")
