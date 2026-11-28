import hashlib
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP

from django.db import IntegrityError, transaction
from django.db.models import F, Sum
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.inventory import services as inv_services
from apps.orders import services as order_services
from apps.orders.models import (
    MarketplaceOrder,
    MarketplaceOrderStatus,
    MarketplacePaymentMethodSummary,
    OrderPaymentMethod,
    OrderPaymentStatus,
    ShopOrder,
    ShopOrderReturn,
    ShopOrderReturnStatus,
    ShopOrderStatus,
)
from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchRole,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import _check_tampered_headers, get_effective_branch_role
from .models import (
    LedgerAccountCode,
    LedgerDirection,
    LedgerEntry,
    LedgerTransaction,
    MarketplacePayment,
    MarketplacePaymentStatus,
    MarketplaceRefund,
    MarketplaceRefundStatus,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentOperation,
    PaymentOperationScope,
    PaymentOperationType,
    PaymentProviderType,
    PaymentSequenceCounter,
    PaymentVerificationSource,
    PlatformCommissionConfig,
    RefundClawbackStatus,
    SellerKYCStatus,
    SellerMerchantProfile,
    SellerSettlement,
    SellerSettlementItem,
    SellerSettlementStatus,
    ShopAllocationStatus,
    ShopPaymentAllocation,
    ShopRefundAllocation,
    WebhookEvent,
    WebhookProcessingStatus,
)
from .providers import get_payment_provider


class PaymentIntegrityError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Payment state consistency check failed."
    default_code = "payment_integrity_error"


def to_paise(amount: Decimal) -> int:
    d = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if not d.is_finite() or d <= Decimal("0.00"):
        raise ValidationError({"amount": "Amount must be finite and greater than zero."})
    return int((d * 100).to_integral_value(rounding=ROUND_HALF_UP))


def paise_to_decimal(paise: int) -> Decimal:
    return (Decimal(paise) / Decimal(100)).quantize(Decimal("0.01"))


def _compute_payment_request_hash(scope_type: str, scope_id, op_type: str, action: str, target_id, payload: dict) -> str:
    envelope = {
        "scope_type": str(scope_type),
        "scope_id": str(uuid.UUID(str(scope_id))),
        "operation_type": str(op_type),
        "action": str(action),
        "target_id": str(uuid.UUID(str(target_id))) if target_id else None,
        "payload": payload,
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _allocate_sequence_number(kind: str) -> str:
    counter = PaymentSequenceCounter.objects.select_for_update().filter(pk=1).first()
    if counter is None:
        try:
            with transaction.atomic():
                PaymentSequenceCounter.objects.create(id=1)
        except IntegrityError:
            pass
        counter = PaymentSequenceCounter.objects.select_for_update().get(pk=1)

    if kind == "PAY":
        seq = counter.next_payment_seq
        counter.next_payment_seq = seq + 1
        counter.save(update_fields=["next_payment_seq", "updated_at"])
        return f"PAY-{seq:06d}"
    if kind == "RFD":
        seq = counter.next_refund_seq
        counter.next_refund_seq = seq + 1
        counter.save(update_fields=["next_refund_seq", "updated_at"])
        return f"RFD-{seq:06d}"
    if kind == "STL":
        seq = counter.next_settlement_seq
        counter.next_settlement_seq = seq + 1
        counter.save(update_fields=["next_settlement_seq", "updated_at"])
        return f"STL-{seq:06d}"
    raise ValueError(f"Unknown sequence kind '{kind}'.")


def _lookup_existing_payment_operation(scope_type: str, scope_id, key: str, req_hash: str):
    existing = PaymentOperation.objects.filter(scope_type=scope_type, scope_id=scope_id, idempotency_key=key).first()
    if existing is None:
        return None
    if not existing.is_finalized:
        raise PaymentIntegrityError("Existing payment operation is unfinalized.")
    if existing.request_hash != req_hash:
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different payment operation, target, or payload."
        )
    return existing.response_payload, existing.response_status


def _claim_or_replay_payment_operation(*, scope_type: str, scope_id, op_type: str, key: str, req_hash: str, actor):
    existing = (
        PaymentOperation.objects.select_for_update()
        .filter(scope_type=scope_type, scope_id=scope_id, idempotency_key=key)
        .first()
    )
    if existing is not None:
        if not existing.is_finalized:
            raise PaymentIntegrityError("Unfinalized payment operation encountered.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different payment operation, target, or payload."
        )

    try:
        with transaction.atomic():
            claim = PaymentOperation.objects.create(
                scope_type=scope_type,
                scope_id=scope_id,
                operation_type=op_type,
                idempotency_key=key,
                request_hash=req_hash,
                is_finalized=False,
                actor=actor,
            )
            return claim, None, None
    except IntegrityError:
        existing = PaymentOperation.objects.select_for_update().get(
            scope_type=scope_type, scope_id=scope_id, idempotency_key=key
        )
        if not existing.is_finalized:
            raise PaymentIntegrityError("Concurrent payment operation is unfinalized.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different payment operation, target, or payload."
        )


def post_balanced_ledger_transaction(*, idempotency_key: str, reference_type: str, reference_id, description: str, entries: list[dict]):
    """
    Create an immutable balanced double-entry LedgerTransaction (`sum(DEBIT) == sum(CREDIT)`).
    Idempotent by unique `idempotency_key`.
    """
    existing = LedgerTransaction.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return existing

    if not entries:
        raise PaymentIntegrityError("Ledger transaction requires at least two entries.")

    debits = Decimal("0.00")
    credits = Decimal("0.00")
    for ent in entries:
        amt = Decimal(str(ent["amount"])).quantize(Decimal("0.01"))
        if not amt.is_finite() or amt <= Decimal("0.00"):
            raise PaymentIntegrityError("Ledger entry amount must be finite and positive.")
        if ent["direction"] == LedgerDirection.DEBIT:
            debits += amt
        elif ent["direction"] == LedgerDirection.CREDIT:
            credits += amt
        else:
            raise PaymentIntegrityError(f"Invalid ledger direction '{ent['direction']}'.")

    if debits != credits or debits <= Decimal("0.00"):
        raise PaymentIntegrityError(
            f"Unbalanced double-entry ledger transaction (debits={debits}, credits={credits})."
        )

    try:
        with transaction.atomic():
            tx = LedgerTransaction.objects.create(
                idempotency_key=idempotency_key,
                reference_type=reference_type,
                reference_id=reference_id,
                description=description[:255],
            )
            for ent in entries:
                LedgerEntry.objects.create(
                    transaction=tx,
                    shop_id=ent.get("shop_id"),
                    account_code=ent["account_code"],
                    direction=ent["direction"],
                    amount=Decimal(str(ent["amount"])).quantize(Decimal("0.01")),
                    currency=ent.get("currency", "INR"),
                )
            return tx
    except IntegrityError:
        return LedgerTransaction.objects.get(idempotency_key=idempotency_key)


# =============================================================================
# SERIALIZERS
# =============================================================================


def serialize_payment_dict(payment: MarketplacePayment) -> dict:
    attempts = list(payment.attempts.order_by("attempt_number"))
    allocations = list(payment.allocations.select_related("shop", "shop_order").order_by("created_at", "id"))
    return {
        "id": str(payment.id),
        "payment_number": payment.payment_number,
        "marketplace_order_id": str(payment.marketplace_order_id),
        "marketplace_order_number": payment.marketplace_order.order_number,
        "buyer_id": str(payment.buyer_id),
        "provider": payment.provider,
        "currency": payment.currency,
        "amount": str(payment.amount),
        "amount_paise": to_paise(payment.amount),
        "captured_amount": str(payment.captured_amount),
        "refunded_amount": str(payment.refunded_amount),
        "status": payment.status,
        "provider_order_id": payment.provider_order_id,
        "provider_payment_id": payment.provider_payment_id,
        "verified_via": payment.verified_via,
        "verified_at": payment.verified_at.isoformat() if payment.verified_at else None,
        "failure_reason": payment.failure_reason,
        "attempts": [
            {
                "id": str(a.id),
                "attempt_number": a.attempt_number,
                "provider_order_id": a.provider_order_id,
                "provider_payment_id": a.provider_payment_id,
                "amount_paise": a.amount_paise,
                "status": a.status,
                "failure_code": a.failure_code,
                "failure_reason": a.failure_reason,
                "created_at": a.created_at.isoformat(),
            }
            for a in attempts
        ],
        "allocations": [
            {
                "id": str(al.id),
                "shop_id": str(al.shop_id),
                "shop_name": al.shop.name,
                "shop_order_id": str(al.shop_order_id),
                "shop_order_number": al.shop_order.order_number,
                "gross_amount": str(al.gross_amount),
                "commission_bps_applied": al.commission_bps_applied,
                "platform_fee_amount": str(al.platform_fee_amount),
                "tcs_amount": str(al.tcs_amount),
                "tax_configured": al.tax_configured,
                "net_seller_amount": str(al.net_seller_amount),
                "refunded_amount": str(al.refunded_amount),
                "status": al.status,
                "allocated_at": al.allocated_at.isoformat() if al.allocated_at else None,
            }
            for al in allocations
        ],
        "created_at": payment.created_at.isoformat(),
        "updated_at": payment.updated_at.isoformat(),
    }


