import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.shops.models import BranchStatus


class MarketplaceListingStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    PUBLISHED = "PUBLISHED", "Published"
    PAUSED = "PAUSED", "Paused"
    ARCHIVED = "ARCHIVED", "Archived"


class ShopMarketplaceSettings(models.Model):
    """
    Shop-level marketplace configuration enforcing a single ACTIVE default fulfillment
    branch and explicit offline payment/fulfillment toggles for Phase 9.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="marketplace_settings",
    )
    default_fulfillment_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="marketplace_default_for_shops",
    )
    accepts_delivery = models.BooleanField(default=True)
    accepts_pickup = models.BooleanField(default=True)
    accepts_cod = models.BooleanField(default=True)
    accepts_pay_at_pickup = models.BooleanField(default=True)
    accepts_online_payment = models.BooleanField(default=True)
    public_tagline = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="updated_marketplace_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "marketplace_shop_settings"
        verbose_name = "Shop Marketplace Settings"
        verbose_name_plural = "Shop Marketplace Settings"
        constraints = [
            models.CheckConstraint(
                condition=Q(accepts_delivery=False) | Q(accepts_cod=True),
                name="mkt_settings_delivery_requires_cod",
            ),
            models.CheckConstraint(
                condition=Q(accepts_pickup=False) | Q(accepts_pay_at_pickup=True),
                name="mkt_settings_pickup_requires_pay_at_pickup",
            ),
            models.CheckConstraint(
                condition=(
                    Q(accepts_delivery=True, accepts_cod=True)
                    | Q(accepts_pickup=True, accepts_pay_at_pickup=True)
                ),
                name="mkt_settings_requires_active_fulfillment",
            ),
        ]

    def clean(self):
        super().clean()
        if self.accepts_delivery and not self.accepts_cod:
            raise ValidationError("Delivery fulfillment requires Cash on Delivery (accepts_cod) in Phase 9.")
        if self.accepts_pickup and not self.accepts_pay_at_pickup:
            raise ValidationError("Pickup fulfillment requires Pay at Pickup (accepts_pay_at_pickup) in Phase 9.")
        if not ((self.accepts_delivery and self.accepts_cod) or (self.accepts_pickup and self.accepts_pay_at_pickup)):
            raise ValidationError("At least one fulfillment and payment pair must remain enabled.")
        if self.default_fulfillment_branch_id and self.shop_id:
            if self.default_fulfillment_branch.shop_id != self.shop_id:
                raise ValidationError("Default fulfillment branch must belong to this shop.")
            if self.default_fulfillment_branch.status != BranchStatus.ACTIVE:
                raise ValidationError("Default fulfillment branch must be ACTIVE.")

    def __str__(self):
        return f"MarketplaceSettings({self.shop.code})"


class MarketplaceListing(models.Model):
    """Public storefront publication layer decoupled from internal catalog.Product."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.PROTECT,
        related_name="marketplace_listings",
    )
    product = models.OneToOneField(
        "catalog.Product",
        on_delete=models.PROTECT,
        related_name="marketplace_listing",
    )
    status = models.CharField(
        max_length=20,
        choices=MarketplaceListingStatus.choices,
        default=MarketplaceListingStatus.DRAFT,
        db_index=True,
    )
    title_override = models.CharField(max_length=255, blank=True, default="")
    description_override = models.TextField(blank=True, default="")
    featured_rank = models.PositiveIntegerField(default=0)
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_marketplace_listings",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_marketplace_listings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "marketplace_listing"
        verbose_name = "Marketplace Listing"
        verbose_name_plural = "Marketplace Listings"
        ordering = ["-featured_rank", "-updated_at"]
        indexes = [
            models.Index(fields=["shop", "status"], name="mkt_listing_shop_status_idx"),
        ]

    @property
    def display_title(self) -> str:
        override = (self.title_override or "").strip()
        return override if override else self.product.name

    @property
    def display_description(self) -> str:
        override = (self.description_override or "").strip()
        return override if override else self.product.description

    def clean(self):
        super().clean()
        if self.shop_id and self.product_id and self.product.shop_id != self.shop_id:
            raise ValidationError("Marketplace listing shop must match the linked product's shop.")

    def __str__(self):
        return f"{self.shop.code}: {self.display_title} [{self.status}]"


class MarketplaceListingVariant(models.Model):
    """Per-variant marketplace publication toggle, price override, and max quantity limit."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    listing = models.ForeignKey(
        MarketplaceListing,
        on_delete=models.CASCADE,
        related_name="variant_offers",
    )
    variant = models.OneToOneField(
        "catalog.ProductVariant",
        on_delete=models.PROTECT,
        related_name="marketplace_offer",
    )
    is_listed = models.BooleanField(default=True, db_index=True)
    marketplace_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    max_qty_per_order = models.PositiveIntegerField(default=10)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "marketplace_listing_variant"
        verbose_name = "Marketplace Listing Variant"
        verbose_name_plural = "Marketplace Listing Variants"
        ordering = ["variant__sku"]
        constraints = [
            models.CheckConstraint(
                condition=Q(marketplace_price__isnull=True) | Q(marketplace_price__gt=0),
                name="mkt_variant_price_positive_if_set",
            ),
            models.CheckConstraint(
                condition=Q(max_qty_per_order__gte=1),
                name="mkt_variant_max_qty_positive",
            ),
        ]

    def resolve_effective_price(self) -> Decimal | None:
        """
        Approved price precedence:
        1. Marketplace listing price override
        2. Product variant price override
        3. Product base price
        """
        for candidate in (
            self.marketplace_price,
            self.variant.price_override,
            self.listing.product.base_price,
        ):
            if candidate is not None:
                d = Decimal(candidate)
                if d.is_finite() and d > Decimal("0.00"):
                    return d.quantize(Decimal("0.01"))
                return None
        return None

    def clean(self):
        super().clean()
        if self.listing_id and self.variant_id:
            if self.variant.product_id != self.listing.product_id:
                raise ValidationError("Listing variant must belong to the listing's product.")
            if self.variant.shop_id != self.listing.shop_id:
                raise ValidationError("Listing variant must belong to the listing's shop.")
        if self.marketplace_price is not None:
            d = Decimal(self.marketplace_price)
            if not d.is_finite() or d <= Decimal("0.00"):
                raise ValidationError("Marketplace price override must be finite and greater than zero.")

    def __str__(self):
        return f"{self.listing.shop.code} / {self.variant.sku}"
