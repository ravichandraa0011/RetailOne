from django.db.models import Q
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.views import InventoryPagination
from apps.organizations.permissions import IsOrganizationMember
from apps.platform_admin.permissions import IsPlatformAdmin, IsPlatformOperator
from apps.platform_admin.views import _parse_optional_uuid

from . import services
from .serializers import (
    OrganizationSubscriptionAssignSerializer,
    OrganizationSubscriptionTransitionSerializer,
    SubscriptionPlanCreateSerializer,
    SubscriptionPlanUpdateSerializer,
)


class PlatformSubscriptionPlanListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsPlatformOperator()]
        return [IsPlatformAdmin()]

    def get(self, request):
        qs = services.list_subscription_plans(request.user)
        is_active_param = (request.query_params.get("is_active") or "").strip().lower()
        if is_active_param in ("true", "1"):
            qs = qs.filter(is_active=True)
        elif is_active_param in ("false", "0"):
            qs = qs.filter(is_active=False)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_plan_dict(p) for p in page])

    def post(self, request):
        serializer = SubscriptionPlanCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = services.create_subscription_plan(request.user, serializer.validated_data, request=request)
        return Response(services.serialize_plan_dict(plan), status=status.HTTP_201_CREATED)


class PlatformSubscriptionPlanDetailView(APIView):
    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [IsPlatformOperator()]
        return [IsPlatformAdmin()]

    def get(self, request, plan_id):
        qs = services.list_subscription_plans(request.user)
        plan = qs.filter(pk=plan_id).first()
        if plan is None:
            return Response({"detail": "Subscription plan not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(services.serialize_plan_dict(plan), status=status.HTTP_200_OK)

    def patch(self, request, plan_id):
        serializer = SubscriptionPlanUpdateSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        plan = services.update_subscription_plan(plan_id, request.user, serializer.validated_data, request=request)
        return Response(services.serialize_plan_dict(plan), status=status.HTTP_200_OK)


class PlatformOrganizationSubscriptionListView(APIView):
    permission_classes = [IsPlatformOperator]

    def get(self, request):
        qs = services.list_organization_subscriptions(request.user)
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        if org_id:
            qs = qs.filter(organization_id=org_id)
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        plan_code = (request.query_params.get("plan_code") or "").strip().upper()
        if plan_code:
            qs = qs.filter(plan__code=plan_code)
        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(organization__name__icontains=q) | Q(plan__name__icontains=q) | Q(plan__code__icontains=q))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_org_subscription_dict(s) for s in page])


class PlatformOrganizationSubscriptionAssignView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, org_id):
        serializer = OrganizationSubscriptionAssignSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sub = services.assign_organization_subscription(
            org_id,
            request.user,
            serializer.validated_data,
            request=request,
        )
        return Response(services.serialize_org_subscription_dict(sub), status=status.HTTP_201_CREATED)


class PlatformOrganizationSubscriptionTransitionView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, subscription_id):
        serializer = OrganizationSubscriptionTransitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sub = services.transition_organization_subscription_status(
            subscription_id,
            request.user,
            serializer.validated_data,
            request=request,
        )
        return Response(services.serialize_org_subscription_dict(sub), status=status.HTTP_200_OK)


class OrganizationSubscriptionReadView(APIView):
    permission_classes = [IsAuthenticated, IsOrganizationMember]

    def get(self, request, pk):
        org = request.organization
        org_header = request.headers.get("X-Organization-ID")
        if org_header and str(org_header).strip() != str(org.id):
            raise PermissionDenied("Header organization context does not match target organization.")
        if str(org.id) != str(pk):
            raise ValidationError("Organization mismatch.")
        payload = services.get_organization_subscription_summary(org)
        return Response(payload, status=status.HTTP_200_OK)