def serialize_refund_dict(refund: MarketplaceRefund) -> dict:
    return {
        "id": str(refund.id),
        "refund_number": refund.refund_number,
        "marketplace_payment_id": str(refund.marketplace_payment_id),
        "marketplace_order_id": str(refund.marketplace_order_id),
        "shop_order_id": str(refund.shop_order_id),
        "shop_order_number": refund.shop_order.order_number,
        "shop_id": str(refund.shop_id),
        "shop_name": refund.shop.name,
        "provider": refund.provider,
        "amount": str(refund.amount),
        "currency": refund.currency,
        "status": refund.status,
        "provider_refund_id": refund.provider_refund_id,
        "reason": refund.reason,
        "failure_reason": refund.failure_reason,
        "requested_by_email": refund.requested_by.email,
        "approved_by_email": refund.approved_by.email if refund.approved_by else None,
        "executed_by_email": refund.executed_by.email if refund.executed_by else None,
        "approved_at": refund.approved_at.isoformat() if refund.approved_at else None,
        "initiated_at": refund.initiated_at.isoformat() if refund.initiated_at else None,
        "processed_at": refund.processed_at.isoformat() if refund.processed_at else None,
        "created_at": refund.created_at.isoformat(),
    }


def serialize_settlement_dict(settlement: SellerSettlement) -> dict:
    items = list(settlement.items.select_related("shop_allocation", "shop_allocation__shop_order").order_by("id"))
    return {
        "id": str(settlement.id),
        "settlement_number": settlement.settlement_number,
        "shop_id": str(settlement.shop_id),
        "shop_name": settlement.shop.name,
        "provider": settlement.provider,
        "provider_settlement_id": settlement.provider_settlement_id,
        "utr_reference": settlement.utr_reference,
        "currency": settlement.currency,
        "gross_amount": str(settlement.gross_amount),
        "commission_deducted": str(settlement.commission_deducted),
        "refund_clawback_deducted": str(settlement.refund_clawback_deducted),
        "net_payout_amount": str(settlement.net_payout_amount),
        "status": settlement.status,
        "settled_at": settlement.settled_at.isoformat() if settlement.settled_at else None,
        "created_at": settlement.created_at.isoformat(),
        "items": [
            {
                "id": str(it.id),
                "shop_allocation_id": str(it.shop_allocation_id),
                "shop_order_number": it.shop_allocation.shop_order.order_number,
                "gross_amount": str(it.gross_amount),
                "platform_fee_amount": str(it.platform_fee_amount),
                "refund_offset_amount": str(it.refund_offset_amount),
                "net_amount": str(it.net_amount),
            }
            for it in items
        ],
    }


def serialize_merchant_profile_dict(shop: Shop, profile: SellerMerchantProfile | None) -> dict:
    if profile is None:
        return {
            "shop_id": str(shop.id),
            "shop_name": shop.name,
            "provider": PaymentProviderType.SANDBOX_MOCK,
            "provider_account_id": "",
            "kyc_status": SellerKYCStatus.NOT_STARTED,
            "bank_account_last4": "",
            "settlements_enabled": False,
            "live_payments_eligible": False,
            "sandbox_payments_eligible": True,
        }
    return {
        "id": str(profile.id),
        "shop_id": str(shop.id),
        "shop_name": shop.name,
        "provider": profile.provider,
        "provider_account_id": profile.provider_account_id,
        "kyc_status": profile.kyc_status,
        "bank_account_last4": profile.bank_account_last4,
        "settlements_enabled": profile.settlements_enabled,
        "live_payments_eligible": bool(
            profile.kyc_status == SellerKYCStatus.ACTIVE
            and profile.settlements_enabled
            and profile.provider_account_id
        ),
        "sandbox_payments_eligible": True,
        "updated_at": profile.updated_at.isoformat(),
    }


# =============================================================================
# BUYER PAYMENT INITIATION, RETRY, VERIFICATION & FAILURE/CANCELLATION
# =============================================================================


def _authorize_buyer_order_read_only(buyer, marketplace_order_id):
    if not buyer or not buyer.is_authenticated or not buyer.is_active:
        raise PermissionDenied("Active authenticated user required.")
    row = MarketplaceOrder.objects.filter(pk=marketplace_order_id).values("id", "buyer_id").first()
    if row is None:
        raise Http404("Marketplace order not found.")
    if row["buyer_id"] != buyer.id:
        raise PermissionDenied("You do not have permission to access this order.")


