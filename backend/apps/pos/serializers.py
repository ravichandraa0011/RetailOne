from rest_framework import serializers

from .models import POSPaymentMethod
from . import services


class POSCartItemInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1, max_value=100000)


class POSIdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class POSActionReasonSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")


class POSDraftCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    branch_id = serializers.UUIDField()
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = POSCartItemInputSerializer(many=True, min_length=1, max_length=200)


class POSDraftUpdateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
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
    customer_name = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    customer_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")
    items = POSCartItemInputSerializer(many=True, min_length=1, max_length=200)
    payment = POSCheckoutPaymentInputSerializer()


class POSSaleSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return services.serialize_sale_dict(instance)
