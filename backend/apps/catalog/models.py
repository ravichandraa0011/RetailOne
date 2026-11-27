import os
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Length, Lower, Trim
from django.db.models.lookups import GreaterThan


def catalog_image_upload_path(instance, filename):
    """
    Generate an isolated, non-guessable UUID storage path under configured storage.
    Never trusts client-supplied directory components or filenames.
    """
    ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
    if ext not in ("jpg", "jpeg", "png", "webp"):
        ext = "jpg"
    elif ext == "jpeg":
        ext = "jpg"
    return f"catalog/shops/{instance.product.shop_id}/products/{instance.product_id}/{uuid.uuid4()}.{ext}"


class ProductStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    ARCHIVED = "ARCHIVED", "Archived"


class GenderAudience(models.TextChoices):
    MEN = "MEN", "Men"
    WOMEN = "WOMEN", "Women"
    UNISEX = "UNISEX", "Unisex"
    KIDS = "KIDS", "Kids"
    BOYS = "BOYS", "Boys"
    GIRLS = "GIRLS", "Girls"
    UNSPECIFIED = "UNSPECIFIED", "Unspecified"


class BarcodeType(models.TextChoices):
    INTERNAL_CODE128 = "INTERNAL_CODE128", "Internal Code-128"
    NONE = "NONE", "None"


class ProductPhotoType(models.TextChoices):
    FRONT = "FRONT", "Front"
    BACK = "BACK", "Back"
    SIDE = "SIDE", "Side"
    DETAIL = "DETAIL", "Detail"
    OTHER = "OTHER", "Other"


class SerialStatus(models.TextChoices):
    IN_STOCK = "IN_STOCK", "In Stock"
    RESERVED = "RESERVED", "Reserved"
    SOLD = "SOLD", "Sold"
    RETURNED = "RETURNED", "Returned"
    DAMAGED = "DAMAGED", "Damaged / Defective"


class ProductCategory(models.Model):
    """Shop-isolated product category hierarchy."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="categories",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="children",
    )
    name = models.CharField(max_length=120, verbose_name="Category Name")
    slug = models.SlugField(max_length=140, verbose_name="Slug")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_category"
        verbose_name = "Product Category"
        verbose_name_plural = "Product Categories"
        ordering = ["shop", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "slug"],
                name="unique_category_slug_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "name"],
                name="unique_category_name_per_shop",
            ),
        ]

    def __str__(self):
        return f"{self.shop.code} / {self.name}"


class ShopCatalogCounter(models.Model):
    """
    Locked per-shop sequence counter allocating monotonic, non-reusable
    product codes (PRD-####) and internal Code-128 barcodes (INT-<SHOP>-######).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.OneToOneField(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="catalog_counter",
    )
    next_product_seq = models.PositiveIntegerField(default=1)
    next_barcode_seq = models.PositiveIntegerField(default=1)
    next_serial_seq = models.PositiveIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_shop_counter"
        verbose_name = "Shop Catalog Counter"
        verbose_name_plural = "Shop Catalog Counters"
        constraints = [
            models.CheckConstraint(
                condition=Q(next_product_seq__gte=1),
                name="catalog_counter_product_seq_positive",
            ),
            models.CheckConstraint(
                condition=Q(next_barcode_seq__gte=1),
                name="catalog_counter_barcode_seq_positive",
            ),
            models.CheckConstraint(
                condition=Q(next_serial_seq__gte=1),
                name="catalog_counter_serial_seq_positive",
            ),
        ]

    def __str__(self):
        return (
            f"{self.shop.code}: prod={self.next_product_seq}, "
            f"barcode={self.next_barcode_seq}, serial={self.next_serial_seq}"
        )


