from django.urls import path

from .views import (
    ShopCustomerDeactivateView,
    ShopCustomerDetailView,
    ShopCustomerHistoryView,
    ShopCustomerListCreateView,
    ShopCustomerReactivateView,
)

urlpatterns = [
    path(
        "<uuid:shop_id>/customers/",
        ShopCustomerListCreateView.as_view(),
        name="shop-customers",
    ),
    path(
        "<uuid:shop_id>/customers/<uuid:customer_id>/",
        ShopCustomerDetailView.as_view(),
        name="shop-customer-detail",
    ),
    path(
        "<uuid:shop_id>/customers/<uuid:customer_id>/deactivate/",
        ShopCustomerDeactivateView.as_view(),
        name="shop-customer-deactivate",
    ),
    path(
        "<uuid:shop_id>/customers/<uuid:customer_id>/reactivate/",
        ShopCustomerReactivateView.as_view(),
        name="shop-customer-reactivate",
    ),
    path(
        "<uuid:shop_id>/customers/<uuid:customer_id>/history/",
        ShopCustomerHistoryView.as_view(),
        name="shop-customer-history",
    ),
]
