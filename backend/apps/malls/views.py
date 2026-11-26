import uuid

from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination
from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from apps.shops.models import Shop
from apps.shops.permissions import CanAccessShop, CanManageShop, resolve_shop_access

from . import services
from .models import (
    Mall,
    MallFloor,
    MallLease,
    MallMembershipStatus,
    MallOperationScope,
    MallRole,
    MallStatus,
    MallUnit,
)
from .permissions import CanAccessMall, CanManageMall, CanManageMallLeasing, resolve_mall_access
from .serializers import (
    MallCreateSerializer,
    MallFloorCreateSerializer,
    MallLeaseActionSerializer,
    MallLeaseInviteSerializer,
    MallMemberCreateSerializer,
    MallMemberUpdateSerializer,
    MallUnitCreateSerializer,
    MallUpdateSerializer,
    ShopMallLeaseRequestSerializer,
)


def _visible_malls_q(user):
    return (
        Q(
            organization__memberships__user=user,
            organization__memberships__status=MembershipStatus.ACTIVE,
            organization__memberships__role__in=[OrganizationRole.OWNER, OrganizationRole.ADMIN],
            organization__is_active=True,
        )
        | Q(
            memberships__status=MallMembershipStatus.ACTIVE,
            memberships__role=MallRole.MALL_ADMIN,
            memberships__organization_membership__user=user,
            memberships__organization_membership__status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        | Q(
            status__in=[MallStatus.ACTIVE, MallStatus.PENDING_SETUP],
            memberships__status=MallMembershipStatus.ACTIVE,
            memberships__role=MallRole.LEASING_MANAGER,
            memberships__organization_membership__user=user,
            memberships__organization_membership__status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        | Q(
            status=MallStatus.ACTIVE,
            memberships__status=MallMembershipStatus.ACTIVE,
            memberships__organization_membership__user=user,
            memberships__organization_membership__status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
    )


class MallListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Mall.objects.filter(_visible_malls_q(request.user)).distinct().order_by("name", "id")
        org_header = request.headers.get("X-Organization-ID")
        if org_header:
            try:
                parsed_org_id = uuid.UUID(str(org_header).strip())
            except ValueError as exc:
                raise ValidationError({"X-Organization-ID": "Invalid organization UUID header."}) from exc
            qs = qs.filter(organization_id=parsed_org_id)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_mall_dict(m) for m in page])

    def post(self, request):
        serializer = MallCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        org_header = request.headers.get("X-Organization-ID")
        if org_header and str(org_header).strip() != str(serializer.validated_data["organization_id"]):
            raise PermissionDenied("Header organization context does not match target organization.")
        mall = services.create_mall(request.user, serializer.validated_data)
        return Response(services.serialize_mall_dict(mall), status=status.HTTP_201_CREATED)


class MallDetailView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanAccessMall()]
        return [CanManageMall()]

    def get(self, request, mall_id):
        mall = get_object_or_404(Mall, pk=mall_id)
        org_mem, _ = resolve_mall_access(request, mall)
        if not org_mem:
            raise PermissionDenied("Mall access denied.")
        return Response(services.serialize_mall_dict(mall), status=status.HTTP_200_OK)

    def patch(self, request, mall_id):
        serializer = MallUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        mall = services.update_mall(mall_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_mall_dict(mall), status=status.HTTP_200_OK)


class MallFloorListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanAccessMall()]
        return [CanManageMall()]

    def get(self, request, mall_id):
        mall = get_object_or_404(Mall, pk=mall_id)
        qs = MallFloor.objects.filter(mall=mall).order_by("level_order", "code")
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_floor_dict(f) for f in page])

    def post(self, request, mall_id):
        serializer = MallFloorCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        floor = services.create_mall_floor(mall_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_floor_dict(floor), status=status.HTTP_201_CREATED)


class MallUnitListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanAccessMall()]
        return [CanManageMallLeasing()]

    def get(self, request, mall_id):
        mall = get_object_or_404(Mall, pk=mall_id)
        qs = MallUnit.objects.filter(mall=mall).select_related("floor").order_by("floor__level_order", "unit_number")
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_unit_dict(u) for u in page])

    def post(self, request, mall_id):
        serializer = MallUnitCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        unit = services.create_mall_unit(mall_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_unit_dict(unit), status=status.HTTP_201_CREATED)


class MallLeaseListView(APIView):
    permission_classes = [CanAccessMall]

    def get(self, request, mall_id):
        mall = get_object_or_404(Mall, pk=mall_id)
        qs = (
            MallLease.objects.filter(mall=mall)
            .select_related("mall", "unit__floor", "shop", "branch")
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_lease_dict(l) for l in page])


