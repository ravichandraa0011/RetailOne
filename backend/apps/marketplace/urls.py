from django.urls import path

from .views import (
    PublicMarketplaceProductDetailView,
    PublicMarketplaceProductListView,
    PublicMarketplaceShopDetailView,
    PublicMarketplaceShopListView,
)

urlpatterns = [
    path("shops/", PublicMarketplaceShopListView.as_view(), name="marketplace-public-shops"),
    path("shops/<slug:shop_slug>/", PublicMarketplaceShopDetailView.as_view(), name="marketplace-public-shop-detail"),
    path("products/", PublicMarketplaceProductListView.as_view(), name="marketplace-public-products"),
    path(
        "products/<uuid:listing_id>/",
        PublicMarketplaceProductDetailView.as_view(),
        name="marketplace-public-product-detail",
    ),
]
