from rest_framework import serializers

from apps.catalog.models import ProductVariant
from .models import (
    BranchTransfer,
    BranchTransferItem,
    MovementType,
    ReasonCode,
    StockMovement,
)


class StockSummaryItemSerializer(serializers.ModelSerializer):
    variant_id = serializers.UUIDField(source="id", read_only=True)
    product_id = serializers.UUIDField(read_only=True)
    product_name = serializers.CharField(source="product.name", read_only=True)
    product_code = serializers.CharField(source="product.product_code", read_only=True)
    product_status = serializers.CharField(source="product.status", read_only=True)
    track_serial_numbers = serializers.BooleanField(source="product.track_serial_numbers", read_only=True)
    category_id = serializers.UUIDField(source="product.category_id", read_only=True, default=None)
    category_name = serializers.CharField(source="product.category.name", read_only=True, default=None)
    on_hand = serializers.IntegerField(read_only=True)
    reserved = serializers.IntegerField(read_only=True)
    available = serializers.IntegerField(read_only=True)
    incoming = serializers.IntegerField(read_only=True)

    class Meta:
        model = ProductVariant
        fields = [
            "variant_id",
            "sku",
            "internal_barcode",
            "size",
            "color",
            "is_active",
            "product_id",
            "product_name",
            "product_code",
            "product_status",
            "track_serial_numbers",
            "category_id",
            "category_name",
            "on_hand",
            "reserved",
            "available",
            "incoming",
        ]
        read_only_fields = fields


class ReceiptItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1)
    serial_numbers = serializers.ListField(
        child=serializers.CharField(max_length=64),
        required=False,
    )


class StockReceiptCreateSerializer(serializers.Serializer):
    receipt_type = serializers.ChoiceField(
        choices=[MovementType.OPENING_STOCK, MovementType.PURCHASE_RECEIPT],
        default=MovementType.PURCHASE_RECEIPT,
    )
    reference_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = ReceiptItemInputSerializer(many=True, allow_empty=False)


class StockAdjustmentCreateSerializer(serializers.Serializer):
    adjustment_type = serializers.ChoiceField(
        choices=[
            ReasonCode.PHYSICAL_COUNT,
            ReasonCode.DAMAGE,
            ReasonCode.LOSS,
            ReasonCode.FOUND,
            ReasonCode.CORRECTION,
        ]
    )
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(required=False, allow_null=True)
    counted_quantity = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    reason = serializers.CharField()
    reference_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class TransferItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class BranchTransferCreateSerializer(serializers.Serializer):
    source_branch_id = serializers.UUIDField()
    destination_branch_id = serializers.UUIDField()
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = TransferItemInputSerializer(many=True, allow_empty=False)


class BranchTransferUpdateSerializer(serializers.Serializer):
    notes = serializers.CharField(required=False, allow_blank=True)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = TransferItemInputSerializer(many=True, allow_empty=False, required=False)


class TransferActionReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class TransferIdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class TransferDispatchItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class TransferDispatchSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = TransferDispatchItemInputSerializer(many=True, required=False)


class TransferRedirectSerializer(serializers.Serializer):
    target_branch_id = serializers.UUIDField()
    reason = serializers.CharField()
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class MovementReversalSerializer(serializers.Serializer):
    reason = serializers.CharField()
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class BranchTransferItemSerializer(serializers.ModelSerializer):
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    track_serial_numbers = serializers.BooleanField(source="variant.product.track_serial_numbers", read_only=True)
    size = serializers.CharField(source="variant.size", read_only=True)
    color = serializers.CharField(source="variant.color", read_only=True)
    serial_numbers = serializers.SerializerMethodField()

    class Meta:
        model = BranchTransferItem
        fields = [
            "id",
            "variant",
            "sku",
            "product_name",
            "track_serial_numbers",
            "size",
            "color",
            "quantity",
            "serial_numbers",
        ]
        read_only_fields = fields

    def get_serial_numbers(self, obj):
        return [link.serial_number_snapshot for link in obj.serial_links.all()]


class BranchSerialRegisterSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, required=False)
    serial_numbers = serializers.ListField(
        child=serializers.CharField(max_length=64),
        required=False,
    )
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class BranchSerialSelectionSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField(required=False, allow_null=True)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    reference_type = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    reference_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class BranchSerialDamageSerializer(serializers.Serializer):
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    reason = serializers.CharField()
    reference_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class BranchSerialRestockSerializer(serializers.Serializer):
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    reference_code = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class BranchTransferSerializer(serializers.ModelSerializer):
    source_branch_code = serializers.CharField(source="source_branch.code", read_only=True)
    source_branch_name = serializers.CharField(source="source_branch.name", read_only=True)
    destination_branch_code = serializers.CharField(source="destination_branch.code", read_only=True)
    destination_branch_name = serializers.CharField(source="destination_branch.name", read_only=True)
    received_branch_code = serializers.CharField(source="received_branch.code", read_only=True, default=None)
    received_branch_name = serializers.CharField(source="received_branch.name", read_only=True, default=None)
    items = BranchTransferItemSerializer(many=True, read_only=True)

    class Meta:
        model = BranchTransfer
        fields = [
            "id",
            "shop",
            "transfer_number",
            "source_branch",
            "source_branch_code",
            "source_branch_name",
            "destination_branch",
            "destination_branch_code",
            "destination_branch_name",
            "received_branch",
            "received_branch_code",
            "received_branch_name",
            "status",
            "notes",
            "recovery_reason",
            "items",
            "created_by",
            "dispatched_by",
            "received_by",
            "returned_by",
            "cancelled_by",
            "dispatched_at",
            "received_at",
            "returned_at",
            "cancelled_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class StockMovementSerializer(serializers.ModelSerializer):
    branch_code = serializers.CharField(source="branch.code", read_only=True)
    branch_name = serializers.CharField(source="branch.name", read_only=True)
    sku = serializers.CharField(source="variant.sku", read_only=True)
    product_id = serializers.UUIDField(source="variant.product_id", read_only=True)
    product_name = serializers.CharField(source="variant.product.name", read_only=True)
    size = serializers.CharField(source="variant.size", read_only=True)
    color = serializers.CharField(source="variant.color", read_only=True)
    actor_email = serializers.CharField(source="actor.email", read_only=True)
    reversal_movement_id = serializers.UUIDField(
        source="reversal_movement.id", read_only=True, default=None
    )

    class Meta:
        model = StockMovement
        fields = [
            "id",
            "shop",
            "operation",
            "branch",
            "branch_code",
            "branch_name",
            "variant",
            "sku",
            "product_id",
            "product_name",
            "size",
            "color",
            "movement_type",
            "quantity_delta",
            "before_on_hand",
            "after_on_hand",
            "reversed_movement",
            "reversal_movement_id",
            "reason_code",
            "reason",
            "reference_type",
            "reference_id",
            "reference_code",
            "actor",
            "actor_email",
            "created_at",
        ]
        read_only_fields = fields