def initiate_or_retry_payment(
    buyer,
    marketplace_order_id,
    *,
    provider_name: str = PaymentProviderType.SANDBOX_MOCK,
    retry: bool = False,
    raw_header_key=None,
    body_key=None,
):
    _authorize_buyer_order_read_only(buyer, marketplace_order_id)
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    adapter = get_payment_provider(provider_name)

    op_type = PaymentOperationType.PAY_RETRY if retry else PaymentOperationType.PAY_INITIATE
    action = "retry_payment" if retry else "initiate_payment"
    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.BUYER,
        buyer.id,
        op_type,
        action,
        marketplace_order_id,
        {"provider": provider_name, "retry": retry},
    )

    # Check existing finalized idempotency replay BEFORE calling provider
    early_replay = _lookup_existing_payment_operation(PaymentOperationScope.BUYER, buyer.id, key, req_hash)
    if early_replay is not None:
        return early_replay

    # Step 1 (Short TX, NO provider HTTP): Validate order/KYC, get-or-create MarketplacePayment & determine attempt#
    with transaction.atomic():
        claim_check = PaymentOperation.objects.select_for_update().filter(
            scope_type=PaymentOperationScope.BUYER, scope_id=buyer.id, idempotency_key=key
        ).first()
        if claim_check is not None:
            if not claim_check.is_finalized:
                raise PaymentIntegrityError("Concurrent payment operation is still pending.")
            if claim_check.request_hash == req_hash:
                return claim_check.response_payload, claim_check.response_status
            raise inv_services.ConflictError("Idempotency key conflict.")

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        if mkt_order.buyer_id != buyer.id:
            raise PermissionDenied("Not authorized for this order.")
        if mkt_order.payment_method_summary != MarketplacePaymentMethodSummary.ONLINE_PREPAID:
            raise ValidationError({"payment": "Online payments are only valid for ONLINE_PREPAID orders."})
        if mkt_order.status == MarketplaceOrderStatus.CANCELLED:
            raise inv_services.ConflictError("Cannot initiate payment for a cancelled order.")

        children = list(
            ShopOrder.objects.select_for_update()
            .filter(marketplace_order=mkt_order)
            .select_related("shop", "shop__organization")
            .order_by("id")
        )
        for c in children:
            if not c.shop.organization.is_active or c.shop.status != ShopStatus.ACTIVE:
                raise ValidationError({"payment": f"Shop '{c.shop.name}' is currently inactive or suspended."})
        # D6: Live providers require verified KYC + active provider_account_id; SANDBOX_MOCK works without onboarding
        if provider_name != PaymentProviderType.SANDBOX_MOCK:
            profiles = {
                p.shop_id: p
                for p in SellerMerchantProfile.objects.filter(shop_id__in=[c.shop_id for c in children])
            }
            for c in children:
                prof = profiles.get(c.shop_id)
                if (
                    prof is None
                    or prof.provider != provider_name
                    or prof.kyc_status != SellerKYCStatus.ACTIVE
                    or not prof.settlements_enabled
                    or not prof.provider_account_id
                ):
                    raise ValidationError(
                        {"payment": f"Shop '{c.shop.name}' has not completed {provider_name} onboarding/KYC."}
                    )

        payment = (
            MarketplacePayment.objects.select_for_update()
            .filter(marketplace_order=mkt_order)
            .exclude(status=MarketplacePaymentStatus.CANCELLED)
            .order_by("-created_at")
            .first()
        )
        if payment is not None and payment.status in (
            MarketplacePaymentStatus.CAPTURED,
            MarketplacePaymentStatus.AUTHORIZED,
            MarketplacePaymentStatus.PARTIALLY_REFUNDED,
            MarketplacePaymentStatus.REFUNDED,
        ):
            raise inv_services.ConflictError("Order payment has already been authorized or captured.")

        if payment is None:
            payment = MarketplacePayment.objects.create(
                payment_number=_allocate_sequence_number("PAY"),
                marketplace_order=mkt_order,
                buyer=buyer,
                provider=provider_name,
                currency=mkt_order.currency,
                amount=mkt_order.total_amount,
                status=MarketplacePaymentStatus.CREATED,
            )

        existing_attempts = list(
            PaymentAttempt.objects.select_for_update().filter(marketplace_payment=payment).order_by("attempt_number")
        )
        next_attempt_num = (existing_attempts[-1].attempt_number + 1) if existing_attempts else 1

        if existing_attempts:
            latest = existing_attempts[-1]
            if latest.status == PaymentAttemptStatus.INITIATING:
                raise inv_services.ConflictError("A payment initiation is already in progress for this order.")
            if not retry and latest.status == PaymentAttemptStatus.PENDING and latest.provider_order_id:
                claim, replay_p, replay_s = _claim_or_replay_payment_operation(
                    scope_type=PaymentOperationScope.BUYER,
                    scope_id=buyer.id,
                    op_type=op_type,
                    key=key,
                    req_hash=req_hash,
                    actor=buyer,
                )
                if claim is None:
                    return replay_p, replay_s
                payload_out = serialize_payment_dict(payment)
                PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
                    is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
                )
                return payload_out, status.HTTP_200_OK

        if retry:
            PaymentAttempt.objects.filter(
                marketplace_payment=payment,
                status=PaymentAttemptStatus.PENDING,
            ).update(status=PaymentAttemptStatus.CANCELLED)

        amount_paise = to_paise(payment.amount)
        currency = payment.currency
        receipt = f"{mkt_order.order_number}-ATT{next_attempt_num}"
        provider_idem_key = f"pay:{payment.id}:att:{next_attempt_num}"
        payment_id = payment.id

        attempt = PaymentAttempt.objects.create(
            marketplace_payment=payment,
            attempt_number=next_attempt_num,
            idempotency_key=provider_idem_key,
            provider=provider_name,
            provider_order_id="",
            amount_paise=amount_paise,
            currency=currency,
            status=PaymentAttemptStatus.INITIATING,
        )
        attempt_id = attempt.id

    # Step 2 (Zero DB locks held during external PA call!)
    try:
        prov_order = adapter.create_order(
            amount_paise=amount_paise,
            currency=currency,
            receipt=receipt,
            idempotency_key=provider_idem_key,
            notes={"marketplace_order_id": str(marketplace_order_id), "attempt": next_attempt_num},
        )
    except NotImplementedError as exc:
        with transaction.atomic():
            PaymentAttempt.objects.filter(pk=attempt_id, status=PaymentAttemptStatus.INITIATING).update(
                status=PaymentAttemptStatus.FAILED,
                failure_reason=str(exc)[:255],
            )
        raise ValidationError({"provider": str(exc)})
    except Exception as exc:
        with transaction.atomic():
            PaymentAttempt.objects.filter(pk=attempt_id, status=PaymentAttemptStatus.INITIATING).update(
                status=PaymentAttemptStatus.FAILED,
                failure_reason=str(exc)[:255],
            )
        raise

    # Step 3 (Reconcile TX): Lock parent -> payment -> attempt -> persist order ID & finalized claim
    with transaction.atomic():
        claim, replay_payload, replay_status = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.BUYER,
            scope_id=buyer.id,
            op_type=op_type,
            key=key,
            req_hash=req_hash,
            actor=buyer,
        )
        if claim is None:
            return replay_payload, replay_status

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
        payment = MarketplacePayment.objects.select_for_update().get(pk=payment_id)
        attempt = PaymentAttempt.objects.select_for_update().get(pk=attempt_id)

        if payment.status in (
            MarketplacePaymentStatus.CAPTURED,
            MarketplacePaymentStatus.PARTIALLY_REFUNDED,
            MarketplacePaymentStatus.REFUNDED,
        ):
            raise inv_services.ConflictError("Payment was already captured concurrently.")

        attempt.provider_order_id = prov_order.provider_order_id
        attempt.status = PaymentAttemptStatus.PENDING
        attempt.save(update_fields=["provider_order_id", "status", "updated_at"])

        payment.provider = provider_name
        payment.provider_order_id = prov_order.provider_order_id
        payment.status = MarketplacePaymentStatus.PENDING
        payment.failure_reason = ""
        payment.save(update_fields=["provider", "provider_order_id", "status", "failure_reason", "updated_at"])

        order_services.apply_online_payment_status_locked(
            mkt_order,
            children,
            order_payment_status=OrderPaymentStatus.PAYMENT_PENDING,
        )

        payload_out = serialize_payment_dict(payment)
        code = status.HTTP_201_CREATED
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=code,
            response_payload=payload_out,
        )
        return payload_out, code


def _resolve_shop_commission_bps(shop: Shop) -> int:
    shop_cfg = PlatformCommissionConfig.objects.filter(shop=shop, is_active=True).first()
    if shop_cfg is not None:
        return shop_cfg.rate_bps
    global_cfg = PlatformCommissionConfig.objects.filter(shop__isnull=True, is_active=True).first()
    if global_cfg is not None:
        return global_cfg.rate_bps
    return 0


def _reconcile_payment_captured_locked(
    *,
    mkt_order: MarketplaceOrder,
    children: list[ShopOrder],
    payment: MarketplacePayment,
    provider_order_id: str,
    provider_payment_id: str,
    verified_via: str,
):
    """Idempotent shared capture reconciler used by both /verify/ callback and signed webhooks."""
    if payment.status in (
        MarketplacePaymentStatus.CAPTURED,
        MarketplacePaymentStatus.PARTIALLY_REFUNDED,
        MarketplacePaymentStatus.REFUNDED,
    ):
        if payment.provider_payment_id and payment.provider_payment_id != provider_payment_id:
            raise PaymentIntegrityError("Payment already captured under a different provider_payment_id.")
        return

    if payment.status in (MarketplacePaymentStatus.CANCELLED,):
        raise inv_services.ConflictError("Cannot capture a cancelled payment.")

    now = timezone.now()
    attempt = PaymentAttempt.objects.select_for_update().filter(
        marketplace_payment=payment, provider_order_id=provider_order_id
    ).first()
    if attempt is not None:
        attempt.provider_payment_id = provider_payment_id
        attempt.status = PaymentAttemptStatus.SUCCEEDED
        attempt.save(update_fields=["provider_payment_id", "status", "updated_at"])

    payment.provider_order_id = provider_order_id
    payment.provider_payment_id = provider_payment_id
    payment.captured_amount = payment.amount
    payment.status = MarketplacePaymentStatus.CAPTURED
    payment.verified_via = verified_via
    payment.verified_at = now
    payment.failure_reason = ""
    payment.save(
        update_fields=[
            "provider_order_id",
            "provider_payment_id",
            "captured_amount",
            "status",
            "verified_via",
            "verified_at",
            "failure_reason",
            "updated_at",
        ]
    )

    order_services.apply_online_payment_status_locked(
        mkt_order,
        children,
        order_payment_status=OrderPaymentStatus.PAID,
    )

    ledger_entries = [
        {
            "shop_id": None,
            "account_code": LedgerAccountCode.PA_ESCROW_CONTROL,
            "direction": LedgerDirection.DEBIT,
            "amount": payment.amount,
            "currency": payment.currency,
        }
    ]

    for so in children:
        alloc, created = ShopPaymentAllocation.objects.get_or_create(
            marketplace_payment=payment,
            shop_order=so,
            defaults={
                "shop": so.shop,
                "currency": so.currency,
                "gross_amount": so.total_amount,
                "commission_bps_applied": _resolve_shop_commission_bps(so.shop),
                "platform_fee_amount": Decimal("0.00"),
                "tcs_amount": Decimal("0.00"),
                "tax_configured": False,
                "net_seller_amount": so.total_amount,
                "status": ShopAllocationStatus.ALLOCATED,
                "allocated_at": now,
            },
        )
        if created:
            gross_paise = to_paise(so.total_amount)
            fee_paise = (gross_paise * alloc.commission_bps_applied) // 10000
            fee_dec = paise_to_decimal(fee_paise)
            net_dec = so.total_amount - fee_dec
            alloc.platform_fee_amount = fee_dec
            alloc.net_seller_amount = net_dec
            alloc.save(update_fields=["platform_fee_amount", "net_seller_amount", "updated_at"])

        ledger_entries.append(
            {
                "shop_id": so.shop_id,
                "account_code": LedgerAccountCode.SELLER_PAYABLE,
                "direction": LedgerDirection.CREDIT,
                "amount": alloc.net_seller_amount,
                "currency": alloc.currency,
            }
        )
        if alloc.platform_fee_amount > Decimal("0.00"):
            ledger_entries.append(
                {
                    "shop_id": so.shop_id,
                    "account_code": LedgerAccountCode.PLATFORM_COMMISSION,
                    "direction": LedgerDirection.CREDIT,
                    "amount": alloc.platform_fee_amount,
                    "currency": alloc.currency,
                }
            )

    post_balanced_ledger_transaction(
        idempotency_key=f"ledger:capture:{payment.id}",
        reference_type="MARKETPLACE_PAYMENT",
        reference_id=payment.id,
        description=f"Online payment capture {payment.payment_number} for {mkt_order.order_number}",
        entries=ledger_entries,
    )


