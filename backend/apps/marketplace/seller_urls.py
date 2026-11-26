from django.urls import path

from .views import (
    SellerListingArchiveView,
    SellerListingPauseView,
    SellerListingPublishView,
    SellerMarketplaceListingDetailView,
    SellerMarketplaceListingListCreateView,
    SellerMarketplaceSettingsView,
)

urlpatterns = [
    path(
        "<uuid:shop_id>/marketplace/settings/",
        SellerMarketplaceSettingsView.as_view(),
        name="shop-marketplace-settings",
    ),
    path(
        "<uuid:shop_id>/marketplace/listings/",
        SellerMarketplaceListingListCreateView.as_view(),
        name="shop-marketplace-listings",
    ),
    path(
        "<uuid:shop_id>/marketplace/listings/<uuid:listing_id>/",
        SellerMarketplaceListingDetailView.as_view(),
        name="shop-marketplace-listing-detail",
    ),
    path(
        "<uuid:shop_id>/marketplace/listings/<uuid:listing_id>/publish/",
        SellerListingPublishView.as_view(),
        name="shop-marketplace-listing-publish",
    ),
    path(
        "<uuid:shop_id>/marketplace/listings/<uuid:listing_id>/pause/",
        SellerListingPauseView.as_view(),
        name="shop-marketplace-listing-pause",
    ),
    path(
        "<uuid:shop_id>/marketplace/listings/<uuid:listing_id>/archive/",
        SellerListingArchiveView.as_view(),
        name="shop-marketplace-listing-archive",
    ),
]
