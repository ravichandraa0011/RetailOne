from django.urls import path

from .views import (
    ShopMallLeaseAcceptView,
    ShopMallLeaseListView,
    ShopMallLeaseRejectView,
    ShopMallLeaseRequestView,
    ShopMallLeaseVacateView,
)

urlpatterns = [
    path("<uuid:shop_id>/mall-leases/", ShopMallLeaseListView.as_view(), name="shop-mall-leases"),
    path("<uuid:shop_id>/mall-leases/request/", ShopMallLeaseRequestView.as_view(), name="shop-mall-lease-request"),
    path(
        "<uuid:shop_id>/mall-leases/<uuid:lease_id>/accept/",
        ShopMallLeaseAcceptView.as_view(),
        name="shop-mall-lease-accept",
    ),
    path(
        "<uuid:shop_id>/mall-leases/<uuid:lease_id>/reject/",
        ShopMallLeaseRejectView.as_view(),
        name="shop-mall-lease-reject",
    ),
    path(
        "<uuid:shop_id>/mall-leases/<uuid:lease_id>/vacate/",
        ShopMallLeaseVacateView.as_view(),
        name="shop-mall-lease-vacate",
    ),
]
