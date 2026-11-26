from django.urls import path

from .views import ShopAnalyticsExportView, ShopAnalyticsView

urlpatterns = [
    path("<uuid:shop_id>/analytics/", ShopAnalyticsView.as_view(), name="shop-analytics"),
    path(
        "<uuid:shop_id>/analytics/export/",
        ShopAnalyticsExportView.as_view(),
        name="shop-analytics-export",
    ),
]