def verify_online_payment(buyer, marketplace_order_id, validated_data: dict, *, raw_header_key=None):
    _authorize_buyer_order_read_only(buyer, marketplace_order_id)
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    prov_order_id = validated_data["provider_order_id"].strip()
    prov_payment_id = validated_data["provider_payment_id"].strip()
    prov_signature = validated_data["provider_signature"].strip()

    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.BUYER,
        buyer.id,
        PaymentOperationType.PAY_VERIFY,
        "verify_payment",
        marketplace_order_id,
        {
            "provider_order_id": prov_order_id,
            "provider_payment_id": prov_payment_id,
            "provider_signature": prov_signature,
        },
    )

    early_replay = _lookup_existing_payment_operation(PaymentOperationScope.BUYER, buyer.id, key, req_hash)
    if early_replay is not None:
        return early_replay

    # Read-only fetch of payment metadata for provider selection & expected amounts
    payment_meta = (
        MarketplacePayment.objects.filter(
            marketplace_order_id=marketplace_order_id,
            provider_order_id=prov_order_id,
        )
        .values("id", "provider", "amount", "currency")
        .first()
    )
    if payment_meta is None:
        raise ValidationError({"provider_order_id": "No matching payment session found for this order."})

    adapter = get_payment_provider(payment_meta["provider"])
    # Verify provider HMAC callback signature BEFORE touching DB or marking PAID
    if not adapter.verify_callback_signature(
        provider_order_id=prov_order_id,
        provider_payment_id=prov_payment_id,
        signature=prov_signature,
    ):
        raise ValidationError({"provider_signature": "Invalid payment signature. Order was not marked paid."})

    # External provider fetch OUTSIDE DB locks
    expected_paise = to_paise(payment_meta["amount"])
    try:
        snapshot = adapter.fetch_payment(
            provider_order_id=prov_order_id,
            provider_payment_id=prov_payment_id,
            expected_amount_paise=expected_paise,
            expected_currency=payment_meta["currency"],
        )
    except NotImplementedError as exc:
        raise ValidationError({"provider": str(exc)})
    if snapshot.amount_paise != expected_paise or snapshot.currency != payment_meta["currency"]:
        raise PaymentIntegrityError("Provider payment amount or currency mismatch.")

    # Atomic reconciliation inside lock order: Claim -> MarketplaceOrder -> ShopOrders asc -> Payment
    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.BUYER,
            scope_id=buyer.id,
            op_type=PaymentOperationType.PAY_VERIFY,
            key=key,
            req_hash=req_hash,
            actor=buyer,
        )
        if claim is None:
            return replay_p, replay_s

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).select_related("shop").order_by("id"))
        payment = MarketplacePayment.objects.select_for_update().get(pk=payment_meta["id"])

        if snapshot.status == "FAILED":
            attempt = PaymentAttempt.objects.select_for_update().filter(
                marketplace_payment=payment, provider_order_id=prov_order_id
            ).first()
            if attempt is not None:
                attempt.provider_payment_id = prov_payment_id
                attempt.status = PaymentAttemptStatus.FAILED
                attempt.failure_reason = "Provider reported payment failure."
                attempt.save(update_fields=["provider_payment_id", "status", "failure_reason", "updated_at"])
            if payment.status not in (MarketplacePaymentStatus.CAPTURED, MarketplacePaymentStatus.PARTIALLY_REFUNDED, MarketplacePaymentStatus.REFUNDED):
                payment.status = MarketplacePaymentStatus.FAILED
                payment.failure_reason = "Provider reported payment failure."
                payment.save(update_fields=["status", "failure_reason", "updated_at"])
                order_services.apply_online_payment_status_locked(
                    mkt_order, children, order_payment_status=OrderPaymentStatus.FAILED
                )
            payload_out = serialize_payment_dict(payment)
            PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
                is_finalized=True, response_status=status.HTTP_402_PAYMENT_REQUIRED, response_payload=payload_out
            )
            return payload_out, status.HTTP_402_PAYMENT_REQUIRED

        if snapshot.status != "CAPTURED":
            raise ValidationError({"payment": f"Provider payment status is '{snapshot.status}', not CAPTURED."})

        _reconcile_payment_captured_locked(
            mkt_order=mkt_order,
            children=children,
            payment=payment,
            provider_order_id=prov_order_id,
            provider_payment_id=prov_payment_id,
            verified_via=PaymentVerificationSource.CALLBACK_SIGNATURE,
        )

        payload_out = serialize_payment_dict(payment)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def cancel_unpaid_online_payment(buyer, marketplace_order_id, *, reason="", raw_header_key=None, body_key=None):
    """Explicit payment-session cancellation releasing reserved inventory via orders/inventory services (D2)."""
    _authorize_buyer_order_read_only(buyer, marketplace_order_id)
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    norm_reason = (reason or "").strip() or "Buyer cancelled unpaid online payment."
    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.BUYER,
        buyer.id,
        PaymentOperationType.PAY_CANCEL,
        "cancel_payment",
        marketplace_order_id,
        {"reason": norm_reason},
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.BUYER,
            scope_id=buyer.id,
            op_type=PaymentOperationType.PAY_CANCEL,
            key=key,
            req_hash=req_hash,
            actor=buyer,
        )
        if claim is None:
            return replay_p, replay_s

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))

        payment = (
            MarketplacePayment.objects.select_for_update()
            .filter(marketplace_order=mkt_order)
            .order_by("-created_at")
            .first()
        )
        if payment is not None:
            if payment.status in (
                MarketplacePaymentStatus.CAPTURED,
                MarketplacePaymentStatus.PARTIALLY_REFUNDED,
                MarketplacePaymentStatus.REFUNDED,
            ):
                raise inv_services.ConflictError("Payment already captured; request a refund after cancellation instead.")
            if payment.status not in (MarketplacePaymentStatus.CANCELLED, MarketplacePaymentStatus.FAILED):
                payment.status = MarketplacePaymentStatus.CANCELLED
                payment.failure_reason = norm_reason[:255]
                payment.save(update_fields=["status", "failure_reason", "updated_at"])
                PaymentAttempt.objects.filter(
                    marketplace_payment=payment,
                    status__in=[PaymentAttemptStatus.INITIATING, PaymentAttemptStatus.PENDING],
                ).update(status=PaymentAttemptStatus.CANCELLED)

        order_services.cancel_online_order_for_payment_failure_locked(
            mkt_order,
            children,
            actor=buyer,
            reason=norm_reason,
        )

        payload_out = (
            serialize_payment_dict(payment)
            if payment is not None
            else {"marketplace_order_id": str(mkt_order.id), "status": "CANCELLED", "order_status": mkt_order.status}
        )
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


# =============================================================================
# REFUNDS WITH MANDATORY SHOP MANAGER APPROVAL (D5)
# =============================================================================


