from decimal import Decimal
from rest_framework import serializers

from .models import MallMembershipStatus, MallRole, MallStatus, MallUnitStatus


class MallCreateSerializer(serializers.Serializer):
    organization_id = serializers.UUIDField()
    name = serializers.CharField(max_length=255)
    code = serializers.CharField(max_length=32)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    contact_email = serializers.EmailField(required=False, allow_blank=True, default="")
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    city = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    country = serializers.CharField(max_length=100, required=False, allow_blank=True, default="India")
    timezone = serializers.CharField(max_length=64, required=False, allow_blank=True, default="Asia/Kolkata")
    operating_hours = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    is_public_directory_enabled = serializers.BooleanField(required=False, default=True)
    status = serializers.ChoiceField(
        choices=[MallStatus.PENDING_SETUP, MallStatus.ACTIVE],
        required=False,
        default=MallStatus.PENDING_SETUP,
    )

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Mall name is required.")
        return cleaned

    def validate_code(self, value):
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Mall code is required.")
        return cleaned


class MallUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    contact_email = serializers.EmailField(required=False, allow_blank=True)
    contact_phone = serializers.CharField(max_length=30, required=False, allow_blank=True)
    address_line1 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    address_line2 = serializers.CharField(max_length=255, required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    state = serializers.CharField(max_length=100, required=False, allow_blank=True)
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True)
    country = serializers.CharField(max_length=100, required=False, allow_blank=True)
    timezone = serializers.CharField(max_length=64, required=False, allow_blank=True)
    operating_hours = serializers.CharField(max_length=255, required=False, allow_blank=True)
    is_public_directory_enabled = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(choices=MallStatus.choices, required=False)

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Mall name cannot be blank.")
        return cleaned


class MallFloorCreateSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=16)
    name = serializers.CharField(max_length=100)
    level_order = serializers.IntegerField(required=False, default=0)
    is_active = serializers.BooleanField(required=False, default=True)

    def validate_code(self, value):
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Floor code is required.")
        return cleaned

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Floor name is required.")
        return cleaned


class MallUnitCreateSerializer(serializers.Serializer):
    floor_id = serializers.UUIDField()
    unit_number = serializers.CharField(max_length=32)
    zone_label = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    area_sqft = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    status = serializers.ChoiceField(
        choices=[MallUnitStatus.VACANT, MallUnitStatus.MAINTENANCE],
        required=False,
        default=MallUnitStatus.VACANT,
    )

    def validate_unit_number(self, value):
        cleaned = (value or "").strip().upper()
        if not cleaned:
            raise serializers.ValidationError("Unit number is required.")
        return cleaned


class MallLeaseInviteSerializer(serializers.Serializer):
    unit_id = serializers.UUIDField()
    shop_id = serializers.UUIDField()
    branch_id = serializers.UUIDField()
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    directory_name_snapshot = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)

    def validate(self, attrs):
        start_d = attrs.get("start_date")
        end_d = attrs.get("end_date")
        if start_d and end_d and end_d < start_d:
            raise serializers.ValidationError({"end_date": "End date cannot precede start date."})
        return attrs


class ShopMallLeaseRequestSerializer(serializers.Serializer):
    mall_id = serializers.UUIDField()
    unit_id = serializers.UUIDField()
    branch_id = serializers.UUIDField()
    start_date = serializers.DateField(required=False, allow_null=True)
    end_date = serializers.DateField(required=False, allow_null=True)
    directory_name_snapshot = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)

    def validate(self, attrs):
        start_d = attrs.get("start_date")
        end_d = attrs.get("end_date")
        if start_d and end_d and end_d < start_d:
            raise serializers.ValidationError({"end_date": "End date cannot precede start date."})
        return attrs


class MallLeaseActionSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class MallMemberCreateSerializer(serializers.Serializer):
    organization_membership_id = serializers.UUIDField()
    role = serializers.ChoiceField(choices=MallRole.choices, default=MallRole.MALL_STAFF)


class MallMemberUpdateSerializer(serializers.Serializer):
    role = serializers.ChoiceField(choices=MallRole.choices, required=False)
    status = serializers.ChoiceField(choices=MallMembershipStatus.choices, required=False)
