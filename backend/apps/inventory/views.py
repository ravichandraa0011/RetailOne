import uuid
from django.db.models import F, IntegerField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_date
from rest_framework import permissions, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.catalog.models import ProductStatus, ProductVariant
from apps.shops.models import Branch
from . import services
from .models import (
    BranchInventory,
    BranchTransfer,
    BranchTransferItem,
    StockMovement,
    TransferStatus,
)
from .permissions import (
    CanAccessBranchInventory,
    CanAccessShopInventory,
    CanManageBranchInventory,
    CanManageTransfers,
    CanRecoverTransfers,
    CanReverseMovement,
    get_permitted_branch_ids,
)
from .serializers import (
    BranchSerialDamageSerializer,
    BranchSerialRegisterSerializer,
    BranchSerialRestockSerializer,
    BranchSerialSelectionSerializer,
    BranchTransferCreateSerializer,
    BranchTransferSerializer,
    BranchTransferUpdateSerializer,
    MovementReversalSerializer,
    StockAdjustmentCreateSerializer,
    StockMovementSerializer,
    StockReceiptCreateSerializer,
    StockSummaryItemSerializer,
    TransferActionReasonSerializer,
    TransferDispatchSerializer,
    TransferIdempotencySerializer,
    TransferRedirectSerializer,
)


class InventoryPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


def _parse_uuid_param(raw_val, param_name):
    try:
        return uuid.UUID(str(raw_val))
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({param_name: f"Invalid {param_name} UUID."})


def _annotated_variant_inventory_qs(shop, branch_ids, request):
    """
    Start from ProductVariant records in `shop` so zero-stock SKUs always appear
    without eagerly creating BranchInventory rows. Uses isolated Subqueries to avoid
    SQL join Cartesian multiplication between inventories and in-transit transfers.
    """
    qs = ProductVariant.objects.filter(shop=shop).select_related("product", "product__category")

    if branch_ids:
        inv_base = BranchInventory.objects.filter(
            shop=shop,
            variant_id=OuterRef("pk"),
            branch_id__in=branch_ids,
        ).values("variant_id")
        on_hand_subq = inv_base.annotate(total=Sum("on_hand")).values("total")[:1]
        reserved_subq = inv_base.annotate(total=Sum("reserved")).values("total")[:1]
        incoming_subq = (
            BranchTransferItem.objects.filter(
                transfer__shop=shop,
                transfer__status=TransferStatus.DISPATCHED,
                transfer__destination_branch_id__in=branch_ids,
                variant_id=OuterRef("pk"),
            )
            .values("variant_id")
            .annotate(total=Sum("quantity"))
            .values("total")[:1]
        )
        qs = qs.annotate(
            on_hand=Coalesce(Subquery(on_hand_subq, output_field=IntegerField()), Value(0)),
            reserved=Coalesce(Subquery(reserved_subq, output_field=IntegerField()), Value(0)),
            incoming=Coalesce(Subquery(incoming_subq, output_field=IntegerField()), Value(0)),
        )
    else:
        qs = qs.annotate(
            on_hand=Value(0, output_field=IntegerField()),
            reserved=Value(0, output_field=IntegerField()),
            incoming=Value(0, output_field=IntegerField()),
        )

    qs = qs.annotate(available=F("on_hand") - F("reserved"))

    include_archived = request.query_params.get("include_archived") == "true"
    if not include_archived:
        qs = qs.filter(
            Q(product__status=ProductStatus.ACTIVE, is_active=True)
            | Q(on_hand__gt=0)
            | Q(incoming__gt=0)
        )

    if request.query_params.get("in_stock_only") == "true":
        qs = qs.filter(on_hand__gt=0)

    cat_param = request.query_params.get("category")
    if cat_param:
        qs = qs.filter(product__category_id=_parse_uuid_param(cat_param, "category"))

    search = (request.query_params.get("search") or "").strip()
    if search:
        qs = qs.filter(
            Q(sku__icontains=search)
            | Q(internal_barcode__icontains=search)
            | Q(product__name__icontains=search)
            | Q(product__product_code__icontains=search)
        )

    return qs.order_by("product__name", "size", "color", "sku", "id")


