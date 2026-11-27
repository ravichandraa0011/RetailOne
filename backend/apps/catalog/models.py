import os
import uuid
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
        ]

    def __str__(self):
        return f"{self.shop.code}: prod={self.next_product_seq}, barcode={self.next_barcode_seq}"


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
