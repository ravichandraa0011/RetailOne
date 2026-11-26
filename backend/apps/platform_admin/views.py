import uuid

from django.db.models import Q
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination

from . import services
from .permissions import IsPlatformAdmin, IsPlatformOperator
from .serializers import PlatformActionReasonSerializer, PlatformKYCReviewSerializer


def _parse_optional_uuid(raw_val, param_name):
    cleaned = (raw_val or "").strip()
    if not cleaned:
        return None
    try:
        return uuid.UUID(cleaned)
    except (ValueError, TypeError) as exc:
        raise ValidationError({param_name: f"Invalid {param_name} UUID."}) from exc


class PlatformHealthSummaryView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        payload = services.get_platform_health_summary(request.user, request=request)
        return Response(payload, status=status.HTTP_200_OK)


class PlatformOrganizationListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_platform_organizations(request.user)
        is_active_param = (request.query_params.get("is_active") or "").strip().lower()
        if is_active_param in ("true", "1"):
            qs = qs.filter(is_active=True)
        elif is_active_param in ("false", "0"):
            qs = qs.filter(is_active=False)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q) | Q(legal_name__icontains=q))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response(
            [services.serialize_platform_organization_dict(o) for o in page]
        )


class PlatformOrganizationSuspendView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, org_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        org = services.suspend_organization(
            org_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_organization_dict(org), status=status.HTTP_200_OK)


class PlatformOrganizationReinstateView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, org_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        org = services.reinstate_organization(
            org_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_organization_dict(org), status=status.HTTP_200_OK)


class PlatformShopListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_platform_shops(request.user)
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        if org_id:
            qs = qs.filter(organization_id=org_id)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(organization__name__icontains=q))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_platform_shop_dict(s) for s in page])


class PlatformShopSuspendView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, shop_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shop = services.suspend_shop(
            shop_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_shop_dict(shop), status=status.HTTP_200_OK)


class PlatformShopReinstateView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, shop_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        shop = services.reinstate_shop(
            shop_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_shop_dict(shop), status=status.HTTP_200_OK)


class PlatformMallListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_platform_malls(request.user)
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        if org_id:
            qs = qs.filter(organization_id=org_id)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(city__icontains=q))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_platform_mall_dict(m) for m in page])


class PlatformMallSuspendView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, mall_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        mall = services.suspend_mall(
            mall_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_mall_dict(mall), status=status.HTTP_200_OK)


class PlatformMallReinstateView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, mall_id):
        serializer = PlatformActionReasonSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        mall = services.reinstate_mall(
            mall_id,
            request.user,
            reason=serializer.validated_data["reason"],
            request=request,
        )
        return Response(services.serialize_platform_mall_dict(mall), status=status.HTTP_200_OK)


class PlatformMerchantKYCListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_platform_merchant_kyc(request.user)
        kyc_status = (request.query_params.get("kyc_status") or "").strip().upper()
        if kyc_status:
            qs = qs.filter(kyc_status=kyc_status)
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        if org_id:
            qs = qs.filter(shop__organization_id=org_id)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(shop__name__icontains=q)
                | Q(shop__organization__name__icontains=q)
                | Q(provider_account_id__icontains=q)
            )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_platform_kyc_dict(p) for p in page])


class PlatformMerchantKYCReviewView(APIView):
    permission_classes = [IsPlatformOperator]

    def post(self, request, profile_id):
        serializer = PlatformKYCReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        profile = services.review_merchant_kyc(
            profile_id,
            request.user,
            serializer.validated_data,
            request=request,
        )
        return Response(services.serialize_platform_kyc_dict(profile), status=status.HTTP_200_OK)


class PlatformAuditLogListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_platform_audit_logs(request.user)
        action = (request.query_params.get("action") or "").strip().upper()
        if action:
            qs = qs.filter(action=action)
        target_type = (request.query_params.get("target_type") or "").strip().upper()
        if target_type:
            qs = qs.filter(target_type=target_type)
        target_id = _parse_optional_uuid(request.query_params.get("target_id"), "target_id")
        if target_id:
            qs = qs.filter(target_id=target_id)
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        if org_id:
            qs = qs.filter(organization_id=org_id)
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_platform_audit_dict(l) for l in page])
