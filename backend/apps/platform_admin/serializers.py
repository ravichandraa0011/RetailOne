from rest_framework import serializers

from apps.payments.models import SellerKYCStatus


class PlatformActionReasonSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, trim_whitespace=True)

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank governance reason is required.")
        return cleaned


class PlatformKYCReviewSerializer(serializers.Serializer):
    kyc_status = serializers.ChoiceField(
        choices=[
            SellerKYCStatus.PENDING_KYC,
            SellerKYCStatus.ACTIVE,
            SellerKYCStatus.NEEDS_CLARIFICATION,
            SellerKYCStatus.SUSPENDED,
        ]
    )
    reason = serializers.CharField(max_length=500, trim_whitespace=True)
    settlements_enabled = serializers.BooleanField(required=False)

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("A non-blank compliance review reason is required.")
        return cleaned
