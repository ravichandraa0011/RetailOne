import hashlib
import uuid

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination
from apps.orders.models import MarketplaceOrder
from apps.orders.permissions import get_seller_permitted_branch_ids
from apps.shops.models import Shop
from apps.shops.permissions import CanAccessShop, resolve_shop_access

from . import services
from .models import (
    LedgerEntry,
    MarketplacePayment,
    MarketplacePaymentStatus,
    MarketplaceRefund,
    PaymentProviderType,
    SellerMerchantProfile,
    SellerSettlement,
    ShopPaymentAllocation,
)
from .permissions import CanManageShopPayments, CanReadShopPayments
from .providers.sandbox import SandboxMockProvider
from .serializers import (
    PaymentCancelSerializer,
    PaymentInitiateSerializer,
    PaymentVerifySerializer,
    RefundApproveSerializer,
    RefundExecuteSerializer,
    RefundRequestSerializer,
    SandboxSimulateSerializer,
    SellerMerchantProfileUpdateSerializer,
    SettlementCreateSerializer,
)


def _serialize_allocation_dict(al: ShopPaymentAllocation) -> dict:
    return {
        "id": str(al.id),
        "shop_id": str(al.shop_id),
        "shop_name": al.shop.name,
        "marketplace_payment_id": str(al.marketplace_payment_id),
        "payment_number": al.marketplace_payment.payment_number,
        "provider": al.marketplace_payment.provider,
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
        "created_at": al.created_at.isoformat(),
    }


def _serialize_ledger_entry_dict(entry: LedgerEntry) -> dict:
    return {
        "id": str(entry.id),
        "transaction_id": str(entry.transaction_id),
        "reference_type": entry.transaction.reference_type,
        "reference_id": str(entry.transaction.reference_id),
        "description": entry.transaction.description,
        "shop_id": str(entry.shop_id) if entry.shop_id else None,
        "account_code": entry.account_code,
        "direction": entry.direction,
        "amount": str(entry.amount),
        "currency": entry.currency,
        "created_at": entry.created_at.isoformat(),
    }


# =============================================================================
# BUYER PAYMENT & REFUND REQUEST VIEWS
# =============================================================================


class BuyerOrderPaymentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        mkt_order = get_object_or_404(MarketplaceOrder, pk=order_id)
        if mkt_order.buyer_id != request.user.id:
            raise PermissionDenied("You do not have permission to access this order.")
        payment = (
            MarketplacePayment.objects.filter(marketplace_order=mkt_order)
            .select_related("marketplace_order")
            .order_by("-created_at")
            .first()
        )
        refunds = list(
            MarketplaceRefund.objects.filter(marketplace_order=mkt_order)
            .select_related("shop", "shop_order", "requested_by", "approved_by", "executed_by")
            .order_by("-created_at")
        )
        return Response(
            {
                "marketplace_order_id": str(mkt_order.id),
                "order_number": mkt_order.order_number,
                "payment_method_summary": mkt_order.payment_method_summary,
                "payment_status": mkt_order.payment_status,
                "payment": services.serialize_payment_dict(payment) if payment else None,
                "refunds": [services.serialize_refund_dict(r) for r in refunds],
            },
            status=status.HTTP_200_OK,
        )


class BuyerPaymentInitiateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        serializer = PaymentInitiateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.initiate_or_retry_payment(
            request.user,
            order_id,
            provider_name=serializer.validated_data.get("provider", PaymentProviderType.SANDBOX_MOCK),
            retry=False,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload, status=code)


class BuyerPaymentRetryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        serializer = PaymentInitiateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.initiate_or_retry_payment(
            request.user,
            order_id,
            provider_name=serializer.validated_data.get("provider", PaymentProviderType.SANDBOX_MOCK),
            retry=True,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload, status=code)


class BuyerPaymentVerifyView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        serializer = PaymentVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.verify_online_payment(
            request.user,
            order_id,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload, status=code)


class BuyerPaymentCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        serializer = PaymentCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.cancel_unpaid_online_payment(
            request.user,
            order_id,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload, status=code)


