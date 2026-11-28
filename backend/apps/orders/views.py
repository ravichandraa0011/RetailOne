from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination, _parse_uuid_param
from . import services
from .models import MarketplaceOrder, ShopOrder, ShopOrderReturn
from .permissions import CanReadShopOrders, get_seller_permitted_branch_ids
from .serializers import (
    BuyerCancelSerializer,
    BuyerOrderReturnCreateSerializer,
    CartItemAddSerializer,
    CartItemUpdateSerializer,
    MarketplaceCheckoutSerializer,
    SellerOrderAssignSerialsSerializer,
    SellerOrderReturnCompleteSerializer,
    SellerOrderReturnInspectSerializer,
    SellerTransitionSerializer,
)


class MarketplaceCartView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(services.get_buyer_cart_payload(request.user), status=status.HTTP_200_OK)

    def delete(self, request):
        return Response(services.clear_buyer_cart(request.user), status=status.HTTP_200_OK)


class MarketplaceCartItemCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = CartItemAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = services.add_or_increment_cart_item(
            request.user,
            serializer.validated_data["listing_variant_id"],
            serializer.validated_data["quantity"],
        )
        return Response(payload, status=status.HTTP_200_OK)


class MarketplaceCartItemDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def patch(self, request, item_id):
        serializer = CartItemUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = services.update_cart_item_quantity(
            request.user,
            item_id,
            serializer.validated_data["quantity"],
        )
        return Response(payload, status=status.HTTP_200_OK)

    def delete(self, request, item_id):
        payload = services.update_cart_item_quantity(request.user, item_id, 0)
        return Response(payload, status=status.HTTP_200_OK)


class MarketplaceCheckoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = MarketplaceCheckoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.checkout_marketplace_order(
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload, status=code)


class BuyerOrderListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = (
            MarketplaceOrder.objects.filter(buyer=request.user)
            .prefetch_related(
                "shop_orders__marketplace_order",
                "shop_orders__shop",
                "shop_orders__fulfillment_branch",
                "shop_orders__items",
                "shop_orders__items__serial_links",
                "shop_orders__items__variant__product",
                "shop_orders__returns__return_branch",
                "shop_orders__returns__inspected_by",
                "shop_orders__returns__completed_by",
                "shop_orders__returns__items__serial_links",
                "shop_orders__status_history__actor",
            )
            .order_by("-placed_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(
            [services.serialize_marketplace_order_dict(mo) for mo in page]
        )


class BuyerOrderDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        order = MarketplaceOrder.objects.filter(pk=order_id).first()
        if order is None:
            raise Http404("Marketplace order not found.")
        if order.buyer_id != request.user.id:
            raise PermissionDenied("You do not have permission to view this order.")
        order = (
            MarketplaceOrder.objects.filter(pk=order_id, buyer=request.user)
            .prefetch_related(
                "shop_orders__marketplace_order",
                "shop_orders__shop",
                "shop_orders__fulfillment_branch",
                "shop_orders__items",
                "shop_orders__items__serial_links",
                "shop_orders__items__variant__product",
                "shop_orders__returns__return_branch",
                "shop_orders__returns__inspected_by",
                "shop_orders__returns__completed_by",
                "shop_orders__returns__items__serial_links",
                "shop_orders__status_history__actor",
            )
            .get()
        )
        return Response(services.serialize_marketplace_order_dict(order), status=status.HTTP_200_OK)


class BuyerOrderCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id):
        serializer = BuyerCancelSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.cancel_buyer_marketplace_order(
            request.user,
            order_id,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload, status=code)


class BuyerShopOrderCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id, shop_order_id):
        serializer = BuyerCancelSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.cancel_buyer_marketplace_order(
            request.user,
            order_id,
            shop_order_id=shop_order_id,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload, status=code)


