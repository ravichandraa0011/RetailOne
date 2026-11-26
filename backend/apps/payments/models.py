import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Length, Trim
from django.db.models.lookups import GreaterThan


class PaymentProviderType(models.TextChoices):
    SANDBOX_MOCK = "SANDBOX_MOCK", "Sandbox Mock Provider"
    RAZORPAY_ROUTE = "RAZORPAY_ROUTE", "Razorpay Route (Deferred Live Integration)"


class SellerKYCStatus(models.TextChoices):
    NOT_STARTED = "NOT_STARTED", "Not Started"
    PENDING_KYC = "PENDING_KYC", "Pending KYC"
    ACTIVE = "ACTIVE", "Verified & Active"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION", "Needs Clarification"
    SUSPENDED = "SUSPENDED", "Suspended"


class MarketplacePaymentStatus(models.TextChoices):
    CREATED = "CREATED", "Created"
    PENDING = "PENDING", "Pending Payment"
    AUTHORIZED = "AUTHORIZED", "Authorized"
    CAPTURED = "CAPTURED", "Captured"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED", "Partially Refunded"
    REFUNDED = "REFUNDED", "Refunded"


class PaymentVerificationSource(models.TextChoices):
    NONE = "NONE", "Not Yet Verified"
    CALLBACK_SIGNATURE = "CALLBACK_SIGNATURE", "Server Callback Signature + Fetch"
    WEBHOOK = "WEBHOOK", "Signed Webhook"
    PROVIDER_FETCH = "PROVIDER_FETCH", "Provider API Reconciliation"


class PaymentAttemptStatus(models.TextChoices):
    INITIATING = "INITIATING", "Initiating Provider Session"
    PENDING = "PENDING", "Awaiting Customer Payment"
    SUCCEEDED = "SUCCEEDED", "Succeeded"
    FAILED = "FAILED", "Failed"
    EXPIRED = "EXPIRED", "Expired"
    CANCELLED = "CANCELLED", "Cancelled"


class ShopAllocationStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Capture"
    TRANSFER_INITIATED = "TRANSFER_INITIATED", "Transfer Initiated"
    ALLOCATED = "ALLOCATED", "Allocated in PA Escrow"
    SETTLED = "SETTLED", "Settled to Seller"
    PARTIALLY_REVERSED = "PARTIALLY_REVERSED", "Partially Reversed"
    REVERSED = "REVERSED", "Reversed"


class MarketplaceRefundStatus(models.TextChoices):
    REQUESTED = "REQUESTED", "Requested"
    APPROVED = "APPROVED", "Approved by Shop Manager"
    INITIATED = "INITIATED", "Initiated with Provider"
    PROCESSED = "PROCESSED", "Processed"
    FAILED = "FAILED", "Failed"
    CANCELLED = "CANCELLED", "Cancelled"


class RefundClawbackStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Reversal"
    REVERSED = "REVERSED", "Transfer Reversed"
    OFFSET_NEXT_SETTLEMENT = "OFFSET_NEXT_SETTLEMENT", "Offset Against Next Settlement"
    FAILED = "FAILED", "Reversal Failed"


class SellerSettlementStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    INITIATED = "INITIATED", "Initiated by PA"
    SETTLED = "SETTLED", "Settled to Seller Bank"
    FAILED = "FAILED", "Failed"
    REVERSED = "REVERSED", "Reversed"


class WebhookProcessingStatus(models.TextChoices):
    RECEIVED = "RECEIVED", "Received"
    PROCESSED = "PROCESSED", "Processed"
    IGNORED_DUPLICATE = "IGNORED_DUPLICATE", "Ignored Duplicate"
    FAILED = "FAILED", "Failed"


class LedgerAccountCode(models.TextChoices):
    PA_ESCROW_CONTROL = "PA_ESCROW_CONTROL", "PA Escrow Control Account"
    SELLER_PAYABLE = "SELLER_PAYABLE", "Seller Payable Account"
    PLATFORM_COMMISSION = "PLATFORM_COMMISSION", "Platform Commission Revenue"
    REFUND_CLEARING = "REFUND_CLEARING", "Customer Refund Clearing"
    SELLER_BANK_SETTLED = "SELLER_BANK_SETTLED", "Seller Bank Settled Outflow"


