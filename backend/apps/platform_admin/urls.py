from django.urls import include, path

from .views import (
    PlatformAuditLogListView,
    PlatformHealthSummaryView,
    PlatformMallListView,
    PlatformMallReinstateView,
    PlatformMallSuspendView,
    PlatformMerchantKYCListView,
    PlatformMerchantKYCReviewView,
    PlatformOrganizationListView,
    PlatformOrganizationReinstateView,
    PlatformOrganizationSuspendView,
    PlatformShopListView,
    PlatformShopReinstateView,
    PlatformShopSuspendView,
)

urlpatterns = [
    path("health-summary/", PlatformHealthSummaryView.as_view(), name="platform-health-summary"),
    path("organizations/", PlatformOrganizationListView.as_view(), name="platform-organizations"),
    path(
        "organizations/<uuid:org_id>/suspend/",
        PlatformOrganizationSuspendView.as_view(),
        name="platform-organization-suspend",
    ),
    path(
        "organizations/<uuid:org_id>/reinstate/",
        PlatformOrganizationReinstateView.as_view(),
        name="platform-organization-reinstate",
    ),
    path("shops/", PlatformShopListView.as_view(), name="platform-shops"),
    path("shops/<uuid:shop_id>/suspend/", PlatformShopSuspendView.as_view(), name="platform-shop-suspend"),
    path("shops/<uuid:shop_id>/reinstate/", PlatformShopReinstateView.as_view(), name="platform-shop-reinstate"),
    path("malls/", PlatformMallListView.as_view(), name="platform-malls"),
    path("malls/<uuid:mall_id>/suspend/", PlatformMallSuspendView.as_view(), name="platform-mall-suspend"),
    path("malls/<uuid:mall_id>/reinstate/", PlatformMallReinstateView.as_view(), name="platform-mall-reinstate"),
    path("merchant-kyc/", PlatformMerchantKYCListView.as_view(), name="platform-merchant-kyc"),
    path(
        "merchant-kyc/<uuid:profile_id>/review/",
        PlatformMerchantKYCReviewView.as_view(),
        name="platform-merchant-kyc-review",
    ),
    path("audit-logs/", PlatformAuditLogListView.as_view(), name="platform-audit-logs"),
    path("", include("apps.subscriptions.platform_urls")),
]