class BuyerSandboxSimulateView(APIView):
    """
    SANDBOX_MOCK-only interactive simulator for UI verification without exposing signing secrets to JS.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        if not (settings.DEBUG or bool(getattr(settings, "ALLOW_SANDBOX_PAYMENT_SIMULATION", False))):
            raise Http404("Sandbox simulator is disabled.")

        serializer = SandboxSimulateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        mkt_order = get_object_or_404(MarketplaceOrder, pk=order_id)
        if mkt_order.buyer_id != request.user.id:
            raise PermissionDenied("You do not have permission to access this order.")

        payment = (
            MarketplacePayment.objects.filter(marketplace_order=mkt_order)
            .exclude(status__in=[MarketplacePaymentStatus.CANCELLED])
            .order_by("-created_at")
            .first()
        )
        if payment is None or not payment.provider_order_id:
            raise ValidationError({"payment": "Initiate a payment session before simulating completion."})
        if payment.provider != PaymentProviderType.SANDBOX_MOCK:
            raise ValidationError({"provider": "Sandbox simulation is restricted to SANDBOX_MOCK payments."})

        outcome = serializer.validated_data["outcome"]
        custom_pay_id = (serializer.validated_data.get("provider_payment_id") or "").strip()
        if not custom_pay_id:
            digest = hashlib.sha256(f"{payment.provider_order_id}:{uuid.uuid4()}".encode("utf-8")).hexdigest()[:14]
            custom_pay_id = f"sbx_fail_{digest}" if outcome == "FAILED" else f"sbx_pay_{digest}"

        signature = SandboxMockProvider.build_callback_signature(payment.provider_order_id, custom_pay_id)
        verify_data = {
            "provider_order_id": payment.provider_order_id,
            "provider_payment_id": custom_pay_id,
            "provider_signature": signature,
        }
        if serializer.validated_data.get("idempotency_key"):
            verify_data["idempotency_key"] = serializer.validated_data["idempotency_key"]

        payload, code = services.verify_online_payment(
            request.user,
            order_id,
            verify_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload, status=code)


class BuyerOrderRefundListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        mkt_order = get_object_or_404(MarketplaceOrder, pk=order_id)
        if mkt_order.buyer_id != request.user.id:
            raise PermissionDenied("You do not have permission to access this order.")
        refunds = (
            MarketplaceRefund.objects.filter(marketplace_order=mkt_order)
            .select_related("shop", "shop_order", "requested_by", "approved_by", "executed_by")
            .order_by("-created_at", "-id")
        )
        return Response([services.serialize_refund_dict(r) for r in refunds], status=status.HTTP_200_OK)

    def post(self, request, order_id):
        serializer = RefundRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.request_online_refund(
            request.user,
            marketplace_order_id=order_id,
            shop_order_id=serializer.validated_data["shop_order_id"],
            reason=serializer.validated_data["reason"],
            amount=serializer.validated_data.get("amount"),
            shop_id=None,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


# =============================================================================
# WEBHOOK HANDLER (SIGNED + RAW BYTES + IDEMPOTENT)
# =============================================================================


class PaymentWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, provider):
        # Capture exact raw HTTP body bytes before any DRF request.data access
        raw_body = request._request.body
        payload, code = services.process_provider_webhook(
            str(provider).strip().upper(),
            raw_body=raw_body,
            headers=dict(request.headers),
        )
        return Response(payload, status=code)


# =============================================================================
# SELLER ONBOARDING, ALLOCATIONS, REFUNDS, SETTLEMENTS & LEDGER (SHOP-ISOLATED)
# =============================================================================


class SellerMerchantProfileView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanReadShopPayments()]
        return [CanManageShopPayments()]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, _ = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        profile = SellerMerchantProfile.objects.filter(shop=shop).first()
        return Response(services.serialize_merchant_profile_dict(shop, profile), status=status.HTTP_200_OK)

    def patch(self, request, shop_id):
        serializer = SellerMerchantProfileUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.update_seller_merchant_profile(
            shop_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)

    def put(self, request, shop_id):
        return self.patch(request, shop_id)


class SellerPaymentAllocationListView(APIView):
    permission_classes = [CanReadShopPayments]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        permitted_branches = get_seller_permitted_branch_ids(shop, org_mem, shop_mem)
        qs = (
            ShopPaymentAllocation.objects.filter(
                shop=shop,
                shop_order__fulfillment_branch_id__in=permitted_branches,
            )
            .select_related("shop", "shop_order", "marketplace_payment")
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([_serialize_allocation_dict(al) for al in page])


class SellerRefundListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanReadShopPayments()]
        return [CanAccessShop()]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        permitted_branches = get_seller_permitted_branch_ids(shop, org_mem, shop_mem)
        qs = (
            MarketplaceRefund.objects.filter(
                shop=shop,
                shop_order__fulfillment_branch_id__in=permitted_branches,
            )
            .select_related("shop", "shop_order", "requested_by", "approved_by", "executed_by")
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_refund_dict(r) for r in page])

    def post(self, request, shop_id):
        serializer = RefundRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.request_online_refund(
            request.user,
            marketplace_order_id=None,
            shop_order_id=serializer.validated_data["shop_order_id"],
            reason=serializer.validated_data["reason"],
            amount=serializer.validated_data.get("amount"),
            shop_id=shop_id,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerRefundApproveView(APIView):
    permission_classes = [CanAccessShop]

    def post(self, request, shop_id, refund_id):
        serializer = RefundApproveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.approve_online_refund(
            shop_id,
            refund_id,
            request.user,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerRefundExecuteView(APIView):
    permission_classes = [CanAccessShop]

    def post(self, request, shop_id, refund_id):
        serializer = RefundExecuteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.execute_approved_refund(
            shop_id,
            refund_id,
            request.user,
            simulate_async=serializer.validated_data.get("simulate_async", False),
            simulate_fail=serializer.validated_data.get("simulate_fail", False),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerSettlementListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanReadShopPayments()]
        return [CanManageShopPayments()]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, _ = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        qs = (
            SellerSettlement.objects.filter(shop=shop)
            .select_related("shop")
            .prefetch_related("items__shop_allocation__shop_order")
            .order_by("-created_at", "-id")
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_settlement_dict(s) for s in page])

    def post(self, request, shop_id):
        serializer = SettlementCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.create_and_settle_sandbox_batch(
            shop_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerLedgerEntryListView(APIView):
    permission_classes = [CanReadShopPayments]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, _ = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        qs = (
            LedgerEntry.objects.filter(shop_id=shop.id)
            .select_related("transaction")
            .order_by("-created_at", "-id")
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([_serialize_ledger_entry_dict(e) for e in page])