def _authorize_shop_payment_action(request_or_none, shop_id, actor, *, manager_required: bool, branch_id=None):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Active authenticated user required.")
    shop = Shop.objects.select_related("organization").filter(pk=shop_id).first()
    if shop is None:
        raise Http404("Shop not found.")
    if request_or_none is not None and not _check_tampered_headers(request_or_none, shop):
        raise PermissionDenied("Context header mismatch.")

    org_mem = (
        OrganizationMembership.objects.filter(
            organization_id=shop.organization_id,
            user=actor,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        .select_related("organization")
        .first()
    )
    if not org_mem:
        raise PermissionDenied("Active organization membership required.")

    shop_mem = ShopMembership.objects.filter(
        shop=shop, organization_membership=org_mem, status=AssignmentStatus.ACTIVE
    ).first()
    is_org_privileged = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
    if not is_org_privileged and not shop_mem:
        raise PermissionDenied("Active shop membership required.")

    if branch_id is not None:
        branch = Branch.objects.get(pk=branch_id, shop=shop)
        eff_role, is_all_mgr = get_effective_branch_role(org_mem, shop_mem, branch)
        if manager_required:
            allowed = bool(
                is_org_privileged
                or is_all_mgr
                or (shop_mem and shop_mem.role == ShopRole.SHOP_OWNER)
                or eff_role == BranchRole.BRANCH_MANAGER
            )
            if not allowed:
                raise PermissionDenied("Shop Manager or Owner permission is required.")
        elif eff_role not in (BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF):
            raise PermissionDenied("Branch staff or manager permission is required.")
    else:
        if manager_required:
            allowed = bool(
                is_org_privileged
                or (
                    shop_mem
                    and (
                        shop_mem.role == ShopRole.SHOP_OWNER
                        or (shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES)
                    )
                )
            )
            if not allowed:
                raise PermissionDenied("Shop-wide Manager or Owner permission is required.")
    return shop


def _reconcile_refund_processed_locked(
    *,
    mkt_order: MarketplaceOrder,
    children: list[ShopOrder],
    payment: MarketplacePayment,
    refund: MarketplaceRefund,
    provider_refund_id: str,
):
    if refund.status == MarketplaceRefundStatus.PROCESSED:
        if refund.provider_refund_id and refund.provider_refund_id != provider_refund_id:
            raise PaymentIntegrityError("Refund already processed under a different provider_refund_id.")
        return
    if refund.status == MarketplaceRefundStatus.CANCELLED:
        raise inv_services.ConflictError("Cannot process a cancelled refund.")

    now = timezone.now()
    if payment.refunded_amount + refund.amount > payment.captured_amount:
        raise PaymentIntegrityError("Refund amount exceeds remaining captured payment balance.")

    alloc = ShopPaymentAllocation.objects.select_for_update().get(
        marketplace_payment=payment, shop_order=refund.shop_order
    )
    if alloc.refunded_amount + refund.amount > alloc.gross_amount:
        raise PaymentIntegrityError("Refund amount exceeds remaining shop allocation gross amount.")

    refund.provider_refund_id = provider_refund_id
    refund.status = MarketplaceRefundStatus.PROCESSED
    refund.processed_at = now
    refund.failure_reason = ""
    refund.save(
        update_fields=["provider_refund_id", "status", "processed_at", "failure_reason", "updated_at"]
    )

    alloc.refunded_amount = alloc.refunded_amount + refund.amount
    if alloc.refunded_amount >= alloc.gross_amount:
        alloc.status = ShopAllocationStatus.REVERSED
    else:
        alloc.status = ShopAllocationStatus.PARTIALLY_REVERSED
    alloc.save(update_fields=["refunded_amount", "status", "updated_at"])

    ref_alloc, _ = ShopRefundAllocation.objects.get_or_create(
        refund=refund,
        defaults={
            "shop_allocation": alloc,
            "shop": refund.shop,
            "amount": refund.amount,
            "clawback_status": RefundClawbackStatus.REVERSED,
            "reconciled_at": now,
        },
    )
    if ref_alloc.clawback_status != RefundClawbackStatus.REVERSED:
        ref_alloc.clawback_status = RefundClawbackStatus.REVERSED
        ref_alloc.reconciled_at = now
        ref_alloc.save(update_fields=["clawback_status", "reconciled_at"])

    payment.refunded_amount = payment.refunded_amount + refund.amount
    if payment.refunded_amount >= payment.captured_amount:
        payment.status = MarketplacePaymentStatus.REFUNDED
    else:
        payment.status = MarketplacePaymentStatus.PARTIALLY_REFUNDED
    payment.save(update_fields=["refunded_amount", "status", "updated_at"])

    # Compute parent & per-shop payment status cleanly
    shop_ps_map = {}
    for so in children:
        if so.id == refund.shop_order_id:
            shop_ps_map[so.id] = (
                OrderPaymentStatus.REFUNDED
                if alloc.refunded_amount >= alloc.gross_amount
                else OrderPaymentStatus.PARTIALLY_REFUNDED
            )
        else:
            shop_ps_map[so.id] = so.payment_status

    parent_ps = (
        OrderPaymentStatus.REFUNDED
        if payment.refunded_amount >= payment.captured_amount
        else OrderPaymentStatus.PARTIALLY_REFUNDED
    )
    order_services.apply_online_payment_status_locked(
        mkt_order,
        children,
        order_payment_status=parent_ps,
        shop_payment_status_map=shop_ps_map,
    )

    # Proportionally compute fee clawback if commission > 0
    fee_clawback = Decimal("0.00")
    if alloc.platform_fee_amount > Decimal("0.00"):
        fee_paise = (to_paise(refund.amount) * alloc.commission_bps_applied) // 10000
        fee_clawback = min(alloc.platform_fee_amount, paise_to_decimal(fee_paise))
    seller_clawback = refund.amount - fee_clawback

    entries = [
        {
            "shop_id": refund.shop_id,
            "account_code": LedgerAccountCode.SELLER_PAYABLE,
            "direction": LedgerDirection.DEBIT,
            "amount": seller_clawback,
            "currency": refund.currency,
        },
        {
            "shop_id": None,
            "account_code": LedgerAccountCode.PA_ESCROW_CONTROL,
            "direction": LedgerDirection.CREDIT,
            "amount": refund.amount,
            "currency": refund.currency,
        },
    ]
    if fee_clawback > Decimal("0.00"):
        entries.append(
            {
                "shop_id": refund.shop_id,
                "account_code": LedgerAccountCode.PLATFORM_COMMISSION,
                "direction": LedgerDirection.DEBIT,
                "amount": fee_clawback,
                "currency": refund.currency,
            }
        )

    post_balanced_ledger_transaction(
        idempotency_key=f"ledger:refund:{refund.id}",
        reference_type="MARKETPLACE_REFUND",
        reference_id=refund.id,
        description=f"Online refund {refund.refund_number} for {refund.shop_order.order_number}",
        entries=entries,
    )


def request_online_refund(
    actor,
    *,
    marketplace_order_id,
    shop_order_id,
    reason: str,
    amount=None,
    shop_id=None,
    raw_header_key=None,
    body_key=None,
    request=None,
):
    """Request an online refund on a cancelled PAID ShopOrder (either buyer or seller staff+ scoped)."""
    norm_reason = (reason or "").strip()
    if not norm_reason:
        raise ValidationError({"reason": "A refund reason is required."})

    so_meta = ShopOrder.objects.filter(pk=shop_order_id).values(
        "id", "marketplace_order_id", "shop_id", "fulfillment_branch_id", "total_amount"
    ).first()
    if so_meta is None or (marketplace_order_id and str(so_meta["marketplace_order_id"]) != str(marketplace_order_id)):
        raise Http404("Shop order not found.")
    if shop_id is not None and str(so_meta["shop_id"]) != str(shop_id):
        raise Http404("Shop order not found in this shop.")

    mkt_order_id = so_meta["marketplace_order_id"]
    if shop_id is not None:
        _authorize_shop_payment_action(
            request, shop_id, actor, manager_required=False, branch_id=so_meta["fulfillment_branch_id"]
        )
        scope_type = PaymentOperationScope.SHOP
        scope_id = shop_id
    else:
        _authorize_buyer_order_read_only(actor, mkt_order_id)
        scope_type = PaymentOperationScope.BUYER
        scope_id = actor.id

    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_amt_str = inv_services.canonicalize_decimal(amount) if amount is not None else None
    req_hash = _compute_payment_request_hash(
        scope_type,
        scope_id,
        PaymentOperationType.REFUND_REQUEST,
        "request_refund",
        shop_order_id,
        {"reason": norm_reason, "amount": req_amt_str},
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=scope_type,
            scope_id=scope_id,
            op_type=PaymentOperationType.REFUND_REQUEST,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=mkt_order_id)
        children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
        target_so = next(c for c in children if str(c.id) == str(shop_order_id))

        if target_so.payment_method != OrderPaymentMethod.ONLINE_PREPAID:
            raise ValidationError({"refund": "Online refunds apply only to ONLINE_PREPAID orders."})
        returned_cap = None
        if target_so.status not in (ShopOrderStatus.CANCELLED_BY_BUYER, ShopOrderStatus.CANCELLED_BY_SELLER):
            if target_so.status not in (ShopOrderStatus.DELIVERED, ShopOrderStatus.COMPLETED):
                raise inv_services.ConflictError(
                    "Online refund requires the shop order to be cancelled or have a completed return first."
                )
            completed_returns = list(
                ShopOrderReturn.objects.filter(
                    shop_order=target_so,
                    status=ShopOrderReturnStatus.COMPLETED,
                ).prefetch_related("items__shop_order_item")
            )
            if not completed_returns:
                raise inv_services.ConflictError(
                    "Online refund requires the shop order to be cancelled or have a completed return first."
                )
            returned_total = sum(
                (ri.shop_order_item.unit_price * ri.quantity)
                for ret in completed_returns
                for ri in ret.items.all()
            )
            returned_cap = returned_total.quantize(Decimal("0.01"))

        payment = (
            MarketplacePayment.objects.select_for_update()
            .filter(
                marketplace_order=mkt_order,
                status__in=[MarketplacePaymentStatus.CAPTURED, MarketplacePaymentStatus.PARTIALLY_REFUNDED],
            )
            .first()
        )
        if payment is None:
            raise inv_services.ConflictError("No captured online payment exists for this order.")

        alloc = ShopPaymentAllocation.objects.select_for_update().get(
            marketplace_payment=payment, shop_order=target_so
        )

        # Reject if an active non-failed/non-cancelled refund already exists for (shop_order, payment)
        if MarketplaceRefund.objects.filter(
            shop_order=target_so,
            marketplace_payment=payment,
        ).exclude(status__in=[MarketplaceRefundStatus.FAILED, MarketplaceRefundStatus.CANCELLED]).exists():
            raise inv_services.ConflictError("An active refund already exists for this shop order.")

        remaining_shop = alloc.gross_amount - alloc.refunded_amount
        if returned_cap is not None:
            remaining_shop = min(remaining_shop, max(Decimal("0.00"), returned_cap - alloc.refunded_amount))
        remaining_payment = payment.captured_amount - payment.refunded_amount
        refund_amt = Decimal(req_amt_str).quantize(Decimal("0.01")) if req_amt_str is not None else remaining_shop
        if refund_amt <= Decimal("0.00"):
            raise ValidationError({"amount": "Refund amount must be positive."})
        if refund_amt > remaining_shop or refund_amt > remaining_payment:
            raise ValidationError(
                {"amount": f"Refund amount ({refund_amt}) exceeds remaining refundable balance ({min(remaining_shop, remaining_payment)})."}
            )

        refund = MarketplaceRefund.objects.create(
            refund_number=_allocate_sequence_number("RFD"),
            marketplace_payment=payment,
            marketplace_order=mkt_order,
            shop_order=target_so,
            shop=target_so.shop,
            provider=payment.provider,
            amount=refund_amt,
            currency=payment.currency,
            status=MarketplaceRefundStatus.REQUESTED,
            reason=norm_reason,
            requested_by=actor,
        )
        ShopRefundAllocation.objects.create(
            refund=refund,
            shop_allocation=alloc,
            shop=target_so.shop,
            amount=refund_amt,
            clawback_status=RefundClawbackStatus.PENDING,
        )

        payload_out = serialize_refund_dict(refund)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_201_CREATED, response_payload=payload_out
        )
        return payload_out, status.HTTP_201_CREATED


