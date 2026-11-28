from rest_framework import serializers

from .models import FulfillmentType, OrderPaymentMethod, OrderReturnDisposition


class CartItemAddSerializer(serializers.Serializer):
    listing_variant_id = serializers.UUIDField(required=True)
    quantity = serializers.IntegerField(min_value=1, max_value=100, required=True)


class CartItemUpdateSerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=0, max_value=100, required=True)


class ShopFulfillmentInputSerializer(serializers.Serializer):
    shop_id = serializers.UUIDField(required=True)
    fulfillment_type = serializers.ChoiceField(choices=FulfillmentType.choices, required=True)
    payment_method = serializers.ChoiceField(choices=OrderPaymentMethod.choices, required=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")

    def to_internal_value(self, data):
        if isinstance(data, dict):
            for forbidden in ("pickup_branch_id", "branch_id", "fulfillment_branch_id"):
                if forbidden in data:
                    raise serializers.ValidationError(
                        {
                            forbidden: (
                                "Buyer-selected fulfillment branch is not supported; "
                                "orders allocate to the shop's configured default fulfillment branch."
                            )
                        }
                    )
        return super().to_internal_value(data)


class CheckoutShippingAddressSerializer(serializers.Serializer):
    recipient_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    country = serializers.CharField(max_length=100, required=False, allow_blank=True, default="India")


class CheckoutItemSnapshotSerializer(serializers.Serializer):
    listing_variant_id = serializers.UUIDField(required=True)
    quantity = serializers.IntegerField(min_value=1, max_value=100, required=True)


class MarketplaceCheckoutSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    buyer_name = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    buyer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    buyer_notes = serializers.CharField(required=False, allow_blank=True, default="")
    shop_fulfillments = ShopFulfillmentInputSerializer(many=True, required=True, allow_empty=False)
    shipping_address = CheckoutShippingAddressSerializer(required=False, default=dict)
    items = CheckoutItemSnapshotSerializer(many=True, required=False)
    expected_total = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)


class BuyerCancelSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True, default="")


class OrderSerialAssignmentItemSerializer(serializers.Serializer):
    shop_order_item_id = serializers.UUIDField(required=True)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class SellerOrderAssignSerialsSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = OrderSerialAssignmentItemSerializer(many=True, required=True, allow_empty=False)


class SellerTransitionSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    seller_notes = serializers.CharField(required=False, allow_blank=True, default="")
    serial_assignments = OrderSerialAssignmentItemSerializer(many=True, required=False)


class BuyerOrderReturnItemInputSerializer(serializers.Serializer):
    shop_order_item_id = serializers.UUIDField(required=True)
    quantity = serializers.IntegerField(min_value=1, max_value=100, required=True)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class BuyerOrderReturnCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    reason = serializers.CharField(required=True, allow_blank=False, max_length=1000)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = BuyerOrderReturnItemInputSerializer(many=True, required=True, allow_empty=False)


class OrderReturnInspectSerialInputSerializer(serializers.Serializer):
    serial_id = serializers.UUIDField(required=False)
    serial_number = serializers.CharField(max_length=64, required=False)
    disposition = serializers.ChoiceField(choices=OrderReturnDisposition.choices, required=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")


class OrderReturnInspectItemSerializer(serializers.Serializer):
    order_return_item_id = serializers.UUIDField(required=True)
    disposition = serializers.ChoiceField(choices=OrderReturnDisposition.choices, required=False)
    qty_restock = serializers.IntegerField(min_value=0, required=False, default=0)
    qty_damaged = serializers.IntegerField(min_value=0, required=False, default=0)
    qty_quarantine = serializers.IntegerField(min_value=0, required=False, default=0)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    serial_dispositions = OrderReturnInspectSerialInputSerializer(many=True, required=False)


class SellerOrderReturnInspectSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    inspection_notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = OrderReturnInspectItemSerializer(many=True, required=True, allow_empty=False)


class SellerOrderReturnCompleteSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