class LedgerDirection(models.TextChoices):
    DEBIT = "DEBIT", "Debit"
    CREDIT = "CREDIT", "Credit"


class PaymentOperationScope(models.TextChoices):
    BUYER = "BUYER", "Buyer Scope"
    SHOP = "SHOP", "Shop Scope"
    WEBHOOK = "WEBHOOK", "Webhook Scope"


class PaymentOperationType(models.TextChoices):
    PAY_INITIATE = "PAY_INITIATE", "Initiate Payment"
    PAY_RETRY = "PAY_RETRY", "Retry Payment"
    PAY_VERIFY = "PAY_VERIFY", "Verify Payment"
    PAY_CANCEL = "PAY_CANCEL", "Cancel Payment"
    REFUND_REQUEST = "REFUND_REQUEST", "Request Refund"
    REFUND_APPROVE = "REFUND_APPROVE", "Approve Refund"
    REFUND_EXECUTE = "REFUND_EXECUTE", "Execute Approved Refund"
    REFUND_CANCEL = "REFUND_CANCEL", "Cancel Refund Request"
    SETTLEMENT_CREATE = "SETTLEMENT_CREATE", "Create Seller Settlement"
    SETTLEMENT_SETTLE = "SETTLEMENT_SETTLE", "Mark Settlement Settled"
    ONBOARDING_UPDATE = "ONBOARDING_UPDATE", "Update Merchant Profile"
    COMMISSION_UPDATE = "COMMISSION_UPDATE", "Update Commission Config"


class PaymentSequenceCounter(models.Model):
    """Singleton counter allocating unique PAY-######, RFD-######, STL-###### numbers."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    next_payment_seq = models.PositiveIntegerField(default=1)
    next_refund_seq = models.PositiveIntegerField(default=1)
    next_settlement_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_sequence_counter"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="payments_counter_singleton"),
            models.CheckConstraint(
                condition=Q(next_payment_seq__gte=1) & Q(next_refund_seq__gte=1) & Q(next_settlement_seq__gte=1),
                name="payments_counter_positive",
            ),
        ]


class SellerMerchantProfile(models.Model):
    """
    Non-sensitive PA merchant onboarding metadata per Shop.
    Stores ONLY provider sub-merchant reference ID and KYC state — never raw bank credentials,
    PAN numbers, CVV, UPI PIN, or raw KYC documents.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="merchant_payment_profile",
    )
    provider = models.CharField(
        max_length=24,
        choices=PaymentProviderType.choices,
        default=PaymentProviderType.SANDBOX_MOCK,
    )
    provider_account_id = models.CharField(max_length=128, blank=True, default="")
    kyc_status = models.CharField(
        max_length=24,
        choices=SellerKYCStatus.choices,
        default=SellerKYCStatus.NOT_STARTED,
        db_index=True,
    )
    bank_account_last4 = models.CharField(max_length=4, blank=True, default="")
    settlements_enabled = models.BooleanField(default=False)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="updated_merchant_payment_profiles",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_seller_merchant_profile"
        verbose_name = "Seller Merchant Profile"
        verbose_name_plural = "Seller Merchant Profiles"
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_account_id"],
                condition=~Q(provider_account_id=""),
                name="unique_provider_account_id",
            ),
        ]


