from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.permissions import get_permitted_branch_ids
from apps.inventory.views import InventoryPagination, _parse_uuid_param
from apps.shops.models import Branch
from apps.shops.permissions import get_effective_branch_role
from . import services
from .models import POSSale, POSSaleStatus
from .permissions import (
    CanAccessShopPOS,
    CanCheckoutBranchPOS,
    CanLookupBranchPOS,
    CanOperateShopPOS,
)
from .serializers import (
    POSActionReasonSerializer,
    POSCheckoutSerializer,
    POSDraftCreateSerializer,
    POSDraftUpdateSerializer,
    POSIdempotencySerializer,
    POSPaymentConfirmSerializer,
    POSPaymentCreateSerializer,
    POSPaymentFailSerializer,
    POSSaleSerializer,
)


def _get_scoped_sale_queryset(request):
    permitted = get_permitted_branch_ids(request.shop, request.org_membership, request.shop_membership)
    qs = POSSale.objects.filter(shop=request.shop).select_related(
        "shop", "branch", "customer", "cashier", "completed_by", "cancelled_by"
    ).prefetch_related(
        "items__variant__product",
        "items__serial_links",
        "payments__recorded_by",
        "payments__confirmed_by",
    )
    if permitted is not None:
        qs = qs.filter(branch_id__in=permitted)
    return qs


class POSBranchSerialLookupView(APIView):
    permission_classes = [IsAuthenticated, CanLookupBranchPOS]

    def get(self, request, shop_id, branch_id):
        variant_id = _parse_uuid_param(request.query_params.get("variant_id"), "variant_id")
        rows = services.lookup_branch_serials(
            request.shop,
            request.branch,
            variant_id=variant_id,
            status_filter=request.query_params.get("status", ""),
            search=request.query_params.get("search", ""),
            barcode=request.query_params.get("barcode", ""),
            qr=request.query_params.get("qr", ""),
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(page)


class POSBranchCatalogLookupView(APIView):
    permission_classes = [IsAuthenticated, CanLookupBranchPOS]

    def get(self, request, shop_id, branch_id):
        search = request.query_params.get("search", "")
        barcode = request.query_params.get("barcode", "")
        qr = request.query_params.get("qr", "")
        in_stock_only = (request.query_params.get("in_stock_only") or "").lower() in ("1", "true", "yes")
        rows = services.lookup_branch_catalog(
            request.shop,
            request.branch,
            search=search,
            barcode=barcode,
            qr=qr,
            in_stock_only=in_stock_only,
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response(page)


class POSBranchCheckoutView(APIView):
    permission_classes = [IsAuthenticated, CanCheckoutBranchPOS]

    def post(self, request, shop_id, branch_id):
        serializer = POSCheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.atomic_checkout(
            request.shop.id,
            branch_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSaleListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopPOS()]
        return [IsAuthenticated(), CanOperateShopPOS()]

    def get(self, request, shop_id):
        qs = _get_scoped_sale_queryset(request)

        branch_id = _parse_uuid_param(request.query_params.get("branch_id"), "branch_id")
        if branch_id:
            branch = get_object_or_404(Branch, pk=branch_id, shop=request.shop)
            effective_role, _ = get_effective_branch_role(
                request.org_membership, request.shop_membership, branch
            )
            if not effective_role:
                raise PermissionDenied("You do not have access to this branch's POS sales.")
            qs = qs.filter(branch_id=branch.id)

        status_filter = (request.query_params.get("status") or "").strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)

        pay_status = (request.query_params.get("payment_status") or "").strip().upper()
        if pay_status:
            qs = qs.filter(payment_status=pay_status)

        recon_param = (request.query_params.get("reconciliation_required") or "").strip().lower()
        if recon_param in ("true", "1", "yes"):
            qs = qs.filter(reconciliation_required=True)
        elif recon_param in ("false", "0", "no"):
            qs = qs.filter(reconciliation_required=False)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(sale_number__icontains=search)
                | Q(receipt_number__icontains=search)
                | Q(customer_name__icontains=search)
                | Q(customer_phone__icontains=search)
                | Q(cashier__email__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(POSSaleSerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = POSDraftCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.create_draft_sale(
            request.shop.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSaleDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopPOS()]
        return [IsAuthenticated(), CanOperateShopPOS()]

    def get(self, request, shop_id, sale_id):
        sale = get_object_or_404(_get_scoped_sale_queryset(request), pk=sale_id)
        return Response(services.serialize_sale_dict(sale), status=status.HTTP_200_OK)

    def patch(self, request, shop_id, sale_id):
        serializer = POSDraftUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.update_draft_sale(
            request.shop.id,
            sale_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSaleCancelView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, sale_id):
        serializer = POSActionReasonSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.cancel_draft_sale(
            request.shop.id,
            sale_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSalePaymentCreateView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, sale_id):
        serializer = POSPaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.record_payment(
            request.shop.id,
            sale_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSalePaymentConfirmView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, sale_id, payment_id):
        serializer = POSPaymentConfirmSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.confirm_payment(
            request.shop.id,
            sale_id,
            payment_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSalePaymentFailView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, sale_id, payment_id):
        serializer = POSPaymentFailSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.fail_payment(
            request.shop.id,
            sale_id,
            payment_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSaleCompleteView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, sale_id):
        serializer = POSIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.complete_sale(
            request.shop.id,
            sale_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSSaleReceiptView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopPOS]

    def get(self, request, shop_id, sale_id):
        sale = get_object_or_404(_get_scoped_sale_queryset(request), pk=sale_id)
        if sale.status != POSSaleStatus.COMPLETED:
            raise ValidationError(
                {"status": f"Receipt is only available for COMPLETED sales (current: '{sale.status}')."}
            )
        return Response(services.serialize_receipt_dict(sale), status=status.HTTP_200_OK)