def approve_online_refund(shop_id, refund_id, actor, *, raw_header_key=None, body_key=None, request=None):
    """D5: Mandatory Shop Manager / Owner approval before provider refund initiation."""
    ref_meta = MarketplaceRefund.objects.filter(pk=refund_id, shop_id=shop_id).values(
        "id", "marketplace_order_id", "shop_order__fulfillment_branch_id"
    ).first()
    if ref_meta is None:
        raise Http404("Refund not found in this shop.")

    _authorize_shop_payment_action(
        request,
        shop_id,
        actor,
        manager_required=True,
        branch_id=ref_meta["shop_order__fulfillment_branch_id"],
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.SHOP,
        shop_id,
        PaymentOperationType.REFUND_APPROVE,
        "approve_refund",
        refund_id,
        {},
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.SHOP,
            scope_id=shop_id,
            op_type=PaymentOperationType.REFUND_APPROVE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=ref_meta["marketplace_order_id"])
        list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
        refund = MarketplaceRefund.objects.select_for_update().select_related("shop", "shop_order").get(pk=refund_id)

        if refund.status != MarketplaceRefundStatus.REQUESTED:
            raise inv_services.ConflictError(f"Only REQUESTED refunds can be approved (currently '{refund.status}').")

        refund.status = MarketplaceRefundStatus.APPROVED
        refund.approved_by = actor
        refund.approved_at = timezone.now()
        refund.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])

        payload_out = serialize_refund_dict(refund)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def execute_approved_refund(
    shop_id,
    refund_id,
    actor,
    *,
    simulate_async: bool = False,
    simulate_fail: bool = False,
    raw_header_key=None,
    body_key=None,
    request=None,
):
    """D5 + No-Lock-Over-HTTP: Shop Manager executes an APPROVED refund through the PA adapter."""
    ref_meta = MarketplaceRefund.objects.filter(pk=refund_id, shop_id=shop_id).values(
        "id",
        "marketplace_order_id",
        "marketplace_payment_id",
        "provider",
        "amount",
        "shop_order__fulfillment_branch_id",
    ).first()
    if ref_meta is None:
        raise Http404("Refund not found in this shop.")

    _authorize_shop_payment_action(
        request,
        shop_id,
        actor,
        manager_required=True,
        branch_id=ref_meta["shop_order__fulfillment_branch_id"],
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.SHOP,
        shop_id,
        PaymentOperationType.REFUND_EXECUTE,
        "execute_refund",
        refund_id,
        {"simulate_async": bool(simulate_async), "simulate_fail": bool(simulate_fail)},
    )

    early_replay = _lookup_existing_payment_operation(PaymentOperationScope.SHOP, shop_id, key, req_hash)
    if early_replay is not None:
        return early_replay

    # Step 1 (Short TX, NO HTTP): Validate APPROVED -> move to INITIATED cleanly
    with transaction.atomic():
        claim_check = PaymentOperation.objects.select_for_update().filter(
            scope_type=PaymentOperationScope.SHOP, scope_id=shop_id, idempotency_key=key
        ).first()
        if claim_check is not None:
            if not claim_check.is_finalized:
                raise PaymentIntegrityError("Concurrent refund execution pending.")
            if claim_check.request_hash == req_hash:
                return claim_check.response_payload, claim_check.response_status
            raise inv_services.ConflictError("Idempotency key conflict.")

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=ref_meta["marketplace_order_id"])
        list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
        payment = MarketplacePayment.objects.select_for_update().get(pk=ref_meta["marketplace_payment_id"])
        refund = MarketplaceRefund.objects.select_for_update().get(pk=refund_id)

        if refund.status != MarketplaceRefundStatus.APPROVED:
            raise inv_services.ConflictError(
                f"Refund must be APPROVED by an authorized shop manager before execution (currently '{refund.status}')."
            )
        refund.status = MarketplaceRefundStatus.INITIATED
        refund.executed_by = actor
        refund.initiated_at = timezone.now()
        refund.save(update_fields=["status", "executed_by", "initiated_at", "updated_at"])

        amount_paise = to_paise(refund.amount)
        prov_pay_id = payment.provider_payment_id
        provider_name = refund.provider
        provider_idem_key = f"rfd:{refund.id}"

    # Step 2 (Zero DB locks held during PA HTTP!)
    adapter = get_payment_provider(provider_name)
    try:
        prov_res = adapter.initiate_refund(
            provider_payment_id=prov_pay_id,
            amount_paise=amount_paise,
            idempotency_key=provider_idem_key,
            notes={"simulate_async": simulate_async, "simulate_fail": simulate_fail},
        )
    except NotImplementedError as exc:
        with transaction.atomic():
            MarketplaceRefund.objects.filter(pk=refund_id, status=MarketplaceRefundStatus.INITIATED).update(
                status=MarketplaceRefundStatus.APPROVED,
                executed_by=None,
                initiated_at=None,
            )
        raise ValidationError({"provider": str(exc)})
    except Exception:
        with transaction.atomic():
            MarketplaceRefund.objects.filter(pk=refund_id, status=MarketplaceRefundStatus.INITIATED).update(
                status=MarketplaceRefundStatus.APPROVED,
                executed_by=None,
                initiated_at=None,
            )
        raise

    # Step 3 (Reconcile TX): Lock Parent -> Children -> Payment -> Refund -> finalize claim
    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.SHOP,
            scope_id=shop_id,
            op_type=PaymentOperationType.REFUND_EXECUTE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=ref_meta["marketplace_order_id"])
        children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
        payment = MarketplacePayment.objects.select_for_update().get(pk=ref_meta["marketplace_payment_id"])
        refund = MarketplaceRefund.objects.select_for_update().select_related("shop", "shop_order").get(pk=refund_id)

        if prov_res.status == "PROCESSED":
            _reconcile_refund_processed_locked(
                mkt_order=mkt_order,
                children=children,
                payment=payment,
                refund=refund,
                provider_refund_id=prov_res.provider_refund_id,
            )
        elif prov_res.status == "FAILED":
            refund.provider_refund_id = prov_res.provider_refund_id
            refund.status = MarketplaceRefundStatus.FAILED
            refund.failure_reason = "Provider declined or failed refund execution."
            refund.save(update_fields=["provider_refund_id", "status", "failure_reason", "updated_at"])
        else:
            refund.provider_refund_id = prov_res.provider_refund_id
            refund.save(update_fields=["provider_refund_id", "updated_at"])

        payload_out = serialize_refund_dict(refund)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


