from django.urls import path

from .views import (
    BuyerOrderCancelView,
    BuyerOrderDetailView,
    BuyerOrderListView,
    BuyerOrderReturnCreateView,
    BuyerShopOrderCancelView,
    MarketplaceCartItemCreateView,
    MarketplaceCartItemDetailView,
    MarketplaceCartView,
    MarketplaceCheckoutView,
)

urlpatterns = [
    path("cart/", MarketplaceCartView.as_view(), name="marketplace-cart"),
    path("cart/items/", MarketplaceCartItemCreateView.as_view(), name="marketplace-cart-item-add"),
    path("cart/items/<uuid:item_id>/", MarketplaceCartItemDetailView.as_view(), name="marketplace-cart-item-detail"),
    path("checkout/", MarketplaceCheckoutView.as_view(), name="marketplace-checkout"),
    path("orders/", BuyerOrderListView.as_view(), name="marketplace-buyer-orders"),
    path("orders/<uuid:order_id>/", BuyerOrderDetailView.as_view(), name="marketplace-buyer-order-detail"),
    path("orders/<uuid:order_id>/cancel/", BuyerOrderCancelView.as_view(), name="marketplace-buyer-order-cancel"),
    path(
        "orders/<uuid:order_id>/shop-orders/<uuid:shop_order_id>/cancel/",
        BuyerShopOrderCancelView.as_view(),
        name="marketplace-buyer-shop-order-cancel",
    ),
    path(
        "orders/<uuid:order_id>/shop-orders/<uuid:shop_order_id>/returns/",
        BuyerOrderReturnCreateView.as_view(),
        name="marketplace-buyer-order-return-create",
    ),
]
