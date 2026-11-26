import hashlib
import hmac
import json
import os
from typing import Optional

from .base import (
    PaymentProviderAdapter,
    ProviderOrderResult,
    ProviderPaymentSnapshot,
    ProviderRefundResult,
)

# Deterministic sandbox-only test secrets (zero live credentials)
DEFAULT_SANDBOX_KEY_SECRET = "r1_sandbox_test_key_secret_do_not_use_live"
DEFAULT_SANDBOX_WEBHOOK_SECRET = "r1_sandbox_test_webhook_secret_do_not_use_live"


def _get_sandbox_key_secret() -> str:
    return os.getenv("RETAILONE_SANDBOX_KEY_SECRET", DEFAULT_SANDBOX_KEY_SECRET)


def _get_sandbox_webhook_secret() -> str:
    return os.getenv("RETAILONE_SANDBOX_WEBHOOK_SECRET", DEFAULT_SANDBOX_WEBHOOK_SECRET)


class SandboxMockProvider(PaymentProviderAdapter):
    """
    Deterministic sandbox-only payment gateway adapter supporting HMAC-SHA256
    callback signature verification, signed webhook verification, and idempotent refunds.
    """

    provider_code = "SANDBOX_MOCK"

    @staticmethod
    def build_callback_signature(provider_order_id: str, provider_payment_id: str) -> str:
        msg = f"{provider_order_id}|{provider_payment_id}".encode("utf-8")
        return hmac.new(_get_sandbox_key_secret().encode("utf-8"), msg, hashlib.sha256).hexdigest()

    @staticmethod
    def build_webhook_signature(raw_body: bytes) -> str:
        return hmac.new(_get_sandbox_webhook_secret().encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        idempotency_key: str,
        notes: Optional[dict] = None,
    ) -> ProviderOrderResult:
        digest = hashlib.sha256(f"{idempotency_key}:{receipt}:{amount_paise}:{currency}".encode("utf-8")).hexdigest()[:18]
        return ProviderOrderResult(
            provider_order_id=f"sbx_ord_{digest}",
            amount_paise=amount_paise,
            currency=currency,
            receipt=receipt,
            raw_metadata={"sandbox": True, "notes": notes or {}},
        )

    def verify_callback_signature(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        signature: str,
    ) -> bool:
        if not provider_order_id or not provider_payment_id or not signature:
            return False
        expected = self.build_callback_signature(provider_order_id, provider_payment_id)
        return hmac.compare_digest(expected, signature.strip())

    def fetch_payment(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        expected_amount_paise: int,
        expected_currency: str,
    ) -> ProviderPaymentSnapshot:
        if provider_payment_id.startswith("sbx_fail_"):
            return ProviderPaymentSnapshot(
                provider_order_id=provider_order_id,
                provider_payment_id=provider_payment_id,
                amount_paise=expected_amount_paise,
                currency=expected_currency,
                status="FAILED",
            )
        return ProviderPaymentSnapshot(
            provider_order_id=provider_order_id,
            provider_payment_id=provider_payment_id,
            amount_paise=expected_amount_paise,
            currency=expected_currency,
            status="CAPTURED",
        )

    def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_paise: int,
        idempotency_key: str,
        notes: Optional[dict] = None,
    ) -> ProviderRefundResult:
        if (notes or {}).get("simulate_async"):
            st = "INITIATED"
        elif (notes or {}).get("simulate_fail"):
            st = "FAILED"
        else:
            st = "PROCESSED"
        digest = hashlib.sha256(f"{idempotency_key}:{provider_payment_id}:{amount_paise}".encode("utf-8")).hexdigest()[:18]
        return ProviderRefundResult(
            provider_refund_id=f"sbx_rfd_{digest}",
            amount_paise=amount_paise,
            status=st,
        )

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        headers: dict,
    ) -> bool:
        sig = (
            headers.get("X-Sandbox-Signature")
            or headers.get("x-sandbox-signature")
            or headers.get("X-Webhook-Signature")
            or headers.get("x-webhook-signature")
            or headers.get("X-Razorpay-Signature")
            or headers.get("x-razorpay-signature")
            or ""
        )
        if not sig or not raw_body:
            return False
        try:
            json.loads(raw_body.decode("utf-8"))
        except Exception:
            return False
        expected = self.build_webhook_signature(raw_body)
        return hmac.compare_digest(expected, sig.strip())


class RazorpayRouteDeferredAdapter(PaymentProviderAdapter):
    """Architectural placeholder confirming live Razorpay Route calls remain deferred in Phase 10 (D1)."""

    provider_code = "RAZORPAY_ROUTE"

    def _deferred(self):
        raise NotImplementedError(
            "Live Razorpay Route API integration is deferred until merchant/legal sign-off (use SANDBOX_MOCK)."
        )

    def create_order(self, **kwargs):
        self._deferred()

    def verify_callback_signature(self, **kwargs):
        return False

    def fetch_payment(self, **kwargs):
        self._deferred()

    def initiate_refund(self, **kwargs):
        self._deferred()

    def verify_webhook_signature(self, **kwargs):
        return False