class Product(models.Model):
    """
    Shop-isolated internal clothing catalog product.
    Defaults to DRAFT status; completely separated from marketplace publication, stock, or POS.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="products",
    )
    category = models.ForeignKey(
        ProductCategory,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products",
    )
    product_code = models.CharField(max_length=40, verbose_name="Product Code")
    name = models.CharField(max_length=255, verbose_name="Product Name")
    slug = models.SlugField(max_length=255, verbose_name="Slug")
    brand = models.CharField(max_length=120, blank=True, verbose_name="Brand")
    description = models.TextField(blank=True, verbose_name="Description")
    gender_audience = models.CharField(
        max_length=20,
        choices=GenderAudience.choices,
        default=GenderAudience.UNSPECIFIED,
        verbose_name="Audience",
    )
    fabric = models.CharField(max_length=120, blank=True, verbose_name="Fabric Composition")
    fit = models.CharField(max_length=60, blank=True, verbose_name="Fit")
    season = models.CharField(max_length=60, blank=True, verbose_name="Season / Collection")
    care_instructions = models.TextField(blank=True, verbose_name="Care Instructions")
    base_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Base Retail Price",
    )
    status = models.CharField(
        max_length=20,
        choices=ProductStatus.choices,
        default=ProductStatus.DRAFT,
        db_index=True,
        verbose_name="Catalog Status",
    )
    track_serial_numbers = models.BooleanField(
        default=False,
        verbose_name="Track Serial Numbers",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_product"
        verbose_name = "Product"
        verbose_name_plural = "Products"
        ordering = ["shop", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "product_code"],
                name="unique_product_code_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "slug"],
                name="unique_product_slug_per_shop",
            ),
            models.CheckConstraint(
                condition=Q(base_price__isnull=True) | Q(base_price__gte=0),
                name="product_base_price_non_negative",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("product_code")), 0),
                name="catalog_product_code_non_blank",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.product_code})"


class ProductVariant(models.Model):
    """
    Clothing SKU variant (size + color combination) shared across identical garments.
    SKU is unique within the Shop scope and immutable after creation.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="product_variants",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="variants",
    )
    sku = models.CharField(max_length=64, verbose_name="SKU")
    internal_barcode = models.CharField(
        max_length=64,
        blank=True,
        verbose_name="Internal Code-128 Barcode",
    )
    barcode_type = models.CharField(
        max_length=24,
        choices=BarcodeType.choices,
        default=BarcodeType.INTERNAL_CODE128,
        verbose_name="Barcode Standard",
    )
    size = models.CharField(max_length=32, verbose_name="Size")
    color = models.CharField(max_length=64, verbose_name="Color")
    price_override = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Variant Price Override",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_product_variant"
        verbose_name = "Product Variant"
        verbose_name_plural = "Product Variants"
        ordering = ["product", "size", "color"]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "sku"],
                name="unique_variant_sku_per_shop",
            ),
            models.UniqueConstraint(
                fields=["shop", "internal_barcode"],
                condition=~Q(internal_barcode=""),
                name="unique_variant_barcode_per_shop",
            ),
            models.UniqueConstraint(
                "product",
                Lower("size"),
                Lower("color"),
                name="unique_size_color_per_product",
            ),
            models.CheckConstraint(
                condition=Q(price_override__isnull=True) | Q(price_override__gte=0),
                name="variant_price_override_non_negative",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("sku")), 0),
                name="catalog_variant_sku_non_blank",
            ),
            models.CheckConstraint(
                condition=(
                    Q(barcode_type=BarcodeType.NONE, internal_barcode="")
                    | (Q(barcode_type=BarcodeType.INTERNAL_CODE128) & ~Q(internal_barcode=""))
                ),
                name="catalog_variant_barcode_type_consistency",
            ),
        ]

    def __str__(self):
        return f"{self.sku} ({self.size} / {self.color})"