class MallSummaryView(APIView):
    permission_classes = [CanAccessMall]

    def get(self, request, mall_id):
        mall = get_object_or_404(Mall, pk=mall_id)
        return Response(services.serialize_mall_summary_dict(mall), status=status.HTTP_200_OK)


class MallLeaseInviteView(APIView):
    permission_classes = [CanManageMallLeasing]

    def post(self, request, mall_id):
        serializer = MallLeaseInviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.invite_branch_to_unit(
            mall_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class MallLeaseApproveView(APIView):
    permission_classes = [CanManageMallLeasing]

    def post(self, request, mall_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.approve_shop_lease_request(
            mall_id,
            lease_id,
            request.user,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class MallLeaseRejectView(APIView):
    permission_classes = [CanManageMallLeasing]

    def post(self, request, mall_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.reject_pending_lease(
            scope_type=MallOperationScope.MALL,
            scope_id=mall_id,
            lease_id=lease_id,
            actor=request.user,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class MallLeaseTerminateView(APIView):
    permission_classes = [CanManageMallLeasing]

    def post(self, request, mall_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.terminate_or_vacate_lease(
            scope_type=MallOperationScope.MALL,
            scope_id=mall_id,
            lease_id=lease_id,
            actor=request.user,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


# =============================================================================
# SHOP TENANT LEASE ENDPOINTS (STRICTLY SCOPED TO SHOP)
# =============================================================================


class ShopMallLeaseListView(APIView):
    permission_classes = [CanAccessShop]

    def get(self, request, shop_id):
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, _ = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
        qs = (
            MallLease.objects.filter(shop=shop)
            .select_related("mall", "unit__floor", "shop", "branch")
            .order_by("-created_at", "-id")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_lease_dict(l) for l in page])


class ShopMallLeaseRequestView(APIView):
    permission_classes = [CanManageShop]

    def post(self, request, shop_id):
        serializer = ShopMallLeaseRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.request_unit_lease(
            shop_id,
            request.user,
            serializer.validated_data,
            raw_header_key=request.headers.get("Idempotency-Key"),
            request=request,
        )
        return Response(payload, status=code)


class ShopMallLeaseAcceptView(APIView):
    permission_classes = [CanManageShop]

    def post(self, request, shop_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.accept_mall_lease_invitation(
            shop_id,
            lease_id,
            request.user,
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class ShopMallLeaseRejectView(APIView):
    permission_classes = [CanManageShop]

    def post(self, request, shop_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.reject_pending_lease(
            scope_type=MallOperationScope.SHOP,
            scope_id=shop_id,
            lease_id=lease_id,
            actor=request.user,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


class ShopMallLeaseVacateView(APIView):
    permission_classes = [CanManageShop]

    def post(self, request, shop_id, lease_id):
        serializer = MallLeaseActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload, code = services.terminate_or_vacate_lease(
            scope_type=MallOperationScope.SHOP,
            scope_id=shop_id,
            lease_id=lease_id,
            actor=request.user,
            reason=serializer.validated_data.get("reason", ""),
            raw_header_key=request.headers.get("Idempotency-Key"),
            body_key=serializer.validated_data.get("idempotency_key"),
            request=request,
        )
        return Response(payload, status=code)


# =============================================================================
# MALL MEMBERSHIP MANAGEMENT VIEWS
# =============================================================================


class MallMemberListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [CanAccessMall()]
        return [CanManageMall()]

    def get(self, request, mall_id):
        qs = services.list_mall_members(mall_id, request.user, request=request)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_mall_member_dict(m) for m in page])

    def post(self, request, mall_id):
        serializer = MallMemberCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        member = services.add_mall_member(mall_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_mall_member_dict(member), status=status.HTTP_201_CREATED)


class MallMemberDetailView(APIView):
    permission_classes = [CanManageMall]

    def patch(self, request, mall_id, member_id):
        serializer = MallMemberUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        member = services.update_mall_member(mall_id, member_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_mall_member_dict(member), status=status.HTTP_200_OK)


# =============================================================================
# PUBLIC MALL DIRECTORY VIEWS (ANONYMOUS SAFE, PRIVACY STRICT)
# =============================================================================


class PublicMallDirectoryListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        qs = services.public_malls_queryset()
        city = (request.query_params.get("city") or "").strip()
        if city:
            qs = qs.filter(city__iexact=city)
        search = (request.query_params.get("q") or "").strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(city__icontains=search) | Q(description__icontains=search))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_public_mall_summary(m) for m in page])


class PublicMallDirectoryDetailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, mall_slug):
        payload = services.get_public_mall_detail_payload(mall_slug)
        return Response(payload, status=status.HTTP_200_OK)
