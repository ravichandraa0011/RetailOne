import uuid

from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from . import services
from .permissions import IsActiveAuthenticated
from .serializers import NotificationMarkAllReadSerializer


class NotificationPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


def _parse_optional_uuid(raw_value, field_name: str):
    if raw_value is None:
        return None
    cleaned = str(raw_value).strip()
    if not cleaned:
        return None
    try:
        return uuid.UUID(cleaned)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError({field_name: f"Invalid {field_name} UUID."}) from exc


def _parse_optional_bool(raw_value, field_name: str):
    if raw_value is None:
        return None
    cleaned = str(raw_value).strip().lower()
    if not cleaned:
        return None
    if cleaned in ("true", "1"):
        return True
    if cleaned in ("false", "0"):
        return False
    raise ValidationError({field_name: f"'{field_name}' must be 'true' or 'false'."})


class NotificationListView(APIView):
    """
    List paginated notifications scoped strictly to `request.user`.
    GET /api/v1/notifications/
    """

    permission_classes = [IsActiveAuthenticated]

    def get(self, request):
        is_read = _parse_optional_bool(request.query_params.get("is_read"), "is_read")
        raw_category = (request.query_params.get("category") or "").strip().upper()
        category = raw_category or None
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")

        qs = services.list_user_notifications(
            request.user,
            is_read=is_read,
            category=category,
            organization_id=org_id,
        )
        paginator = NotificationPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([services.serialize_notification_dict(n) for n in page])


class NotificationDetailView(APIView):
    """
    Retrieve a single notification belonging strictly to `request.user`.
    GET /api/v1/notifications/<uuid:notification_id>/
    """

    permission_classes = [IsActiveAuthenticated]

    def get(self, request, notification_id):
        notif = services.get_user_notification(request.user, notification_id)
        return Response(services.serialize_notification_dict(notif), status=status.HTTP_200_OK)


class NotificationUnreadCountView(APIView):
    """
    Return the current user's unread notification count.
    GET /api/v1/notifications/unread-count/
    """

    permission_classes = [IsActiveAuthenticated]

    def get(self, request):
        org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        count = services.get_unread_notification_count(request.user, organization_id=org_id)
        return Response({"unread_count": count}, status=status.HTTP_200_OK)


class NotificationMarkReadView(APIView):
    """
    Mark a single notification belonging strictly to `request.user` as read.
    POST /api/v1/notifications/<uuid:notification_id>/read/
    """

    permission_classes = [IsActiveAuthenticated]

    def post(self, request, notification_id):
        notif = services.mark_notification_as_read(request.user, notification_id)
        return Response(services.serialize_notification_dict(notif), status=status.HTTP_200_OK)


class NotificationMarkAllReadView(APIView):
    """
    Mark all unread notifications belonging strictly to `request.user` as read.
    POST /api/v1/notifications/mark-all-read/
    """

    permission_classes = [IsActiveAuthenticated]

    def post(self, request):
        query_org_id = _parse_optional_uuid(request.query_params.get("organization_id"), "organization_id")
        serializer = NotificationMarkAllReadSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        body_org_id = serializer.validated_data.get("organization_id")

        if query_org_id is not None and body_org_id is not None and query_org_id != body_org_id:
            raise ValidationError(
                {"organization_id": "Query organization_id does not match request body organization_id."}
            )
        org_id = body_org_id if body_org_id is not None else query_org_id
        result = services.mark_all_notifications_as_read(request.user, organization_id=org_id)
        return Response(result, status=status.HTTP_200_OK)