class ShopInventorySummaryView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopInventory]

    def get(self, request, shop_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)

        branch_param = request.query_params.get("branch")
        if branch_param:
            branch_uuid = _parse_uuid_param(branch_param, "branch")
            get_object_or_404(Branch, pk=branch_uuid, shop=shop)
            if branch_uuid not in permitted_ids:
                raise PermissionDenied("You do not have access to this branch's inventory.")
            permitted_ids = [branch_uuid]

        qs = _annotated_variant_inventory_qs(shop, permitted_ids, request)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = StockSummaryItemSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


class BranchInventoryListView(APIView):
    permission_classes = [IsAuthenticated, CanAccessBranchInventory]

    def get(self, request, shop_id, branch_id):
        qs = _annotated_variant_inventory_qs(request.shop, [request.branch.id], request)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        serializer = StockSummaryItemSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)


class VariantInventoryDetailView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopInventory]

    def get(self, request, shop_id, variant_id):
        shop = request.shop
        variant = get_object_or_404(
            ProductVariant.objects.select_related("product"), pk=variant_id, shop=shop
        )
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        branches = list(
            Branch.objects.filter(shop=shop, id__in=permitted_ids).order_by("-is_primary", "name")
        )
        inv_map = {
            inv.branch_id: inv
            for inv in BranchInventory.objects.filter(shop=shop, variant=variant, branch_id__in=permitted_ids)
        }
        incoming_map = {
            row["transfer__destination_branch_id"]: row["total"]
            for row in BranchTransferItem.objects.filter(
                transfer__shop=shop,
                transfer__status=TransferStatus.DISPATCHED,
                transfer__destination_branch_id__in=permitted_ids,
                variant=variant,
            )
            .values("transfer__destination_branch_id")
            .annotate(total=Sum("quantity"))
        }

        branch_rows = []
        tot_on_hand = 0
        tot_reserved = 0
        tot_incoming = 0
        for b in branches:
            inv = inv_map.get(b.id)
            on_hand = inv.on_hand if inv else 0
            reserved = inv.reserved if inv else 0
            available = on_hand - reserved
            incoming = incoming_map.get(b.id, 0) or 0
            tot_on_hand += on_hand
            tot_reserved += reserved
            tot_incoming += incoming
            branch_rows.append(
                {
                    "branch": str(b.id),
                    "branch_code": b.code,
                    "branch_name": b.name,
                    "branch_status": b.status,
                    "is_primary": b.is_primary,
                    "on_hand": on_hand,
                    "reserved": reserved,
                    "available": available,
                    "incoming": incoming,
                }
            )

        return Response(
            {
                "variant_id": str(variant.id),
                "sku": variant.sku,
                "product_id": str(variant.product_id),
                "product_name": variant.product.name,
                "size": variant.size,
                "color": variant.color,
                "is_active": variant.is_active,
                "totals": {
                    "on_hand": tot_on_hand,
                    "reserved": tot_reserved,
                    "available": tot_on_hand - tot_reserved,
                    "incoming": tot_incoming,
                },
                "branches": branch_rows,
            }
        )


