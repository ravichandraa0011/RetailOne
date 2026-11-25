from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.permissions import get_permitted_branch_ids
from apps.inventory.views import InventoryPagination, _parse_uuid_param
from apps.shops.models import Branch
from . import services
from .models import (
    PurchaseOrder,
    PurchaseReceipt,
    Supplier,
    SupplierProduct,
    SupplierStatus,
)
from .permissions import (
    CanAccessPurchasing,
    CanApprovePurchaseOrders,
    CanManagePurchaseOrders,
    CanManageSuppliers,
)
from .serializers import (
    PurchaseOrderCreateSerializer,
    PurchaseOrderReceiveSerializer,
    PurchaseOrderSerializer,
    PurchaseOrderUpdateSerializer,
    PurchaseReceiptSerializer,
    PurchasingActionReasonSerializer,
    PurchasingIdempotencySerializer,
    SupplierCreateSerializer,
    SupplierProductCreateSerializer,
    SupplierProductSerializer,
    SupplierProductUpdateSerializer,
    SupplierSerializer,
    SupplierUpdateSerializer,
)


class SupplierListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessPurchasing()]
        return [IsAuthenticated(), CanManageSuppliers()]

    def get(self, request, shop_id):
        qs = (
            Supplier.objects.filter(shop=request.shop)
            .annotate(purchase_orders_count=Count("purchase_orders"))
            .order_by("name", "id")
        )
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(supplier_code__icontains=search)
                | Q(contact_person__icontains=search)
                | Q(phone__icontains=search)
                | Q(email__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(SupplierSerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = SupplierCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.create_supplier(
            request.shop.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class SupplierDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessPurchasing()]
        return [IsAuthenticated(), CanManageSuppliers()]

    def get(self, request, shop_id, supplier_id):
        supplier = get_object_or_404(
            Supplier.objects.filter(shop=request.shop).annotate(purchase_orders_count=Count("purchase_orders")),
            pk=supplier_id,
        )
        return Response(SupplierSerializer(supplier).data)

    def patch(self, request, shop_id, supplier_id):
        serializer = SupplierUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.update_supplier(
            request.shop.id,
            supplier_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class SupplierActivateView(APIView):
    permission_classes = [IsAuthenticated, CanManageSuppliers]

    def post(self, request, shop_id, supplier_id):
        serializer = PurchasingIdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.set_supplier_status(
            request.shop.id,
            supplier_id,
            request.user,
            SupplierStatus.ACTIVE,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload_out, status=code)


class SupplierDeactivateView(APIView):
    permission_classes = [IsAuthenticated, CanManageSuppliers]

    def post(self, request, shop_id, supplier_id):
        serializer = PurchasingIdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.set_supplier_status(
            request.shop.id,
            supplier_id,
            request.user,
            SupplierStatus.INACTIVE,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
        )
        return Response(payload_out, status=code)


class SupplierProductListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessPurchasing()]
        return [IsAuthenticated(), CanManageSuppliers()]

    def get(self, request, shop_id, supplier_id):
        supplier = get_object_or_404(Supplier, pk=supplier_id, shop=request.shop)
        qs = (
            SupplierProduct.objects.filter(shop=request.shop, supplier=supplier)
            .select_related("variant__product")
            .order_by("variant__sku", "id")
        )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(SupplierProductSerializer(page, many=True).data)

    def post(self, request, shop_id, supplier_id):
        serializer = SupplierProductCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.upsert_supplier_product(
            request.shop.id,
            supplier_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class SupplierProductDetailView(APIView):
    permission_classes = [IsAuthenticated, CanManageSuppliers]

    def patch(self, request, shop_id, supplier_id, link_id):
        serializer = SupplierProductUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.upsert_supplier_product(
            request.shop.id,
            supplier_id,
            request.user,
            serializer.validated_data,
            link_id=link_id,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)

    def delete(self, request, shop_id, supplier_id, link_id):
        _, code = services.remove_supplier_product(
            request.shop.id,
            supplier_id,
            link_id,
            request.user,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(status=code)


class PurchaseOrderListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessPurchasing()]
        return [IsAuthenticated(), CanManagePurchaseOrders()]

    def get(self, request, shop_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        qs = (
            PurchaseOrder.objects.filter(shop=shop, destination_branch_id__in=permitted_ids)
            .select_related("supplier", "destination_branch")
            .prefetch_related("items__variant__product")
            .order_by("-created_at", "-id")
        )

        branch_param = request.query_params.get("branch")
        if branch_param:
            b_uuid = _parse_uuid_param(branch_param, "branch")
            get_object_or_404(Branch, pk=b_uuid, shop=shop)
            if b_uuid not in permitted_ids:
                raise PermissionDenied("You do not have access to this branch's purchase orders.")
            qs = qs.filter(destination_branch_id=b_uuid)

        supplier_param = request.query_params.get("supplier")
        if supplier_param:
            s_uuid = _parse_uuid_param(supplier_param, "supplier")
            qs = qs.filter(supplier_id=s_uuid)

        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(po_number__icontains=search)
                | Q(supplier__name__icontains=search)
                | Q(supplier_reference__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(PurchaseOrderSerializer(page, many=True).data)

    def post(self, request, shop_id):
        serializer = PurchaseOrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.create_purchase_order(
            request.shop.id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessPurchasing()]
        return [IsAuthenticated(), CanManagePurchaseOrders()]

    def get(self, request, shop_id, po_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        po = get_object_or_404(
            PurchaseOrder.objects.filter(shop=shop, destination_branch_id__in=permitted_ids)
            .select_related("supplier", "destination_branch")
            .prefetch_related("items__variant__product"),
            pk=po_id,
        )
        return Response(PurchaseOrderSerializer(po).data)

    def patch(self, request, shop_id, po_id):
        serializer = PurchaseOrderUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.edit_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderSubmitView(APIView):
    permission_classes = [IsAuthenticated, CanManagePurchaseOrders]

    def post(self, request, shop_id, po_id):
        serializer = PurchasingIdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.submit_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderApproveView(APIView):
    permission_classes = [IsAuthenticated, CanApprovePurchaseOrders]

    def post(self, request, shop_id, po_id):
        serializer = PurchasingIdempotencySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.approve_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderCancelView(APIView):
    permission_classes = [IsAuthenticated, CanManagePurchaseOrders]

    def post(self, request, shop_id, po_id):
        serializer = PurchasingActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.cancel_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderCloseShortView(APIView):
    permission_classes = [IsAuthenticated, CanApprovePurchaseOrders]

    def post(self, request, shop_id, po_id):
        serializer = PurchasingActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.close_short_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseOrderReceiveView(APIView):
    permission_classes = [IsAuthenticated, CanManagePurchaseOrders]

    def post(self, request, shop_id, po_id):
        serializer = PurchaseOrderReceiveSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload_out, code = services.receive_purchase_order(
            request.shop.id,
            po_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
        )
        return Response(payload_out, status=code)


class PurchaseReceiptListView(APIView):
    permission_classes = [IsAuthenticated, CanAccessPurchasing]

    def get(self, request, shop_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        qs = (
            PurchaseReceipt.objects.filter(shop=shop, branch_id__in=permitted_ids)
            .select_related("purchase_order", "branch")
            .prefetch_related("items__variant__product")
            .order_by("-created_at", "-id")
        )

        branch_param = request.query_params.get("branch")
        if branch_param:
            b_uuid = _parse_uuid_param(branch_param, "branch")
            get_object_or_404(Branch, pk=b_uuid, shop=shop)
            if b_uuid not in permitted_ids:
                raise PermissionDenied("You do not have access to this branch's receipts.")
            qs = qs.filter(branch_id=b_uuid)

        po_param = request.query_params.get("purchase_order")
        if po_param:
            qs = qs.filter(purchase_order_id=_parse_uuid_param(po_param, "purchase_order"))

        supplier_param = request.query_params.get("supplier")
        if supplier_param:
            qs = qs.filter(purchase_order__supplier_id=_parse_uuid_param(supplier_param, "supplier"))

        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(receipt_number__icontains=search)
                | Q(supplier_invoice_number__icontains=search)
                | Q(purchase_order__po_number__icontains=search)
            )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(PurchaseReceiptSerializer(page, many=True).data)


class PurchaseReceiptDetailView(APIView):
    permission_classes = [IsAuthenticated, CanAccessPurchasing]

    def get(self, request, shop_id, receipt_id):
        shop = request.shop
        permitted_ids = get_permitted_branch_ids(shop, request.org_membership, request.shop_membership)
        receipt = get_object_or_404(
            PurchaseReceipt.objects.filter(shop=shop, branch_id__in=permitted_ids)
            .select_related("purchase_order", "branch")
            .prefetch_related("items__variant__product"),
            pk=receipt_id,
        )
        return Response(PurchaseReceiptSerializer(receipt).data)
