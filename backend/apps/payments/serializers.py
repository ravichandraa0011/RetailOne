from decimal import Decimal
import re

from rest_framework import serializers

from .models import PaymentProviderType, SellerKYCStatus


class PaymentInitiateSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(
        choices=PaymentProviderType.choices,
        default=PaymentProviderType.SANDBOX_MOCK,
        required=False,
    )
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class PaymentVerifySerializer(serializers.Serializer):
    provider_order_id = serializers.CharField(max_length=128)
    provider_payment_id = serializers.CharField(max_length=128)
    provider_signature = serializers.CharField(max_length=256)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class PaymentCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class SandboxSimulateSerializer(serializers.Serializer):
    outcome = serializers.ChoiceField(choices=["SUCCESS", "FAILED"], default="SUCCESS")
    provider_payment_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class RefundRequestSerializer(serializers.Serializer):
    shop_order_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=255)
    amount = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        required=False,
        allow_null=True,
    )
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)

    def validate_reason(self, value):
        cleaned = (value or "").strip()
        if not cleaned:
            raise serializers.ValidationError("Refund reason is required.")
        return cleaned


class RefundApproveSerializer(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class RefundExecuteSerializer(serializers.Serializer):
    simulate_async = serializers.BooleanField(required=False, default=False)
    simulate_fail = serializers.BooleanField(required=False, default=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)


class SellerMerchantProfileUpdateSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(
        choices=PaymentProviderType.choices,
        default=PaymentProviderType.SANDBOX_MOCK,
        required=False,
    )
    provider_account_id = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    kyc_status = serializers.ChoiceField(
        choices=SellerKYCStatus.choices,
        default=SellerKYCStatus.NOT_STARTED,
        required=False,
    )
    bank_account_last4 = serializers.CharField(max_length=4, required=False, allow_blank=True, default="")
    settlements_enabled = serializers.BooleanField(required=False, default=False)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)

    def validate_bank_account_last4(self, value):
        cleaned = (value or "").strip()
        if cleaned and not re.fullmatch(r"\d{4}", cleaned):
            raise serializers.ValidationError("Bank account last4 must be exactly 4 digits.")
        return cleaned


class SettlementCreateSerializer(serializers.Serializer):
    utr_reference = serializers.CharField(max_length=128, required=False, allow_blank=True, default="")
    mark_settled = serializers.BooleanField(required=False, default=True)
    idempotency_key = serializers.CharField(max_length=128, required=False, allow_blank=False)
