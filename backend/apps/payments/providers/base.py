from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ProviderOrderResult:
    provider_order_id: str
    amount_paise: int
    currency: str
    receipt: str
    raw_metadata: dict


@dataclass(frozen=True)
class ProviderPaymentSnapshot:
    provider_order_id: str
    provider_payment_id: str
    amount_paise: int
    currency: str
    status: str  # "CAPTURED" | "AUTHORIZED" | "FAILED" | "PENDING"


@dataclass(frozen=True)
class ProviderRefundResult:
    provider_refund_id: str
    amount_paise: int
    status: str  # "PROCESSED" | "INITIATED" | "FAILED"


class PaymentProviderAdapter(ABC):
    """Provider-agnostic payment gateway boundary (D1)."""

    provider_code: str

    @abstractmethod
    def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        idempotency_key: str,
        notes: Optional[dict] = None,
    ) -> ProviderOrderResult:
        raise NotImplementedError

    @abstractmethod
    def verify_callback_signature(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        signature: str,
    ) -> bool:
        raise NotImplementedError

    @abstractmethod
    def fetch_payment(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        expected_amount_paise: int,
        expected_currency: str,
    ) -> ProviderPaymentSnapshot:
        raise NotImplementedError

    @abstractmethod
    def initiate_refund(
        self,
        *,
        provider_payment_id: str,
        amount_paise: int,
        idempotency_key: str,
        notes: Optional[dict] = None,
    ) -> ProviderRefundResult:
        raise NotImplementedError

    @abstractmethod
    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        headers: dict,
    ) -> bool:
        raise NotImplementedError
