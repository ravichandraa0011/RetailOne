from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination, _parse_uuid_param
from apps.pos import services as pos_services

from . import services
from .models import Customer
from .permissions import (
    CanAccessShopCustomers,
    CanManageShopCustomers,
    CanOperateShopCustomers,
)
from .serializers import (
    CustomerCreateSerializer,
    CustomerIdempotencySerializer,
    CustomerSummarySerializer,
    CustomerUpdateSerializer,
)


class ShopCustomerListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopCustomers()]
        return [IsAuthenticated(), CanOperateShopCustomers()]

    def get(self, request, shop_id):
        search = request.query_params.get("search", "")
        status_filter = (request.query_params.get("status") or "").strip().upper()
        raw_branch_id = (request.query_params.get("home_branch_id") or "").strip()
        home_branch_id = _parse_uuid_param(raw_branch_id, "home_branch_id") if raw_branch_id else None

        qs = services.list_shop_customers_queryset(
            request.shop,
            search=search,
            status_filter=status_filter,
            home_branch_id=home_branch_id,
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(CustomerSummarySerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = CustomerCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.create_customer(
            request.shop.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class ShopCustomerDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShopCustomers()]
        return [IsAuthenticated(), CanOperateShopCustomers()]

    def get(self, request, shop_id, customer_id):
        customer = get_object_or_404(
            Customer.objects.filter(shop=request.shop).select_related("home_branch", "created_by", "updated_by"),
            pk=customer_id,
        )
        return Response(services.serialize_customer_dict(customer), status=status.HTTP_200_OK)

    def patch(self, request, shop_id, customer_id):
        serializer = CustomerUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.update_customer(
            request.shop.id,
            customer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class ShopCustomerDeactivateView(APIView):
    permission_classes = [IsAuthenticated, CanManageShopCustomers]

    def post(self, request, shop_id, customer_id):
        serializer = CustomerIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.deactivate_customer(
            request.shop.id,
            customer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class ShopCustomerReactivateView(APIView):
    permission_classes = [IsAuthenticated, CanManageShopCustomers]

    def post(self, request, shop_id, customer_id):
        serializer = CustomerIdempotencySerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.reactivate_customer(
            request.shop.id,
            customer_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class ShopCustomerHistoryView(APIView):
    permission_classes = [IsAuthenticated, CanAccessShopCustomers]

    def get(self, request, shop_id, customer_id):
        customer = get_object_or_404(Customer.objects.filter(shop=request.shop), pk=customer_id)
        raw_branch_id = (request.query_params.get("branch_id") or "").strip()
        branch_id = _parse_uuid_param(raw_branch_id, "branch_id") if raw_branch_id else None
        payload_out = pos_services.get_customer_pos_history(
            request.shop,
            customer,
            request.org_membership,
            request.shop_membership,
            branch_id=branch_id,
        )
        return Response(payload_out, status=status.HTTP_200_OK)