class StockReceiptCreateView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = StockReceiptCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.record_stock_receipt(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class StockAdjustmentCreateView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = StockAdjustmentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.record_stock_adjustment(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopInventory()]
        return [IsAuthenticated(), CanManageTransfers()]

    def get(self, request, shop_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        qs = (
            BranchTransfer.objects.filter(shop=shop)
            .filter(
                Q(source_branch_id__in=permitted_ids)
                | Q(destination_branch_id__in=permitted_ids)
                | Q(received_branch_id__in=permitted_ids)
            )
            .select_related("source_branch", "destination_branch", "received_branch")
            .prefetch_related("items__variant__product", "items__serial_links")
            .order_by("-created_at", "-id")
        )
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(BranchTransferSerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = BranchTransferCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.create_transfer(
            request.shop.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopInventory()]
        return [IsAuthenticated(), CanManageTransfers()]

    def get(self, request, shop_id, transfer_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        transfer = get_object_or_404(
            BranchTransfer.objects.filter(shop=shop)
            .filter(
                Q(source_branch_id__in=permitted_ids)
                | Q(destination_branch_id__in=permitted_ids)
                | Q(received_branch_id__in=permitted_ids)
            )
            .select_related("source_branch", "destination_branch", "received_branch")
            .prefetch_related("items__variant__product", "items__serial_links"),
            pk=transfer_id,
        )
        return Response(BranchTransferSerializer(transfer).data)

    def patch(self, request, shop_id, transfer_id):
        serializer = BranchTransferUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.edit_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferDispatchView(APIView):
    permission_classes = [IsAuthenticated, CanManageTransfers]

    def post(self, request, shop_id, transfer_id):
        serializer = TransferDispatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.dispatch_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferReceiveView(APIView):
    permission_classes = [IsAuthenticated, CanManageTransfers]

    def post(self, request, shop_id, transfer_id):
        serializer = TransferIdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.receive_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferCancelView(APIView):
    permission_classes = [IsAuthenticated, CanManageTransfers]

    def post(self, request, shop_id, transfer_id):
        serializer = TransferActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.cancel_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferReturnView(APIView):
    permission_classes = [IsAuthenticated, CanRecoverTransfers]

    def post(self, request, shop_id, transfer_id):
        serializer = TransferActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.return_dispatched_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class TransferRedirectView(APIView):
    permission_classes = [IsAuthenticated, CanRecoverTransfers]

    def post(self, request, shop_id, transfer_id):
        serializer = TransferRedirectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.redirect_dispatched_transfer(
            request.shop.id,
            transfer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class MovementListView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopInventory]

    def get(self, request, shop_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)

        qs = (
            StockMovement.objects.filter(shop=shop, branch_id__in=permitted_ids)
            .select_related("branch", "variant__product", "actor", "reversal_movement")
            .order_by("-created_at", "-id")
        )

        branch_param = request.query_params.get("branch")
        if branch_param:
            b_uuid = _parse_uuid_param(branch_param, "branch")
            get_object_or_404(Branch, pk=b_uuid, shop=shop)
            if b_uuid not in permitted_ids:
                raise PermissionDenied("You do not have access to this branch's movement history.")
            qs = qs.filter(branch_id=b_uuid)

        variant_param = request.query_params.get("variant")
        if variant_param:
            qs = qs.filter(variant_id=_parse_uuid_param(variant_param, "variant"))

        mv_type = request.query_params.get("movement_type")
        if mv_type:
            qs = qs.filter(movement_type=mv_type)

        date_from = request.query_params.get("date_from")
        if date_from:
            parsed_from = parse_date(date_from)
            if not parsed_from:
                raise ValidationError({"date_from": "Invalid date format (expected YYYY-MM-DD)."})
            qs = qs.filter(created_at__date__gte=parsed_from)

        date_to = request.query_params.get("date_to")
        if date_to:
            parsed_to = parse_date(date_to)
            if not parsed_to:
                raise ValidationError({"date_to": "Invalid date format (expected YYYY-MM-DD)."})
            qs = qs.filter(created_at__date__lte=parsed_to)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(variant__sku__icontains=search)
                | Q(variant__product__name__icontains=search)
                | Q(reference_code__icontains=search)
                | Q(reason__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(StockMovementSerializer(page, many=True).data)


class MovementReverseView(APIView):
    permission_classes = [IsAuthenticated, CanReverseMovement]

    def post(self, request, shop_id, movement_id):
        serializer = MovementReversalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.reverse_stock_movement(
            request.shop.id,
            movement_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class BranchSerialReconciliationView(APIView):
    permission_classes = [IsAuthenticated, CanAccessBranchInventory]

    def get(self, request, shop_id, branch_id):
        raw_vid = request.query_params.get("variant_id")
        variant_uuid = _parse_uuid_param(raw_vid, "variant_id") if raw_vid else None
        rows = services.get_branch_serial_reconciliation(
            request.shop, request.branch, variant_id=variant_uuid
        )
        return Response({"branch": str(request.branch.id), "results": rows}, status=status.HTTP_200_OK)


class BranchSerialRegisterView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = BranchSerialRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.register_branch_serials(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class BranchSerialReserveView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = BranchSerialSelectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.reserve_branch_serials(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class BranchSerialReleaseView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = BranchSerialSelectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.release_branch_serials(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class BranchSerialDamageView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = BranchSerialDamageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.mark_serials_damaged(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class BranchSerialRestockView(APIView):
    permission_classes = [IsAuthenticated, CanManageBranchInventory]

    def post(self, request, shop_id, branch_id):
        serializer = BranchSerialRestockSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.restock_returned_serials(
            request.shop.id,
            request.branch.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)
