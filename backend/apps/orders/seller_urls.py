from django.urls import path

from .views import (
    SellerOrderAssignSerialsView,
    SellerOrderCancelView,
    SellerOrderCompleteView,
    SellerOrderConfirmView,
    SellerOrderDeliverView,
    SellerOrderDispatchView,
    SellerOrderPackView,
    SellerOrderReadyForPickupView,
    SellerOrderReturnCompleteView,
    SellerOrderReturnInspectView,
    SellerOrderReturnListView,
    SellerShopOrderDetailView,
    SellerShopOrderListView,
)

urlpatterns = [
    path("<uuid:shop_id>/orders/", SellerShopOrderListView.as_view(), name="shop-orders"),
    path("<uuid:shop_id>/orders/<uuid:order_id>/", SellerShopOrderDetailView.as_view(), name="shop-order-detail"),
    path("<uuid:shop_id>/orders/<uuid:order_id>/confirm/", SellerOrderConfirmView.as_view(), name="shop-order-confirm"),
    path("<uuid:shop_id>/orders/<uuid:order_id>/pack/", SellerOrderPackView.as_view(), name="shop-order-pack"),
    path(
        "<uuid:shop_id>/orders/<uuid:order_id>/assign-serials/",
        SellerOrderAssignSerialsView.as_view(),
        name="shop-order-assign-serials",
    ),
    path(
        "<uuid:shop_id>/orders/<uuid:order_id>/ready-for-pickup/",
        SellerOrderReadyForPickupView.as_view(),
        name="shop-order-ready-for-pickup",
    ),
    path(
        "<uuid:shop_id>/orders/<uuid:order_id>/dispatch/",
        SellerOrderDispatchView.as_view(),
        name="shop-order-dispatch",
    ),
    path("<uuid:shop_id>/orders/<uuid:order_id>/deliver/", SellerOrderDeliverView.as_view(), name="shop-order-deliver"),
    path(
        "<uuid:shop_id>/orders/<uuid:order_id>/complete/",
        SellerOrderCompleteView.as_view(),
        name="shop-order-complete",
    ),
    path("<uuid:shop_id>/orders/<uuid:order_id>/cancel/", SellerOrderCancelView.as_view(), name="shop-order-cancel"),
    path("<uuid:shop_id>/order-returns/", SellerOrderReturnListView.as_view(), name="shop-order-returns"),
    path(
        "<uuid:shop_id>/order-returns/<uuid:return_id>/inspect/",
        SellerOrderReturnInspectView.as_view(),
        name="shop-order-return-inspect",
    ),
    path(
        "<uuid:shop_id>/order-returns/<uuid:return_id>/complete/",
        SellerOrderReturnCompleteView.as_view(),
        name="shop-order-return-complete",
    ),
]
