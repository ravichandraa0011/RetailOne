from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.malls.models import Mall
from apps.malls.permissions import CanAccessMall
from apps.platform_admin.permissions import IsPlatformOperator

from . import services
from .csv_utils import MAX_CSV_ROWS, build_safe_csv_response
from .permissions import CanAccessShopAnalytics, resolve_shop_analytics_scope
from .query_params import (
    DEFAULT_ANALYTICS_DAYS,
    DEFAULT_MALL_EXPIRING_DAYS,
    MAX_MALL_EXPIRING_DAYS,
    parse_analytics_date_range,
    parse_bounded_int,
)

SHOP_EXPORT_REPORT_TYPES = {
    "sales_daily",
    "top_products",
    "inventory",
    "stock_movements",
    "purchasing",
}
MALL_EXPORT_REPORT_TYPES = {
    "floors",
    "zones",
    "expiring_leases",
}
PLATFORM_EXPORT_REPORT_TYPES = {
    "daily_growth",
    "daily_trend",
    "subscriptions_by_plan",
}


class ShopAnalyticsView(APIView):
    """Read-only role- and branch-scoped analytics summary for a Shop."""

    permission_classes = [IsAuthenticated, CanAccessShopAnalytics]

    def get(self, request, shop_id):
        shop = request.shop
        scope = resolve_shop_analytics_scope(
            request,
            shop,
            branch_param=request.query_params.get("branch"),
        )
        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=DEFAULT_ANALYTICS_DAYS,
        )
        low_stock_threshold = parse_bounded_int(
            request.query_params.get("low_stock_threshold"),
            "low_stock_threshold",
            default=5,
            min_value=0,
            max_value=1000,
        )
        top_limit = parse_bounded_int(
            request.query_params.get("top_limit"),
            "top_limit",
            default=10,
            min_value=1,
            max_value=50,
        )
        payload = services.get_shop_analytics(
            shop,
            scope=scope,
            date_range=date_range,
            low_stock_threshold=low_stock_threshold,
            top_limit=top_limit,
        )
        return Response(payload, status=status.HTTP_200_OK)


class ShopAnalyticsExportView(APIView):
    """Authorized bounded CSV export for Shop analytics with role-gated field filtering."""

    permission_classes = [IsAuthenticated, CanAccessShopAnalytics]

    def get(self, request, shop_id):
        shop = request.shop
        report_type = (request.query_params.get("report_type") or "sales_daily").strip().lower()
        if report_type not in SHOP_EXPORT_REPORT_TYPES:
            raise ValidationError(
                {
                    "report_type": (
                        "Unsupported report_type. Allowed values: "
                        + ", ".join(sorted(SHOP_EXPORT_REPORT_TYPES))
                    )
                }
            )

        scope = resolve_shop_analytics_scope(
            request,
            shop,
            branch_param=request.query_params.get("branch"),
        )
        if report_type == "purchasing" and not scope["can_view_cost_data"]:
            raise PermissionDenied(
                "You do not have permission to export purchasing spend analytics."
            )

        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=DEFAULT_ANALYTICS_DAYS,
        )
        low_stock_threshold = parse_bounded_int(
            request.query_params.get("low_stock_threshold"),
            "low_stock_threshold",
            default=5,
            min_value=0,
            max_value=1000,
        )
        top_limit = parse_bounded_int(
            request.query_params.get("top_limit"),
            "top_limit",
            default=100,
            min_value=1,
            max_value=MAX_CSV_ROWS,
        )
        filename, headers, rows = services.build_shop_csv_dataset(
            shop,
            scope=scope,
            date_range=date_range,
            report_type=report_type,
            low_stock_threshold=low_stock_threshold,
            top_limit=top_limit,
        )
        return build_safe_csv_response(filename=filename, headers=headers, rows=rows)


class MallAnalyticsView(APIView):
    """Read-only ADR-04-compliant Mall occupancy, floor/zone, and expiring lease analytics."""

    permission_classes = [IsAuthenticated, CanAccessMall]

    def get(self, request, mall_id):
        mall = getattr(request, "mall", None) or get_object_or_404(Mall, pk=mall_id)
        expiring_days = parse_bounded_int(
            request.query_params.get("expiring_days"),
            "expiring_days",
            default=DEFAULT_MALL_EXPIRING_DAYS,
            min_value=1,
            max_value=MAX_MALL_EXPIRING_DAYS,
        )
        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=expiring_days,
            forward_from_today=True,
        )
        payload = services.get_mall_analytics(mall, date_range=date_range)
        return Response(payload, status=status.HTTP_200_OK)


class MallAnalyticsExportView(APIView):
    """Authorized bounded CSV export for Mall topology & expiring lease analytics."""

    permission_classes = [IsAuthenticated, CanAccessMall]

    def get(self, request, mall_id):
        mall = getattr(request, "mall", None) or get_object_or_404(Mall, pk=mall_id)
        report_type = (request.query_params.get("report_type") or "floors").strip().lower()
        if report_type not in MALL_EXPORT_REPORT_TYPES:
            raise ValidationError(
                {
                    "report_type": (
                        "Unsupported report_type. Allowed values: "
                        + ", ".join(sorted(MALL_EXPORT_REPORT_TYPES))
                    )
                }
            )
        expiring_days = parse_bounded_int(
            request.query_params.get("expiring_days"),
            "expiring_days",
            default=DEFAULT_MALL_EXPIRING_DAYS,
            min_value=1,
            max_value=MAX_MALL_EXPIRING_DAYS,
        )
        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=expiring_days,
            forward_from_today=True,
        )
        filename, headers, rows = services.build_mall_csv_dataset(
            mall,
            date_range=date_range,
            report_type=report_type,
        )
        return build_safe_csv_response(filename=filename, headers=headers, rows=rows)


class PlatformAnalyticsView(APIView):
    """Read-only platform-wide analytics for authorized Platform Operators."""

    permission_classes = [IsPlatformOperator]

    def get(self, request):
        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=DEFAULT_ANALYTICS_DAYS,
        )
        payload = services.get_platform_analytics(date_range=date_range)
        return Response(payload, status=status.HTTP_200_OK)


class PlatformAnalyticsExportView(APIView):
    """Authorized bounded CSV export for Platform Operators."""

    permission_classes = [IsPlatformOperator]

    def get(self, request):
        report_type = (request.query_params.get("report_type") or "daily_growth").strip().lower()
        if report_type not in PLATFORM_EXPORT_REPORT_TYPES:
            raise ValidationError(
                {
                    "report_type": (
                        "Unsupported report_type. Allowed values: "
                        + ", ".join(sorted(PLATFORM_EXPORT_REPORT_TYPES))
                    )
                }
            )
        date_range = parse_analytics_date_range(
            date_from_raw=request.query_params.get("date_from"),
            date_to_raw=request.query_params.get("date_to"),
            default_days=DEFAULT_ANALYTICS_DAYS,
        )
        filename, headers, rows = services.build_platform_csv_dataset(
            date_range=date_range,
            report_type=report_type,
        )
        return build_safe_csv_response(filename=filename, headers=headers, rows=rows)