class PlatformCommissionConfig(models.Model):
    """
    Optional basis-point commission configuration (default 0 bps).
    `shop=None` denotes platform default; non-null `shop` denotes shop-level override.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="commission_configs",
    )
    rate_bps = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_commission_configs",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_commission_config"
        constraints = [
            models.CheckConstraint(condition=Q(rate_bps__lte=5000), name="payments_commission_bps_cap"),
            models.UniqueConstraint(
                fields=["shop"],
                condition=Q(is_active=True, shop__isnull=False),
                name="unique_active_commission_per_shop",
            ),
            models.UniqueConstraint(
                fields=["is_active"],
                condition=Q(is_active=True, shop__isnull=True),
                name="unique_active_global_commission",
            ),
        ]


class MarketplacePayment(models.Model):
    """Parent gateway payment record linked to a MarketplaceOrder."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment_number = models.CharField(max_length=32, unique=True)
    marketplace_order = models.ForeignKey(
        "orders.MarketplaceOrder",
        on_delete=models.PROTECT,
        related_name="payments",
    )
    buyer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="marketplace_payments",
    )
    provider = models.CharField(
        max_length=24,
        choices=PaymentProviderType.choices,
        default=PaymentProviderType.SANDBOX_MOCK,
    )
    currency = models.CharField(max_length=3, default="INR")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    captured_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    status = models.CharField(
        max_length=24,
        choices=MarketplacePaymentStatus.choices,
        default=MarketplacePaymentStatus.CREATED,
        db_index=True,
    )
    provider_order_id = models.CharField(max_length=128, blank=True, default="")
    provider_payment_id = models.CharField(max_length=128, blank=True, default="")
    verified_via = models.CharField(
        max_length=24,
        choices=PaymentVerificationSource.choices,
        default=PaymentVerificationSource.NONE,
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_marketplace_payment"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["marketplace_order"],
                condition=~Q(status__in=[MarketplacePaymentStatus.FAILED, MarketplacePaymentStatus.CANCELLED]),
                name="unique_active_payment_per_mkt_order",
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_order_id"],
                condition=~Q(provider_order_id=""),
                name="unique_payment_provider_order_id",
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_payment_id"],
                condition=~Q(provider_payment_id=""),
                name="unique_payment_provider_payment_id",
            ),
            models.CheckConstraint(
                condition=(
                    Q(amount__gt=0)
                    & Q(captured_amount__gte=0)
                    & Q(captured_amount__lte=F("amount"))
                    & Q(refunded_amount__gte=0)
                    & Q(refunded_amount__lte=F("captured_amount"))
                ),
                name="payments_marketplace_payment_amounts_valid",
            ),
        ]


class PaymentAttempt(models.Model):
    """Per-session gateway order initiation/retry attempt linked to MarketplacePayment."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    marketplace_payment = models.ForeignKey(
        MarketplacePayment,
        on_delete=models.PROTECT,
        related_name="attempts",
    )
    attempt_number = models.PositiveIntegerField()
    idempotency_key = models.CharField(max_length=128)
    provider = models.CharField(max_length=24, choices=PaymentProviderType.choices)
    provider_order_id = models.CharField(max_length=128, blank=True, default="")
    provider_payment_id = models.CharField(max_length=128, blank=True, default="")
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="INR")
    status = models.CharField(
        max_length=20,
        choices=PaymentAttemptStatus.choices,
        default=PaymentAttemptStatus.INITIATING,
        db_index=True,
    )
    failure_code = models.CharField(max_length=64, blank=True, default="")
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_attempt"
        ordering = ["attempt_number", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["marketplace_payment", "attempt_number"],
                name="unique_attempt_number_per_payment",
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_order_id"],
                condition=~Q(provider_order_id=""),
                name="unique_attempt_provider_order_id",
            ),
            models.CheckConstraint(condition=Q(amount_paise__gt=0), name="payments_attempt_paise_positive"),
        ]


class ShopPaymentAllocation(models.Model):
    """Per-shop split share of a captured MarketplacePayment (0 TCS in Phase 10, 0 bps default commission)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    marketplace_payment = models.ForeignKey(
        MarketplacePayment,
        on_delete=models.PROTECT,
        related_name="allocations",
    )
    shop_order = models.OneToOneField(
        "orders.ShopOrder",
        on_delete=models.PROTECT,
        related_name="payment_allocation",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="payment_allocations",
    )
    currency = models.CharField(max_length=3, default="INR")
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_bps_applied = models.PositiveIntegerField(default=0)
    platform_fee_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tcs_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_configured = models.BooleanField(default=False)
    net_seller_amount = models.DecimalField(max_digits=12, decimal_places=2)
    refunded_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    provider_transfer_id = models.CharField(max_length=128, blank=True, default="")
    status = models.CharField(
        max_length=24,
        choices=ShopAllocationStatus.choices,
        default=ShopAllocationStatus.PENDING,
        db_index=True,
    )
    allocated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_shop_allocation"
        indexes = [
            models.Index(fields=["shop", "status", "created_at"], name="pay_alloc_shop_st_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["marketplace_payment", "shop_order"],
                name="unique_payment_allocation_per_shop_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(gross_amount__gt=0)
                    & Q(platform_fee_amount__gte=0)
                    & Q(tcs_amount=0)
                    & Q(tax_configured=False)
                    & Q(net_seller_amount=F("gross_amount") - F("platform_fee_amount"))
                    & Q(refunded_amount__gte=0)
                    & Q(refunded_amount__lte=F("gross_amount"))
                ),
                name="payments_alloc_math_and_no_tcs_phase10",
            ),
        ]


