from django.urls import path

from .views import PlatformAnalyticsExportView, PlatformAnalyticsView

urlpatterns = [
    path("analytics/", PlatformAnalyticsView.as_view(), name="platform-analytics"),
    path("analytics/export/", PlatformAnalyticsExportView.as_view(), name="platform-analytics-export"),
]
