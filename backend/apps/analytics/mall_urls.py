from django.urls import path

from .views import MallAnalyticsExportView, MallAnalyticsView

urlpatterns = [
    path("<uuid:mall_id>/analytics/", MallAnalyticsView.as_view(), name="mall-analytics"),
    path(
        "<uuid:mall_id>/analytics/export/",
        MallAnalyticsExportView.as_view(),
        name="mall-analytics-export",
    ),
]