class MarketplaceRefund(models.Model):
    """
    Shop-order-scoped online refund requiring explicit Shop Manager approval (D5)
    before invoking the provider refund endpoint.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    refund_number = models.CharField(max_length=32, unique=True)
    marketplace_payment = models.ForeignKey(
        MarketplacePayment,
        on_delete=models.PROTECT,
        related_name="refunds",
    )
    marketplace_order = models.ForeignKey(
        "orders.MarketplaceOrder",
        on_delete=models.PROTECT,
        related_name="online_refunds",
    )
    shop_order = models.ForeignKey(
        "orders.ShopOrder",
        on_delete=models.PROTECT,
        related_name="online_refunds",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="online_refunds",
    )
    provider = models.CharField(max_length=24, choices=PaymentProviderType.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="INR")
    status = models.CharField(
        max_length=20,
        choices=MarketplaceRefundStatus.choices,
        default=MarketplaceRefundStatus.REQUESTED,
        db_index=True,
    )
    provider_refund_id = models.CharField(max_length=128, blank=True, default="")
    reason = models.TextField()
    failure_reason = models.CharField(max_length=255, blank=True, default="")
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="requested_online_refunds",
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="approved_online_refunds",
    )
    executed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="executed_online_refunds",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    initiated_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_refund"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "status", "created_at"], name="pay_ref_shop_st_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop_order", "marketplace_payment"],
                condition=~Q(status__in=[MarketplaceRefundStatus.FAILED, MarketplaceRefundStatus.CANCELLED]),
                name="unique_active_online_refund_per_shop_order",
            ),
            models.UniqueConstraint(
                fields=["provider", "provider_refund_id"],
                condition=~Q(provider_refund_id=""),
                name="unique_provider_refund_id",
            ),
            models.CheckConstraint(condition=Q(amount__gt=0), name="payments_refund_amount_positive"),
            models.CheckConstraint(
                condition=(
                    ~Q(
                        status__in=[
                            MarketplaceRefundStatus.APPROVED,
                            MarketplaceRefundStatus.INITIATED,
                            MarketplaceRefundStatus.PROCESSED,
                        ]
                    )
                    | (Q(approved_by__isnull=False) & Q(approved_at__isnull=False))
                ),
                name="payments_refund_approval_metadata_required",
            ),
        ]


class ShopRefundAllocation(models.Model):
    """Per-shop clawback/offset accounting record linking a MarketplaceRefund to ShopPaymentAllocation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    refund = models.OneToOneField(
        MarketplaceRefund,
        on_delete=models.PROTECT,
        related_name="shop_allocation_effect",
    )
    shop_allocation = models.ForeignKey(
        ShopPaymentAllocation,
        on_delete=models.PROTECT,
        related_name="refund_allocations",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="shop_refund_allocations",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    provider_reversal_id = models.CharField(max_length=128, blank=True, default="")
    clawback_status = models.CharField(
        max_length=24,
        choices=RefundClawbackStatus.choices,
        default=RefundClawbackStatus.PENDING,
    )
    reconciled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "payments_shop_refund_allocation"
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="payments_refund_alloc_positive"),
        ]


