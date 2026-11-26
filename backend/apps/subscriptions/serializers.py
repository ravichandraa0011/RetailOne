from rest_framework import serializers

from .models import SubscriptionStatus


class SubscriptionPlanCreateSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=32)
    name = serializers.CharField(max_length=128)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    max_shops = serializers.IntegerField(min_value=0, required=False, allow_null=True, default=None)
    max_branches = serializers.IntegerField(min_value=0, required=False, allow_null=True, default=None)
    max_malls = serializers.IntegerField(min_value=0, required=False, allow_null=True, default=None)
    is_active = serializers.BooleanField(required=False, default=True)
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_code(self, value):
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Plan code is required.")
        return cleaned

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Plan name is required.")
        return cleaned

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank governance reason is required.")
        return cleaned


class SubscriptionPlanUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=128, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    max_shops = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    max_branches = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    max_malls = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    is_active = serializers.BooleanField(required=False)
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Plan name cannot be blank.")
        return cleaned

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank governance reason is required.")
        return cleaned


class OrganizationSubscriptionAssignSerializer(serializers.Serializer):
    plan_id = serializers.UUIDField()
    status = serializers.ChoiceField(
        choices=[SubscriptionStatus.ACTIVE, SubscriptionStatus.TRIALING],
        required=False,
        default=SubscriptionStatus.ACTIVE,
    )
    start_date = serializers.DateField(required=False)
    end_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate(self, attrs):
        start_d = attrs.get("start_date")
        end_d = attrs.get("end_date")
        if start_d and end_d and end_d < start_d:
            raise serializers.ValidationError({"end_date": "End date cannot precede start date."})
        return attrs

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank governance reason is required.")
        return cleaned


class OrganizationSubscriptionTransitionSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=SubscriptionStatus.choices)
    end_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True)
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank governance reason is required.")
        return cleaned