# =============================================================================
# WEBHOOK HANDLER (SIGNED + IDEMPOTENT + OUT-OF-ORDER SAFE)
# =============================================================================


def process_provider_webhook(provider_name: str, *, raw_body: bytes, headers: dict):
    try:
        adapter = get_payment_provider(provider_name)
    except ValueError:
        raise Http404("Unknown payment provider.")

    # Mandatory signature verification BEFORE mutating any state or touching database orders
    if not adapter.verify_webhook_signature(raw_body=raw_body, headers=headers):
        raise PermissionDenied("Invalid or missing webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise ValidationError({"webhook": "Invalid JSON webhook payload."}) from exc

    payload_sha = hashlib.sha256(raw_body).hexdigest()
    event_id = str(payload.get("event_id") or payload.get("id") or f"hash:{payload_sha}")
    event_type = str(payload.get("event") or payload.get("event_type") or "").strip()
    if not event_type:
        raise ValidationError({"webhook": "Missing event type in webhook payload."})

    # Insert WebhookEvent via savepoint so duplicate event_ids return 200 duplicate_ignored
    with transaction.atomic():
        try:
            with transaction.atomic():
                ev = WebhookEvent.objects.create(
                    provider=provider_name,
                    provider_event_id=event_id,
                    event_type=event_type,
                    signature_verified=True,
                    payload_sha256=payload_sha,
                    raw_payload=payload,
                    processing_status=WebhookProcessingStatus.RECEIVED,
                )
        except IntegrityError:
            existing_ev = WebhookEvent.objects.get(provider=provider_name, provider_event_id=event_id)
            if existing_ev.payload_sha256 != payload_sha:
                raise inv_services.ConflictError("Duplicate webhook event_id with mismatched payload digest.")
            return {"status": "duplicate_ignored", "event_id": event_id, "event_type": event_type}, status.HTTP_200_OK

        data = payload.get("payload") or payload

        if event_type in ("payment.captured", "payment.failed"):
            prov_order_id = str(data.get("provider_order_id") or "")
            prov_payment_id = str(data.get("provider_payment_id") or "")
            pay_meta = (
                MarketplacePayment.objects.filter(provider=provider_name, provider_order_id=prov_order_id)
                .values("id", "marketplace_order_id")
                .first()
            )
            if pay_meta is None:
                ev.processing_status = WebhookProcessingStatus.FAILED
                ev.error_detail = f"Unknown provider_order_id '{prov_order_id}'."
                ev.processed_at = timezone.now()
                ev.save(update_fields=["processing_status", "error_detail", "processed_at"])
                return {"status": "unmatched_order", "event_id": event_id}, status.HTTP_200_OK

            # Strict Global Lock Order: MarketplaceOrder -> ShopOrders asc -> MarketplacePayment
            mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=pay_meta["marketplace_order_id"])
            children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).select_related("shop").order_by("id"))
            payment = MarketplacePayment.objects.select_for_update().get(pk=pay_meta["id"])

            if event_type == "payment.captured":
                wh_paise = data.get("amount_paise")
                wh_currency = data.get("currency")
                if wh_paise is not None and int(wh_paise) != to_paise(payment.amount):
                    raise PaymentIntegrityError("Webhook amount_paise does not match payment amount.")
                if wh_currency is not None and str(wh_currency).upper() != str(payment.currency).upper():
                    raise PaymentIntegrityError("Webhook currency does not match payment currency.")
                _reconcile_payment_captured_locked(
                    mkt_order=mkt_order,
                    children=children,
                    payment=payment,
                    provider_order_id=prov_order_id,
                    provider_payment_id=prov_payment_id,
                    verified_via=PaymentVerificationSource.WEBHOOK,
                )
            else:
                # Out-of-order monotonic protection: payment.failed NEVER regresses CAPTURED/REFUNDED payment
                if payment.status in (
                    MarketplacePaymentStatus.CAPTURED,
                    MarketplacePaymentStatus.PARTIALLY_REFUNDED,
                    MarketplacePaymentStatus.REFUNDED,
                ):
                    ev.processing_status = WebhookProcessingStatus.IGNORED_DUPLICATE
                    ev.error_detail = "Out-of-order payment.failed ignored because payment is already CAPTURED."
                    ev.processed_at = timezone.now()
                    ev.save(update_fields=["processing_status", "error_detail", "processed_at"])
                    return {"status": "ignored_out_of_order", "event_id": event_id}, status.HTTP_200_OK

                payment.provider_payment_id = prov_payment_id or payment.provider_payment_id
                payment.status = MarketplacePaymentStatus.FAILED
                payment.failure_reason = str(data.get("reason") or "Webhook reported payment failure.")[:255]
                payment.save(update_fields=["provider_payment_id", "status", "failure_reason", "updated_at"])
                PaymentAttempt.objects.filter(
                    marketplace_payment=payment, provider_order_id=prov_order_id
                ).update(status=PaymentAttemptStatus.FAILED, failure_reason=payment.failure_reason)
                order_services.apply_online_payment_status_locked(
                    mkt_order, children, order_payment_status=OrderPaymentStatus.FAILED
                )

        elif event_type in ("refund.processed", "refund.failed"):
            prov_refund_id = str(data.get("provider_refund_id") or "")
            prov_payment_id = str(data.get("provider_payment_id") or "")
            ref_meta = (
                MarketplaceRefund.objects.filter(provider=provider_name, provider_refund_id=prov_refund_id)
                .values("id", "marketplace_order_id", "marketplace_payment_id")
                .first()
            )
            if ref_meta is None:
                ev.processing_status = WebhookProcessingStatus.FAILED
                ev.error_detail = f"Unknown provider_refund_id '{prov_refund_id}'."
                ev.processed_at = timezone.now()
                ev.save(update_fields=["processing_status", "error_detail", "processed_at"])
                return {"status": "unmatched_refund", "event_id": event_id}, status.HTTP_200_OK

            mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=ref_meta["marketplace_order_id"])
            children = list(ShopOrder.objects.select_for_update().filter(marketplace_order=mkt_order).order_by("id"))
            payment = MarketplacePayment.objects.select_for_update().get(pk=ref_meta["marketplace_payment_id"])
            refund = MarketplaceRefund.objects.select_for_update().select_related("shop", "shop_order").get(pk=ref_meta["id"])

            # Out-of-order protection: if payment wasn't captured yet on webhook stream when refund.processed arrives,
            # reject/mark error cleanly rather than corrupting payment state; or handle monotonic refund failure
            if event_type == "refund.processed":
                wh_paise = data.get("amount_paise")
                wh_currency = data.get("currency")
                if wh_paise is not None and int(wh_paise) != to_paise(refund.amount):
                    raise PaymentIntegrityError("Webhook refund amount_paise does not match refund amount.")
                if wh_currency is not None and str(wh_currency).upper() != str(refund.currency).upper():
                    raise PaymentIntegrityError("Webhook refund currency does not match refund currency.")
                if payment.status not in (
                    MarketplacePaymentStatus.CAPTURED,
                    MarketplacePaymentStatus.PARTIALLY_REFUNDED,
                    MarketplacePaymentStatus.REFUNDED,
                ):
                    if prov_payment_id:
                        _reconcile_payment_captured_locked(
                            mkt_order=mkt_order,
                            children=children,
                            payment=payment,
                            provider_order_id=payment.provider_order_id,
                            provider_payment_id=prov_payment_id,
                            verified_via=PaymentVerificationSource.WEBHOOK,
                        )
                    else:
                        raise PaymentIntegrityError("Cannot process refund webhook before payment capture.")
                _reconcile_refund_processed_locked(
                    mkt_order=mkt_order,
                    children=children,
                    payment=payment,
                    refund=refund,
                    provider_refund_id=prov_refund_id,
                )
            else:
                if refund.status == MarketplaceRefundStatus.PROCESSED:
                    ev.processing_status = WebhookProcessingStatus.IGNORED_DUPLICATE
                    ev.error_detail = "Out-of-order refund.failed ignored because refund is already PROCESSED."
                    ev.processed_at = timezone.now()
                    ev.save(update_fields=["processing_status", "error_detail", "processed_at"])
                    return {"status": "ignored_out_of_order", "event_id": event_id}, status.HTTP_200_OK
                refund.status = MarketplaceRefundStatus.FAILED
                refund.failure_reason = str(data.get("reason") or "Webhook reported refund failure.")[:255]
                refund.save(update_fields=["status", "failure_reason", "updated_at"])

        ev.processing_status = WebhookProcessingStatus.PROCESSED
        ev.processed_at = timezone.now()
        ev.save(update_fields=["processing_status", "processed_at"])
        return {"status": "processed", "event_id": event_id, "event_type": event_type}, status.HTTP_200_OK