class SellerSettlement(models.Model):
    """Records PA Escrow -> Seller bank settlements without platform fund pooling."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    settlement_number = models.CharField(max_length=32, unique=True)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="seller_settlements",
    )
    provider = models.CharField(max_length=24, choices=PaymentProviderType.choices)
    provider_settlement_id = models.CharField(max_length=128, blank=True, default="")
    utr_reference = models.CharField(max_length=128, blank=True, default="")
    currency = models.CharField(max_length=3, default="INR")
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_deducted = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    refund_clawback_deducted = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    net_payout_amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(
        max_length=20,
        choices=SellerSettlementStatus.choices,
        default=SellerSettlementStatus.PENDING,
        db_index=True,
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="initiated_seller_settlements",
    )
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payments_seller_settlement"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_settlement_id"],
                condition=~Q(provider_settlement_id=""),
                name="unique_provider_settlement_id",
            ),
            models.CheckConstraint(
                condition=(
                    Q(gross_amount__gt=0)
                    & Q(commission_deducted__gte=0)
                    & Q(refund_clawback_deducted__gte=0)
                    & Q(net_payout_amount__gte=0)
                    & Q(
                        net_payout_amount=(
                            F("gross_amount") - F("commission_deducted") - F("refund_clawback_deducted")
                        )
                    )
                ),
                name="payments_settlement_balance_equation",
            ),
        ]


class SellerSettlementItem(models.Model):
    """Links settled ShopPaymentAllocation credits cleanly so an allocation settles at most once."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    settlement = models.ForeignKey(
        SellerSettlement,
        on_delete=models.PROTECT,
        related_name="items",
    )
    shop_allocation = models.OneToOneField(
        ShopPaymentAllocation,
        on_delete=models.PROTECT,
        related_name="settlement_item",
    )
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    platform_fee_amount = models.DecimalField(max_digits=12, decimal_places=2)
    refund_offset_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    net_amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        db_table = "payments_seller_settlement_item"


class WebhookEvent(models.Model):
    """Cryptographically verified, replay-protected webhook audit inbox."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=24, choices=PaymentProviderType.choices)
    provider_event_id = models.CharField(max_length=128)
    event_type = models.CharField(max_length=64, db_index=True)
    signature_verified = models.BooleanField(default=False)
    payload_sha256 = models.CharField(max_length=64)
    raw_payload = models.JSONField(default=dict)
    processing_status = models.CharField(
        max_length=24,
        choices=WebhookProcessingStatus.choices,
        default=WebhookProcessingStatus.RECEIVED,
        db_index=True,
    )
    error_detail = models.TextField(blank=True, default="")
    received_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "payments_webhook_event"
        ordering = ["-received_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_event_id"],
                name="unique_provider_webhook_event_id",
            ),
        ]


class LedgerTransaction(models.Model):
    """Append-only balanced double-entry ledger transaction header."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    idempotency_key = models.CharField(max_length=128, unique=True)
    reference_type = models.CharField(max_length=32, db_index=True)
    reference_id = models.UUIDField(db_index=True)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "payments_ledger_transaction"
        ordering = ["-created_at", "-id"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("LedgerTransaction records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("LedgerTransaction records are immutable and cannot be deleted.")


class LedgerEntry(models.Model):
    """Append-only double-entry debit/credit posting; strictly immutable after creation."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    transaction = models.ForeignKey(
        LedgerTransaction,
        on_delete=models.PROTECT,
        related_name="entries",
    )
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_ledger_entries",
    )
    account_code = models.CharField(max_length=32, choices=LedgerAccountCode.choices, db_index=True)
    direction = models.CharField(max_length=8, choices=LedgerDirection.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="INR")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "payments_ledger_entry"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["shop", "account_code", "created_at"], name="pay_ledger_shop_acct_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="payments_ledger_entry_amount_positive"),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("LedgerEntry records are immutable and cannot be updated.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("LedgerEntry records are immutable and cannot be deleted.")


class PaymentOperation(models.Model):
    """Persisted idempotency envelope for buyer/shop/webhook payment operations."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope_type = models.CharField(max_length=16, choices=PaymentOperationScope.choices)
    scope_id = models.UUIDField(db_index=True)
    operation_type = models.CharField(max_length=24, choices=PaymentOperationType.choices, db_index=True)
    idempotency_key = models.CharField(max_length=128)
    request_hash = models.CharField(max_length=64)
    is_finalized = models.BooleanField(default=False, db_index=True)
    response_status = models.PositiveSmallIntegerField(default=200)
    response_payload = models.JSONField(default=dict)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "payments_operation"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scope_type", "scope_id", "idempotency_key"],
                name="unique_payment_op_idempotency",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("idempotency_key")), 0),
                name="payment_op_idempotency_key_non_blank",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("PaymentOperation records are immutable and cannot be updated via save().")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("PaymentOperation records are immutable and cannot be deleted.")
