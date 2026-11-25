from rest_framework import serializers

from . import services


class CustomerIdempotencySerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)


class CustomerCreateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    home_branch_id = serializers.UUIDField(required=False, allow_null=True)
    full_name = serializers.CharField(max_length=120)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    email = serializers.CharField(max_length=254, required=False, allow_blank=True, default="")
    marketing_opt_in = serializers.BooleanField(required=False, default=False)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True, default="")


class CustomerUpdateSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=True)
    home_branch_id = serializers.UUIDField(required=False, allow_null=True)
    full_name = serializers.CharField(max_length=120, required=False)
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    email = serializers.CharField(max_length=254, required=False, allow_blank=True)
    marketing_opt_in = serializers.BooleanField(required=False)
    notes = serializers.CharField(max_length=1000, required=False, allow_blank=True)


class CustomerSummarySerializer(serializers.Serializer):
    def to_representation(self, instance):
        return services.serialize_customer_summary_dict(instance)


class CustomerSerializer(serializers.Serializer):
    def to_representation(self, instance):
        return services.serialize_customer_dict(instance)
