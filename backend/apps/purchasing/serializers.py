from rest_framework import serializers

from .models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Supplier,
    SupplierProduct,
)
from .services import TAX_DISCLAIMER_TEXT


class SupplierSerializer(serializers.ModelSerializer):
    purchase_orders_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Supplier
        fields = [
            "id",
            "shop",
            "supplier_code",
            "name",
            "legal_name",
            "contact_person",
            "email",
            "phone",
            "tax_identifier",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
            "payment_terms",
            "notes",
            "status",
            "purchase_orders_count",
            "created_by",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SupplierCreateSerializer(serializers.Serializer):
    supplier_code = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    name = serializers.CharField(max_length=255)
    legal_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    contact_person = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    tax_identifier = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    country = serializers.CharField(max_length=100, required=False, allow_blank=True, default="India")
    payment_terms = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class SupplierUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    legal_name = serializers.CharField(max_length=255, required=False, allow_blank=True)
    contact_person = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    tax_identifier = serializers.CharField(max_length=50, required=False, allow_blank=True)
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    state = serializers.CharField(max_length=100, required=False, allow_blank=True)
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    country = serializers.CharField(max_length=100, required=False)
    payment_terms = serializers.CharField(max_length=120, required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class SupplierProductSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_id = serializers.UUIDField(source="variant.product_id", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    size = serializers.CharField(source="variant.size", read_only=True)
    color = serializers.CharField(source="variant.color", read_only=True)

    class Meta:
        model = SupplierProduct
        fields = [
            "id",
            "shop",
            "supplier",
            "variant",
            "sku",
            "product_id",
            "product_name",
            "size",
            "color",
            "supplier_sku",
            "last_cost_price",
            "lead_time_days",
            "min_order_quantity",
            "is_preferred",
            "is_active",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SupplierProductCreateSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    supplier_sku = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    last_cost_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=0
    )
    lead_time_days = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    min_order_quantity = serializers.IntegerField(min_value=1, required=False, default=1)
    is_preferred = serializers.BooleanField(required=False, default=False)
    is_active = serializers.BooleanField(required=False, default=True)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class SupplierProductUpdateSerializer(serializers.Serializer):
    supplier_sku = serializers.CharField(max_length=64, required=False, allow_blank=True)
    last_cost_price = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, allow_null=True, min_value=0
    )
    lead_time_days = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    min_order_quantity = serializers.IntegerField(min_value=1, required=False)
    is_preferred = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(required=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchaseOrderItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    ordered_quantity = serializers.IntegerField(min_value=1)
    unit_cost = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    tax_amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=0, required=False, default="0.00"
    )


class PurchaseOrderCreateSerializer(serializers.Serializer):
    supplier_id = serializers.UUIDField()
    destination_branch_id = serializers.UUIDField()
    supplier_reference = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    expected_delivery_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = PurchaseOrderItemInputSerializer(many=True, allow_empty=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchaseOrderUpdateSerializer(serializers.Serializer):
    supplier_id = serializers.UUIDField(required=False)
    destination_branch_id = serializers.UUIDField(required=False)
    supplier_reference = serializers.CharField(max_length=64, required=False, allow_blank=True)
    expected_delivery_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    items = PurchaseOrderItemInputSerializer(many=True, allow_empty=False, required=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchasingActionReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchasingIdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchaseReceiptItemInputSerializer(serializers.Serializer):
    purchase_order_item_id = serializers.UUIDField()
    accepted_quantity = serializers.IntegerField(min_value=0, default=0)
    damaged_quantity = serializers.IntegerField(min_value=0, default=0)
    rejected_quantity = serializers.IntegerField(min_value=0, default=0)
    discrepancy_reason = serializers.CharField(required=False, allow_blank=True, default="")


class PurchaseOrderReceiveSerializer(serializers.Serializer):
    supplier_invoice_number = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    delivery_notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = PurchaseReceiptItemInputSerializer(many=True, allow_empty=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class PurchaseOrderItemSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    size = serializers.CharField(source="variant.size", read_only=True)
    color = serializers.CharField(source="variant.color", read_only=True)
    remaining_quantity = serializers.IntegerField(read_only=True)

    class Meta:
        model = PurchaseOrderItem
        fields = [
            "id",
            "variant",
            "sku",
            "product_name",
            "size",
            "color",
            "ordered_quantity",
            "unit_cost",
            "tax_amount",
            "line_total",
            "received_accepted_quantity",
            "received_damaged_quantity",
            "remaining_quantity",
        ]
        read_only_fields = fields


class PurchaseOrderSerializer(serializers.ModelSerializer):
    supplier_code = serializers.CharField(source="supplier.supplier_code", read_only=True)
    supplier_name = serializers.CharField(source="supplier.name", read_only=True)
    destination_branch_code = serializers.CharField(source="destination_branch.code", read_only=True)
    destination_branch_name = serializers.CharField(source="destination_branch.name", read_only=True)
    tax_disclaimer = serializers.SerializerMethodField()
    items = PurchaseOrderItemSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "shop",
            "po_number",
            "supplier",
            "supplier_code",
            "supplier_name",
            "destination_branch",
            "destination_branch_code",
            "destination_branch_name",
            "status",
            "supplier_reference",
            "expected_delivery_date",
            "currency",
            "subtotal_amount",
            "tax_amount",
            "total_amount",
            "tax_configured",
            "tax_disclaimer",
            "notes",
            "cancellation_reason",
            "close_short_reason",
            "items",
            "created_by",
            "submitted_by",
            "approved_by",
            "cancelled_by",
            "closed_by",
            "submitted_at",
            "approved_at",
            "cancelled_at",
            "closed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_tax_disclaimer(self, obj):
        return TAX_DISCLAIMER_TEXT


class PurchaseReceiptItemSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    size = serializers.CharField(source="variant.size", read_only=True)
    color = serializers.CharField(source="variant.color", read_only=True)

    class Meta:
        model = PurchaseReceiptItem
        fields = [
            "id",
            "purchase_order_item",
            "variant",
            "sku",
            "product_name",
            "size",
            "color",
            "accepted_quantity",
            "damaged_quantity",
            "rejected_quantity",
            "discrepancy_reason",
            "unit_cost_snapshot",
        ]
        read_only_fields = fields


class PurchaseReceiptSerializer(serializers.ModelSerializer):
    po_number = serializers.CharField(source="purchase_order.po_number", read_only=True)
    po_status = serializers.CharField(source="purchase_order.status", read_only=True)
    branch_code = serializers.CharField(source="branch.code", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    items = PurchaseReceiptItemSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseReceipt
        fields = [
            "id",
            "shop",
            "purchase_order",
            "po_number",
            "po_status",
            "branch",
            "branch_code",
            "branch_name",
            "inventory_operation",
            "receipt_number",
            "supplier_invoice_number",
            "delivery_notes",
            "received_by",
            "received_at",
            "created_at",
            "items",
        ]
        read_only_fields = fields
