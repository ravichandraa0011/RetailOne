from rest_framework import serializers

from .models import POSPaymentMethod, POSReturnDetailCondition, POSReturnDisposition
from . import return_services, services


class POSCartItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100000)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class POSIdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class POSActionReasonSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class POSDraftCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    branch_id = serializers.UUIDField()
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = POSCartItemInputSerializer(many=True, min_length=1, max_length=200)


class POSDraftUpdateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    items = POSCartItemInputSerializer(many=True, min_length=1, max_length=200, required=False)


class POSPaymentCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    payment_method = serializers.ChoiceField(choices=POSPaymentMethod.choices)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    tendered_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    confirmed_received = serializers.BooleanField(required=False, default=False)
    external_reference = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    confirmation_notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSPaymentConfirmSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    external_reference = serializers.CharField(max_length=128, required=False, allow_blank=True)
    confirmation_notes = serializers.CharField(max_length=255, required=False, allow_blank=True)
    clear_external_reference = serializers.BooleanField(required=False, default=False)
    clear_confirmation_notes = serializers.BooleanField(required=False, default=False)


class POSPaymentFailSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    failure_reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSCheckoutPaymentInputSerializer(serializers.Serializer):
    payment_method = serializers.ChoiceField(choices=POSPaymentMethod.choices)
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    tendered_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    confirmed_received = serializers.BooleanField(required=False, default=False)
    external_reference = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    confirmation_notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSCheckoutSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = POSCartItemInputSerializer(many=True, min_length=1, max_length=200)
    payment = POSCheckoutPaymentInputSerializer()


class POSSaleSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return services.serialize_sale_dict(instance)


class POSReturnItemInputSerializer(serializers.Serializer):
    sale_item_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100000)
    serial_ids = serializers.ListField(child=serializers.UUIDField(), required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(max_length=64), required=False)


class POSReturnDraftCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    branch_id = serializers.UUIDField()
    original_sale_id = serializers.UUIDField()
    override_return_window = serializers.BooleanField(required=False, default=False)
    window_override_reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    return_reason = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = POSReturnItemInputSerializer(many=True, min_length=1, max_length=200)


class POSReturnDraftUpdateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    branch_id = serializers.UUIDField(required=False)
    customer_id = serializers.UUIDField(required=False, allow_null=True)
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    return_reason = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)
    items = POSReturnItemInputSerializer(many=True, min_length=1, max_length=200, required=False)


class POSReturnCancelSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    cancellation_reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class POSReturnInspectionDetailInputSerializer(serializers.Serializer):
    condition = serializers.ChoiceField(choices=POSReturnDetailCondition.choices)
    disposition = serializers.ChoiceField(choices=POSReturnDisposition.choices)
    quantity = serializers.IntegerField(min_value=1, max_value=100000)
    reason_code = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class POSReturnSerialInspectionInputSerializer(serializers.Serializer):
    serial_id = serializers.UUIDField(required=False)
    serial_number = serializers.CharField(max_length=64, required=False)
    condition = serializers.ChoiceField(choices=POSReturnDetailCondition.choices)
    disposition = serializers.ChoiceField(choices=POSReturnDisposition.choices)
    reason_code = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class POSReturnItemInspectionInputSerializer(serializers.Serializer):
    return_item_id = serializers.UUIDField()
    details = POSReturnInspectionDetailInputSerializer(many=True, min_length=1, max_length=20, required=False)
    serial_dispositions = POSReturnSerialInspectionInputSerializer(many=True, min_length=1, max_length=1000, required=False)


class POSReturnInspectSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    items = POSReturnItemInspectionInputSerializer(many=True, min_length=1, max_length=200)


class POSRefundRequestSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    original_payment_id = serializers.UUIDField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    refund_method = serializers.ChoiceField(
        choices=POSPaymentMethod.choices,
        required=False,
        allow_blank=True,
        default="",
    )
    method_override_reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    payout_notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSRefundExternalSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    external_reference = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    payout_notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSRefundFailSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    failure_reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")


class POSReturnSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return return_services.serialize_return_dict(instance)