class ProductImage(models.Model):
    """
    Metadata and storage path reference for uploaded product photography.
    Binary file contents live in configured Django storage, never in PostgreSQL.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="images",
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="images",
    )
    image = models.ImageField(upload_to=catalog_image_upload_path, max_length=255)
    original_filename = models.CharField(max_length=255, blank=True)
    content_type = models.CharField(max_length=64)
    file_size_bytes = models.PositiveIntegerField()
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    alt_text = models.CharField(max_length=255, blank=True)
    photo_type = models.CharField(
        max_length=16,
        choices=ProductPhotoType.choices,
        default=ProductPhotoType.OTHER,
        verbose_name="Photo Angle / Type",
    )
    display_order = models.PositiveIntegerField(default=0)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_product_image"
        verbose_name = "Product Image"
        verbose_name_plural = "Product Images"
        ordering = ["product", "-is_primary", "display_order", "created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["product"],
                condition=Q(is_primary=True),
                name="unique_primary_image_per_product",
            ),
        ]

    def __str__(self):
        return f"{self.product.product_code} image #{self.display_order}"


class ItemSerialNumber(models.Model):
    """
    Optional shop-isolated individual physical-item serial record (`ITEM-000001`).
    Associates an individually serialized piece to its Product and optional ProductVariant/Branch.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="serial_numbers",
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="serial_numbers",
    )
    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="serial_numbers",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="serial_numbers",
    )
    serial_number = models.CharField(max_length=64, verbose_name="Serial Number")
    status = models.CharField(
        max_length=20,
        choices=SerialStatus.choices,
        default=SerialStatus.IN_STOCK,
        db_index=True,
    )
    reference_type = models.CharField(max_length=32, blank=True, default="")
    reference_id = models.UUIDField(null=True, blank=True, db_index=True)
    reference_code = models.CharField(max_length=64, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="created_serial_numbers",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="updated_serial_numbers",
    )
    status_changed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "catalog_item_serial"
        verbose_name = "Item Serial Number"
        verbose_name_plural = "Item Serial Numbers"
        ordering = ["shop", "-created_at", "-id"]
        indexes = [
            models.Index(fields=["shop", "status"], name="cat_serial_shop_status_idx"),
            models.Index(fields=["product", "status"], name="cat_serial_prod_status_idx"),
            models.Index(fields=["variant", "status"], name="cat_serial_var_status_idx"),
            models.Index(fields=["shop", "branch", "status"], name="cat_serial_branch_st_idx"),
            models.Index(fields=["shop", "reference_type", "reference_id"], name="cat_serial_ref_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["shop", "serial_number"],
                name="unique_serial_number_per_shop",
            ),
            models.CheckConstraint(
                condition=GreaterThan(Length(Trim("serial_number")), 0),
                name="catalog_serial_number_non_blank",
            ),
            models.CheckConstraint(
                condition=Q(status__in=[choice for choice, _ in SerialStatus.choices]),
                name="catalog_serial_valid_status",
            ),
        ]

    def clean(self):
        super().clean()
        if self.product_id and self.shop_id and self.product.shop_id != self.shop_id:
            raise DjangoValidationError("Serial item product must belong to the same shop.")
        if self.variant_id:
            if self.shop_id and self.variant.shop_id != self.shop_id:
                raise DjangoValidationError("Serial item variant must belong to the same shop.")
            if self.product_id and self.variant.product_id != self.product_id:
                raise DjangoValidationError("Serial item variant must belong to the same product.")
        if self.branch_id and self.shop_id and self.branch.shop_id != self.shop_id:
            raise DjangoValidationError("Serial item branch must belong to the same shop.")

    def __str__(self):
        return f"{self.serial_number} ({self.product.product_code}) [{self.status}]"


class ItemSerialEvent(models.Model):
    """Append-only lifecycle history entry for an ItemSerialNumber."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shop = models.ForeignKey(
        "shops.Shop",
        on_delete=models.CASCADE,
        related_name="serial_events",
    )
    serial_item = models.ForeignKey(
        ItemSerialNumber,
        on_delete=models.CASCADE,
        related_name="events",
    )
    from_status = models.CharField(
        max_length=20,
        choices=SerialStatus.choices,
        blank=True,
        default="",
    )
    to_status = models.CharField(
        max_length=20,
        choices=SerialStatus.choices,
    )
    from_branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="serial_events_out",
    )
    branch = models.ForeignKey(
        "shops.Branch",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="serial_events",
    )
    reference_type = models.CharField(max_length=32, blank=True, default="")
    reference_id = models.UUIDField(null=True, blank=True)
    reference_code = models.CharField(max_length=64, blank=True, default="")
    reason = models.CharField(max_length=255, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="serial_events",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "catalog_item_serial_event"
        verbose_name = "Item Serial Event"
        verbose_name_plural = "Item Serial Events"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["serial_item", "created_at"], name="cat_serial_ev_item_dt_idx"),
            models.Index(fields=["shop", "created_at"], name="cat_serial_ev_shop_dt_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(to_status__in=[choice for choice, _ in SerialStatus.choices]),
                name="catalog_serial_ev_valid_to_st",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise DjangoValidationError("ItemSerialEvent records are immutable audit entries.")
        return super().save(*args, **kwargs)

    def __str__(self):
        prefix = self.from_status or "CREATED"
        return f"{self.serial_item.serial_number}: {prefix} -> {self.to_status}"
