from apps.payments.models import PaymentProviderType
from .base import PaymentProviderAdapter, ProviderOrderResult, ProviderPaymentSnapshot, ProviderRefundResult
from .sandbox import RazorpayRouteDeferredAdapter, SandboxMockProvider


def get_payment_provider(provider_name: str) -> PaymentProviderAdapter:
    if provider_name == PaymentProviderType.SANDBOX_MOCK:
        return SandboxMockProvider()
    if provider_name == PaymentProviderType.RAZORPAY_ROUTE:
        return RazorpayRouteDeferredAdapter()
    raise ValueError(f"Unsupported payment provider '{provider_name}'.")


__all__ = [
    "PaymentProviderAdapter",
    "ProviderOrderResult",
    "ProviderPaymentSnapshot",
    "ProviderRefundResult",
    "RazorpayRouteDeferredAdapter",
    "SandboxMockProvider",
    "get_payment_provider",
]
