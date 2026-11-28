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

from . import return_services
from .models import POSReturn, POSReturnStatus, POSSale
from .permissions import CanAccessShopPOS, CanOperateShopPOS
from .serializers import (
    POSIdempotencySerializer,
    POSRefundExternalSerializer,
    POSRefundFailSerializer,
    POSRefundRequestSerializer,
    POSReturnCancelSerializer,
    POSReturnDraftCreateSerializer,
    POSReturnDraftUpdateSerializer,
    POSReturnInspectSerializer,
    POSReturnSerializer,
)
from .views import _get_scoped_sale_queryset


def _get_scoped_return_queryset(request):
    permitted = get_permitted_branch_ids(request.shop, request.org_membership, request.shop_membership)
    qs = (
        POSReturn.objects.filter(shop=request.shop)
        .select_related(
            "shop",
            "original_sale",
            "sale_branch",
            "return_branch",
            "customer",
            "created_by",
            "inspected_by",
            "approved_by",
            "completed_by",
            "cancelled_by",
        )
        .prefetch_related(
            "items__variant__product",
            "items__inspection_details",
            "items__serial_links",
            "refunds__original_payment",
            "refunds__requested_by",
            "refunds__approved_by",
            "refunds__recorded_by",
            "refunds__confirmed_by",
            "inspection_logs__return_item",
            "inspection_logs__inspected_by",
        )
    )
    if permitted is not None:
        qs = qs.filter(return_branch_id__in=permitted)
    return qs


def _resolve_return_branch_id(request, return_id):
    pos_return = get_object_or_404(
        POSReturn.objects.filter(shop=request.shop).only("id", "return_branch_id"),
        pk=return_id,
    )
    return pos_return.return_branch_id


class POSSaleReturnEligibilityView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopPOS]

    def get(self, request, shop_id, sale_id):
        sale = get_object_or_404(_get_scoped_sale_queryset(request), pk=sale_id)
        raw_branch_id = (request.query_params.get("branch_id") or "").strip()
        if raw_branch_id:
            branch_id = _parse_uuid_param(raw_branch_id, "branch_id")
            branch = get_object_or_404(Branch, pk=branch_id, shop=request.shop)
            effective_role, _ = get_effective_branch_role(
                request.org_membership, request.shop_membership, branch
            )
            if not effective_role:
                raise PermissionDenied("You do not have access to this branch's POS returns.")
        else:
            branch = sale.branch
        payload_out = return_services.get_sale_return_eligibility(request.shop, branch, sale)
        return Response(payload_out, status=status.HTTP_200_OK)


class POSReturnListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopPOS()]
        return [IsAuthenticated(), CanOperateShopPOS()]

    def get(self, request, shop_id):
        qs = _get_scoped_return_queryset(request)

        raw_branch_id = (request.query_params.get("branch_id") or "").strip()
        if raw_branch_id:
            branch_id = _parse_uuid_param(raw_branch_id, "branch_id")
            branch = get_object_or_404(Branch, pk=branch_id, shop=request.shop)
            effective_role, _ = get_effective_branch_role(
                request.org_membership, request.shop_membership, branch
            )
            if not effective_role:
                raise PermissionDenied("You do not have access to this branch's POS returns.")
            qs = qs.filter(return_branch_id=branch.id)

        raw_orig_sale_id = (request.query_params.get("original_sale_id") or "").strip()
        if raw_orig_sale_id:
            orig_sale_id = _parse_uuid_param(raw_orig_sale_id, "original_sale_id")
            qs = qs.filter(original_sale_id=orig_sale_id)

        status_filter = (request.query_params.get("status") or "").strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)

        refund_status = (request.query_params.get("refund_status") or "").strip().upper()
        if refund_status:
            qs = qs.filter(refund_status=refund_status)

        recon_param = (request.query_params.get("reconciliation_required") or "").strip().lower()
        if recon_param in ("true", "1", "yes"):
            qs = qs.filter(reconciliation_required=True)
        elif recon_param in ("false", "0", "no"):
            qs = qs.filter(reconciliation_required=False)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(return_number__icontains=search)
                | Q(return_receipt_number__icontains=search)
                | Q(original_sale__sale_number__icontains=search)
                | Q(customer_name__icontains=search)
                | Q(customer_phone__icontains=search)
                | Q(created_by__email__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(POSReturnSerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = POSReturnDraftCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = return_services.create_draft_return(
            request.shop.id,
            serializer.validated_data["branch_id"],
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopPOS()]
        return [IsAuthenticated(), CanOperateShopPOS()]

    def get(self, request, shop_id, return_id):
        pos_return = get_object_or_404(_get_scoped_return_queryset(request), pk=return_id)
        return Response(return_services.serialize_return_dict(pos_return), status=status.HTTP_200_OK)

    def patch(self, request, shop_id, return_id):
        serializer = POSReturnDraftUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch_id = serializer.validated_data.get("branch_id") or _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.update_draft_return(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnCancelView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id):
        serializer = POSReturnCancelSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.cancel_return(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnInspectView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id):
        serializer = POSReturnInspectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.inspect_return(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnApproveView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id):
        serializer = POSIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.approve_return(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundRequestView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id):
        serializer = POSRefundRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.request_refund(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundApproveView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id, refund_id):
        serializer = POSIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.approve_refund(
            request.shop.id,
            branch_id,
            return_id,
            refund_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundRecordManualView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id, refund_id):
        serializer = POSRefundExternalSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.record_manual_refund(
            request.shop.id,
            branch_id,
            return_id,
            refund_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundConfirmExternalView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id, refund_id):
        serializer = POSRefundExternalSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.confirm_external_refund(
            request.shop.id,
            branch_id,
            return_id,
            refund_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundFailView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id, refund_id):
        serializer = POSRefundFailSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.fail_refund(
            request.shop.id,
            branch_id,
            return_id,
            refund_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSRefundCancelView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id, refund_id):
        serializer = POSRefundExternalSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.cancel_refund(
            request.shop.id,
            branch_id,
            return_id,
            refund_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnCompleteView(APIView):
    permission_classes = [IsAuthenticated, CanOperateShopPOS]

    def post(self, request, shop_id, return_id):
        serializer = POSIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        branch_id = _resolve_return_branch_id(request, return_id)
        payload_out, code = return_services.complete_return(
            request.shop.id,
            branch_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class POSReturnReceiptView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopPOS]

    def get(self, request, shop_id, return_id):
        pos_return = get_object_or_404(_get_scoped_return_queryset(request), pk=return_id)
        if pos_return.status != POSReturnStatus.COMPLETED:
            raise ValidationError(
                {
                    "status": (
                        f"Return receipt is only available for COMPLETED returns (current: '{pos_return.status}')."
                    )
                }
            )
        return Response(return_services.serialize_return_receipt_dict(pos_return), status=status.HTTP_200_OK)