class SellerShopOrderListView(APIView):
    permission_classes = [IsAuthenticated, CanReadShopOrders]

    def get(self, request, shop_id):
        permitted_branch_ids = get_seller_permitted_branch_ids(
            request.shop, request.org_membership, request.shop_membership
        )
        qs = (
            ShopOrder.objects.filter(shop=request.shop, fulfillment_branch_id__in=permitted_branch_ids)
            .select_related("marketplace_order", "shop", "fulfillment_branch")
            .prefetch_related(
                "items__serial_links",
                "items__variant__product",
                "returns__return_branch",
                "returns__inspected_by",
                "returns__completed_by",
                "returns__items__serial_links",
                "status_history__actor",
            )
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        raw_branch_id = (request.query_params.get("branch_id") or "").strip()
        if raw_branch_id:
            qs = qs.filter(fulfillment_branch_id=_parse_uuid_param(raw_branch_id, "branch_id"))
        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(order_number__icontains=search)
                | Q(marketplace_order__order_number__icontains=search)
                | Q(marketplace_order__buyer_name__icontains=search)
                | Q(marketplace_order__buyer_phone__icontains=search)
            )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_shop_order_dict(so) for so in page])


class SellerShopOrderDetailView(APIView):
    permission_classes = [IsAuthenticated, CanReadShopOrders]

    def get(self, request, shop_id, order_id):
        permitted_branch_ids = get_seller_permitted_branch_ids(
            request.shop, request.org_membership, request.shop_membership
        )
        so = get_object_or_404(
            ShopOrder.objects.filter(shop=request.shop)
            .select_related("marketplace_order", "shop", "fulfillment_branch")
            .prefetch_related(
                "items__serial_links",
                "items__variant__product",
                "returns__return_branch",
                "returns__inspected_by",
                "returns__completed_by",
                "returns__items__serial_links",
                "status_history__actor",
            ),
            pk=order_id,
        )
        if so.fulfillment_branch_id not in permitted_branch_ids:
            raise PermissionDenied("You do not have access to this fulfillment branch's orders.")
        return Response(services.serialize_shop_order_dict(so), status=status.HTTP_200_OK)


class _SellerOrderTransitionView(APIView):
    permission_classes = [IsAuthenticated]
    action_name = None

    def post(self, request, shop_id, order_id):
        serializer = SellerTransitionSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.transition_seller_shop_order(
            shop_id,
            order_id,
            request.user,
            self.action_name,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerOrderConfirmView(_SellerOrderTransitionView):
    action_name = "confirm"


class SellerOrderPackView(_SellerOrderTransitionView):
    action_name = "pack"


class SellerOrderReadyForPickupView(_SellerOrderTransitionView):
    action_name = "ready_for_pickup"


class SellerOrderDispatchView(_SellerOrderTransitionView):
    action_name = "dispatch"


class SellerOrderDeliverView(_SellerOrderTransitionView):
    action_name = "deliver"


class SellerOrderCompleteView(_SellerOrderTransitionView):
    action_name = "complete"


class SellerOrderCancelView(_SellerOrderTransitionView):
    action_name = "cancel"


class SellerOrderAssignSerialsView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, shop_id, order_id):
        serializer = SellerOrderAssignSerialsSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.assign_seller_order_serials(
            shop_id,
            order_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class BuyerOrderReturnCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, order_id, shop_order_id):
        serializer = BuyerOrderReturnCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.create_buyer_order_return(
            request.user,
            order_id,
            shop_order_id,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload, status=code)


class SellerOrderReturnListView(APIView):
    permission_classes = [IsAuthenticated, CanReadShopOrders]

    def get(self, request, shop_id):
        permitted_branch_ids = get_seller_permitted_branch_ids(
            request.shop, request.org_membership, request.shop_membership
        )
        qs = (
            ShopOrderReturn.objects.filter(shop=request.shop, return_branch_id__in=permitted_branch_ids)
            .select_related("shop_order", "return_branch", "inspected_by", "completed_by")
            .prefetch_related("items__serial_links", "items__variant__product")
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        raw_so_id = (request.query_params.get("shop_order_id") or "").strip()
        if raw_so_id:
            qs = qs.filter(shop_order_id=_parse_uuid_param(raw_so_id, "shop_order_id"))
        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(return_number__icontains=search)
                | Q(shop_order__order_number__icontains=search)
                | Q(items__serial_links__serial_number_snapshot__icontains=search)
            ).distinct()
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_order_return_dict(r) for r in page])


class SellerOrderReturnInspectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, shop_id, return_id):
        serializer = SellerOrderReturnInspectSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.inspect_seller_order_return(
            shop_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class SellerOrderReturnCompleteView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, shop_id, return_id):
        serializer = SellerOrderReturnCompleteSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload, code = services.complete_seller_order_return(
            shop_id,
            return_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)