# =============================================================================
# SELLER ONBOARDING, SETTLEMENT GENERATION & LEDGER QUERIES (SHOP-ISOLATED)
# =============================================================================


def update_seller_merchant_profile(shop_id, actor, validated_data: dict, *, raw_header_key=None, request=None):
    _authorize_shop_payment_action(request, shop_id, actor, manager_required=True)
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    provider = validated_data.get("provider", PaymentProviderType.SANDBOX_MOCK)
    provider_account_id = (validated_data.get("provider_account_id") or "").strip()
    kyc_status = validated_data.get("kyc_status", SellerKYCStatus.NOT_STARTED)
    bank_last4 = (validated_data.get("bank_account_last4") or "").strip()
    settlements_enabled = bool(validated_data.get("settlements_enabled", False))

    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.SHOP,
        shop_id,
        PaymentOperationType.ONBOARDING_UPDATE,
        "update_merchant_profile",
        shop_id,
        {
            "provider": provider,
            "provider_account_id": provider_account_id,
            "kyc_status": kyc_status,
            "bank_account_last4": bank_last4,
            "settlements_enabled": settlements_enabled,
        },
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.SHOP,
            scope_id=shop_id,
            op_type=PaymentOperationType.ONBOARDING_UPDATE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        shop = Shop.objects.select_for_update().get(pk=shop_id)
        if settlements_enabled and kyc_status != SellerKYCStatus.ACTIVE:
            raise ValidationError({"settlements_enabled": "KYC status must be ACTIVE to enable settlements."})
        if kyc_status == SellerKYCStatus.ACTIVE and not provider_account_id:
            raise ValidationError({"provider_account_id": "Provider linked-account ID is required for ACTIVE KYC."})

        profile, _ = SellerMerchantProfile.objects.select_for_update().get_or_create(shop=shop)
        if profile.kyc_status == SellerKYCStatus.SUSPENDED:
            raise inv_services.ConflictError(
                "Merchant KYC profile is suspended and requires Platform Governance review before updates."
            )
        profile.provider = provider
        profile.provider_account_id = provider_account_id
        profile.kyc_status = kyc_status
        profile.bank_account_last4 = bank_last4
        profile.settlements_enabled = settlements_enabled
        profile.updated_by = actor
        profile.save()

        payload_out = serialize_merchant_profile_dict(shop, profile)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_200_OK, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def create_and_settle_sandbox_batch(shop_id, actor, validated_data: dict, *, raw_header_key=None, request=None):
    """
    Reconcile eligible ALLOCATED ShopPaymentAllocations into a SellerSettlement batch
    (strictly isolated to `shop_id`, prevents duplicate settlement via OneToOne SellerSettlementItem).
    """
    _authorize_shop_payment_action(request, shop_id, actor, manager_required=True)
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    utr_ref = (validated_data.get("utr_reference") or "").strip()
    mark_settled = bool(validated_data.get("mark_settled", True))

    req_hash = _compute_payment_request_hash(
        PaymentOperationScope.SHOP,
        shop_id,
        PaymentOperationType.SETTLEMENT_CREATE,
        "create_settlement",
        shop_id,
        {"utr_reference": utr_ref, "mark_settled": mark_settled},
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_payment_operation(
            scope_type=PaymentOperationScope.SHOP,
            scope_id=shop_id,
            op_type=PaymentOperationType.SETTLEMENT_CREATE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        shop = Shop.objects.select_for_update().get(pk=shop_id)
        if SellerMerchantProfile.objects.filter(shop=shop, kyc_status=SellerKYCStatus.SUSPENDED).exists():
            raise inv_services.ConflictError(
                "Cannot settle payouts while shop merchant KYC profile is suspended."
            )
        settled_alloc_ids = SellerSettlementItem.objects.values("shop_allocation_id")
        allocs = list(
            ShopPaymentAllocation.objects.select_for_update()
            .filter(
                shop=shop,
                status__in=[ShopAllocationStatus.ALLOCATED, ShopAllocationStatus.PARTIALLY_REVERSED],
            )
            .exclude(id__in=settled_alloc_ids)
            .select_related("shop_order", "marketplace_payment")
            .order_by("created_at", "id")
        )
        if not allocs:
            raise inv_services.ConflictError("No unsettled ALLOCATED payment allocations available for this shop.")

        gross_total = Decimal("0.00")
        fee_total = Decimal("0.00")
        refund_offset_total = Decimal("0.00")
        for al in allocs:
            gross_total += al.gross_amount
            fee_total += al.platform_fee_amount
            refund_offset_total += al.refunded_amount

        net_total = gross_total - fee_total - refund_offset_total
        if net_total < Decimal("0.00"):
            raise PaymentIntegrityError("Net settlement payout cannot be negative.")

        now = timezone.now()
        stl_num = _allocate_sequence_number("STL")
        stl = SellerSettlement.objects.create(
            settlement_number=stl_num,
            shop=shop,
            provider=allocs[0].marketplace_payment.provider,
            provider_settlement_id=f"sbx_stl_{stl_num.lower()}",
            utr_reference=utr_ref or f"UTR{stl_num.replace('-', '')}",
            currency=shop.currency,
            gross_amount=gross_total,
            commission_deducted=fee_total,
            refund_clawback_deducted=refund_offset_total,
            net_payout_amount=net_total,
            status=SellerSettlementStatus.SETTLED if mark_settled else SellerSettlementStatus.INITIATED,
            initiated_by=actor,
            settled_at=now if mark_settled else None,
        )

        for al in allocs:
            SellerSettlementItem.objects.create(
                settlement=stl,
                shop_allocation=al,
                gross_amount=al.gross_amount,
                platform_fee_amount=al.platform_fee_amount,
                refund_offset_amount=al.refunded_amount,
                net_amount=al.gross_amount - al.platform_fee_amount - al.refunded_amount,
            )
            if mark_settled:
                al.status = ShopAllocationStatus.SETTLED
                al.save(update_fields=["status", "updated_at"])

        if mark_settled and net_total > Decimal("0.00"):
            post_balanced_ledger_transaction(
                idempotency_key=f"ledger:settle:{stl.id}",
                reference_type="SELLER_SETTLEMENT",
                reference_id=stl.id,
                description=f"Seller settlement {stl.settlement_number} for {shop.code}",
                entries=[
                    {
                        "shop_id": shop.id,
                        "account_code": LedgerAccountCode.SELLER_PAYABLE,
                        "direction": LedgerDirection.DEBIT,
                        "amount": net_total,
                        "currency": shop.currency,
                    },
                    {
                        "shop_id": shop.id,
                        "account_code": LedgerAccountCode.SELLER_BANK_SETTLED,
                        "direction": LedgerDirection.CREDIT,
                        "amount": net_total,
                        "currency": shop.currency,
                    },
                ],
            )

        payload_out = serialize_settlement_dict(stl)
        PaymentOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True, response_status=status.HTTP_201_CREATED, response_payload=payload_out
        )
        return payload_out, status.HTTP_201_CREATED
