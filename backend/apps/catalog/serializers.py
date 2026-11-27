from decimal import Decimal
from rest_framework import serializers

from .models import (
    BarcodeType,
    GenderAudience,
    ItemSerialEvent,
    ItemSerialNumber,
    Product,
    ProductCategory,
    ProductImage,
    ProductPhotoType,
    ProductStatus,
    ProductVariant,
    SerialStatus,
)


class ProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductCategory
        fields = [
            "id",
            "shop",
            "parent",
            "name",
            "slug",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ProductCategoryCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False, default=True)


class ProductCategoryUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120, required=False)
    parent_id = serializers.UUIDField(required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)


class ProductImageSerializer(serializers.ModelSerializer):
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = ProductImage
        fields = [
            "id",
            "product",
            "variant",
            "image_url",
            "original_filename",
            "content_type",
            "file_size_bytes",
            "width",
            "height",
            "alt_text",
            "photo_type",
            "display_order",
            "is_primary",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_image_url(self, obj):
        if not obj.image:
            return None
        return obj.image.url


class _EmptyStringToNullVariantMixin:
    def to_internal_value(self, data):
        if hasattr(data, "get") and data.get("variant_id") == "":
            mutable = data.copy()
            mutable["variant_id"] = None
            data = mutable
        return super().to_internal_value(data)


class ProductImageUploadSerializer(_EmptyStringToNullVariantMixin, serializers.Serializer):
    image = serializers.FileField(required=True)
    variant_id = serializers.UUIDField(required=False, allow_null=True)
    photo_type = serializers.ChoiceField(
        choices=ProductPhotoType.choices,
        required=False,
        default=ProductPhotoType.OTHER,
    )
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    display_order = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    is_primary = serializers.BooleanField(required=False, default=False)


class ProductImageUpdateSerializer(_EmptyStringToNullVariantMixin, serializers.Serializer):
    image = serializers.FileField(required=False)
    variant_id = serializers.UUIDField(required=False, allow_null=True)
    photo_type = serializers.ChoiceField(choices=ProductPhotoType.choices, required=False)
    alt_text = serializers.CharField(max_length=255, required=False, allow_blank=True)
    display_order = serializers.IntegerField(min_value=0, required=False)


class ProductImageReorderSerializer(serializers.Serializer):
    image_ids = serializers.ListField(
        child=serializers.UUIDField(),
        allow_empty=False,
    )


class ProductVariantSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductVariant
        fields = [
            "id",
            "shop",
            "product",
            "sku",
            "internal_barcode",
            "barcode_type",
            "size",
            "color",
            "price_override",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ProductVariantCreateSerializer(serializers.Serializer):
    sku = serializers.CharField(max_length=64, required=False, allow_blank=True)
    internal_barcode = serializers.CharField(max_length=64, required=False, allow_blank=True)
    barcode_type = serializers.ChoiceField(
        choices=BarcodeType.choices,
        required=False,
        default=BarcodeType.INTERNAL_CODE128,
    )
    size = serializers.CharField(max_length=32)
    color = serializers.CharField(max_length=64)
    price_override = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.00"),
    )
    is_active = serializers.BooleanField(required=False, default=True)


class ProductVariantUpdateSerializer(serializers.Serializer):
    size = serializers.CharField(max_length=32, required=False)
    color = serializers.CharField(max_length=64, required=False)
    price_override = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.00"),
    )
    is_active = serializers.BooleanField(required=False)

    def validate(self, attrs):
        immutable = [f for f in ("sku", "internal_barcode", "barcode_type") if f in self.initial_data]
        if immutable:
            raise serializers.ValidationError(
                {field: f"{field} is immutable after variant creation." for field in immutable}
            )
        return attrs


class ProductSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True, default=None)
    variants = serializers.SerializerMethodField()
    images = ProductImageSerializer(many=True, read_only=True)

    class Meta:
        model = Product
        fields = [
            "id",
            "shop",
            "category",
            "category_name",
            "product_code",
            "name",
            "slug",
            "brand",
            "description",
            "gender_audience",
            "fabric",
            "fit",
            "season",
            "care_instructions",
            "base_price",
            "status",
            "track_serial_numbers",
            "variants",
            "images",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_variants(self, obj):
        qs = obj.variants.all()
        if self.context.get("active_variants_only"):
            qs = [v for v in qs if v.is_active]
        return ProductVariantSerializer(qs, many=True).data


class ProductCreateSerializer(serializers.Serializer):
    category_id = serializers.UUIDField(required=False, allow_null=True)
    product_code = serializers.CharField(max_length=40, required=False, allow_blank=True)
    name = serializers.CharField(max_length=255)
    brand = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    gender_audience = serializers.ChoiceField(
        choices=GenderAudience.choices,
        required=False,
        default=GenderAudience.UNSPECIFIED,
    )
    fabric = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    fit = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    season = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    care_instructions = serializers.CharField(required=False, allow_blank=True, default="")
    base_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.00"),
    )
    track_serial_numbers = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if "status" in self.initial_data:
            raw_status = str(self.initial_data["status"]).strip().upper()
            if raw_status != ProductStatus.DRAFT:
                raise serializers.ValidationError(
                    {"status": "Products must start in DRAFT status and cannot be auto-activated on creation."}
                )
        return attrs


class ProductUpdateSerializer(serializers.Serializer):
    category_id = serializers.UUIDField(required=False, allow_null=True)
    name = serializers.CharField(max_length=255, required=False)
    brand = serializers.CharField(max_length=120, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    gender_audience = serializers.ChoiceField(choices=GenderAudience.choices, required=False)
    fabric = serializers.CharField(max_length=120, required=False, allow_blank=True)
    fit = serializers.CharField(max_length=60, required=False, allow_blank=True)
    season = serializers.CharField(max_length=60, required=False, allow_blank=True)
    care_instructions = serializers.CharField(required=False, allow_blank=True)
    base_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        allow_null=True,
        min_value=Decimal("0.00"),
    )
    track_serial_numbers = serializers.BooleanField(required=False)

    def validate(self, attrs):
        errors = {}
        if "product_code" in self.initial_data:
            errors["product_code"] = "product_code is immutable after product creation."
        if "slug" in self.initial_data:
            errors["slug"] = "slug is server-managed and cannot be modified directly."
        if "status" in self.initial_data:
            errors["status"] = "Use explicit /activate/ or /archive/ actions to change product status."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class ItemSerialEventSerializer(serializers.ModelSerializer):
    from_branch_code = serializers.CharField(source="from_branch.code", read_only=True, default=None)
    branch_code = serializers.CharField(source="branch.code", read_only=True, default=None)
    actor_email = serializers.CharField(source="actor.email", read_only=True, default=None)

    class Meta:
        model = ItemSerialEvent
        fields = [
            "id",
            "shop",
            "serial_item",
            "from_status",
            "to_status",
            "from_branch",
            "from_branch_code",
            "branch",
            "branch_code",
            "reference_type",
            "reference_id",
            "reference_code",
            "reason",
            "notes",
            "actor",
            "actor_email",
            "created_at",
        ]
        read_only_fields = fields


class ItemSerialNumberSerializer(serializers.ModelSerializer):
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    variant_sku = serializers.CharField(source="variant.sku", read_only=True, default=None)
    branch_code = serializers.CharField(source="branch.code", read_only=True, default=None)
    branch_name = serializers.CharField(source="branch.name", read_only=True, default=None)

    class Meta:
        model = ItemSerialNumber
        fields = [
            "id",
            "shop",
            "product",
            "product_code",
            "product_name",
            "variant",
            "variant_sku",
            "branch",
            "branch_code",
            "branch_name",
            "serial_number",
            "status",
            "reference_type",
            "reference_id",
            "reference_code",
            "notes",
            "created_by",
            "updated_by",
            "status_changed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ItemSerialNumberDetailSerializer(ItemSerialNumberSerializer):
    events = ItemSerialEventSerializer(many=True, read_only=True)

    class Meta(ItemSerialNumberSerializer.Meta):
        fields = ItemSerialNumberSerializer.Meta.fields + ["events"]
        read_only_fields = fields


class ItemSerialNotesUpdateSerializer(serializers.Serializer):
    notes = serializers.CharField(required=True, allow_blank=True)

    def validate(self, attrs):
        disallowed_workflow_fields = [
            f
            for f in (
                "status",
                "branch_id",
                "branch",
                "serial_number",
                "product",
                "product_id",
                "variant",
                "variant_id",
                "shop",
                "reference_type",
                "reference_id",
                "reference_code",
            )
            if f in self.initial_data
        ]
        if disallowed_workflow_fields:
            raise serializers.ValidationError(
                {
                    field: (
                        f"{field} cannot be mutated directly via catalog endpoint; "
                        "use inventory, POS, or order workflows."
                    )
                    for field in disallowed_workflow_fields
                }
            )
        return attrs
