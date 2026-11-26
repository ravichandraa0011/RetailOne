from decimal import Decimal, InvalidOperation

from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from rest_framework import permissions, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.inventory.models import BranchInventory
from apps.inventory.views import InventoryPagination
from apps.shops.models import BranchStatus, Shop
from . import services
from .models import MarketplaceListing, MarketplaceListingStatus, MarketplaceListingVariant
from .permissions import CanAccessShop, CanManageShop
from .serializers import (
    SellerMarketplaceListingCreateSerializer,
    SellerMarketplaceListingUpdateSerializer,
    ShopMarketplaceSettingsUpdateSerializer,
    serialize_listing_dict,
    serialize_public_shop,
)


def _filter_listings_in_memory_price_and_stock(listings, inv_map, branch_map, min_price, max_price, in_stock_only):
    filtered = []
    for lst in listings:
        br_id = branch_map.get(lst.id)
        valid_offers = [o for o in lst.variant_offers.all() if o.is_listed and o.variant.is_active]
        prices = []
        avail_total = 0
        for o in valid_offers:
            try:
                p = services.resolve_effective_variant_price(o)
                prices.append(p)
            except Exception:
                continue
            inv = inv_map.get((br_id, o.variant_id)) if br_id else None
            avail = inv.available if inv else 0
            if avail > 0:
                avail_total += avail
        if not prices:
            continue
        if in_stock_only and avail_total <= 0:
            continue
        low = min(prices)
        high = max(prices)
        if min_price is not None and high < min_price:
            continue
        if max_price is not None and low > max_price:
            continue
        filtered.append(lst)
    return filtered


class PublicMarketplaceShopListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        mall_slug = (request.query_params.get("mall_slug") or "").strip() or None
        qs = services.public_eligible_shops_queryset(mall_slug=mall_slug)
        search = (request.query_params.get("q") or "").strip()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        return paginator.get_paginated_response([serialize_public_shop(s, request=request) for s in page])


class PublicMarketplaceShopDetailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, shop_slug):
        shop = get_object_or_404(services.public_eligible_shops_queryset(), slug=shop_slug)
        return Response(serialize_public_shop(shop, request=request), status=status.HTTP_200_OK)


class PublicMarketplaceProductListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        mall_slug = (request.query_params.get("mall_slug") or "").strip() or None
        qs = services.public_listings_queryset(mall_slug=mall_slug)

        q = (request.query_params.get("q") or "").strip()
        if q:
            qs = qs.filter(
                Q(title_override__icontains=q)
                | Q(product__name__icontains=q)
                | Q(product__brand__icontains=q)
                | Q(product__category__name__icontains=q)
                | Q(shop__name__icontains=q)
            )
        shop_slug = (request.query_params.get("shop_slug") or "").strip()
        if shop_slug:
            qs = qs.filter(shop__slug=shop_slug)
        category = (request.query_params.get("category") or "").strip()
        if category:
            qs = qs.filter(product__category__name__iexact=category)
        size = (request.query_params.get("size") or "").strip()
        if size:
            qs = qs.filter(
                variant_offers__is_listed=True,
                variant_offers__variant__is_active=True,
                variant_offers__variant__size__iexact=size,
            ).distinct()
        color = (request.query_params.get("color") or "").strip()
        if color:
            qs = qs.filter(
                variant_offers__is_listed=True,
                variant_offers__variant__is_active=True,
                variant_offers__variant__color__iexact=color,
            ).distinct()

        min_p = None
        max_p = None
        for param_name, target in (("min_price", "min"), ("max_price", "max")):
            raw = (request.query_params.get(param_name) or "").strip()
            if raw:
                try:
                    val = Decimal(raw)
                    if val.is_finite():
                        if target == "min":
                            min_p = val
                        else:
                            max_p = val
                except (InvalidOperation, ValueError):
                    pass

        in_stock_only = request.query_params.get("in_stock_only") == "true"

        all_listings = list(qs)
        inv_map, branch_map = services.get_listing_branch_inventory_map(all_listings)
        eligible = _filter_listings_in_memory_price_and_stock(
            all_listings, inv_map, branch_map, min_p, max_p, in_stock_only
        )

        paginator = InventoryPagination()
        page = paginator.paginate_queryset(eligible, request, view=self)
        data = [
            serialize_listing_dict(
                lst,
                inv_map,
                branch_map.get(lst.id),
                public_only=True,
                request=request,
            )
            for lst in page
        ]
        return paginator.get_paginated_response(data)


class PublicMarketplaceProductDetailView(APIView):
    permission_classes = [AllowAny]

    def get(self, request, listing_id):
        listing = get_object_or_404(services.public_listings_queryset(), pk=listing_id)
        inv_map, branch_map = services.get_listing_branch_inventory_map([listing])
        payload = serialize_listing_dict(
            listing,
            inv_map,
            branch_map.get(listing.id),
            public_only=True,
            request=request,
        )
        if not payload["variant_offers"]:
            return Response({"detail": "Listing is unavailable."}, status=status.HTTP_404_NOT_FOUND)
        return Response(payload, status=status.HTTP_200_OK)


class SellerMarketplaceSettingsView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id):
        return Response(services.get_shop_marketplace_settings_payload(request.shop), status=status.HTTP_200_OK)

    def patch(self, request, shop_id):
        serializer = ShopMarketplaceSettingsUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payload = services.update_shop_marketplace_settings(
            request.shop.id,
            request.user,
            serializer.validated_data,
        )
        return Response(payload, status=status.HTTP_200_OK)


class SellerMarketplaceListingListCreateView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id):
        qs = (
            MarketplaceListing.objects.filter(shop=request.shop)
            .select_related(
                "shop",
                "shop__marketplace_settings",
                "shop__marketplace_settings__default_fulfillment_branch",
                "product",
                "product__category",
            )
            .prefetch_related("product__images", "variant_offers__variant")
            .order_by("-featured_rank", "-updated_at")
        )
        status_param = (request.query_params.get("status") or "").strip().upper()
        if status_param:
            qs = qs.filter(status=status_param)
        search = (request.query_params.get("search") or "").strip()
        if search:
            qs = qs.filter(
                Q(title_override__icontains=search)
                | Q(product__name__icontains=search)
                | Q(product__product_code__icontains=search)
            )
        paginator = InventoryPagination()
        page = paginator.paginate_queryset(qs, request, view=self)
        inv_map, branch_map = services.get_listing_branch_inventory_map(page)
        data = [
            serialize_listing_dict(lst, inv_map, branch_map.get(lst.id), public_only=False, request=request)
            for lst in page
        ]
        return paginator.get_paginated_response(data)

    def post(self, request, shop_id):
        serializer = SellerMarketplaceListingCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        listing = services.create_marketplace_listing(
            request.shop.id,
            request.user,
            serializer.validated_data,
        )
        listing = (
            MarketplaceListing.objects.select_related(
                "shop",
                "shop__marketplace_settings",
                "shop__marketplace_settings__default_fulfillment_branch",
                "product",
                "product__category",
            )
            .prefetch_related("product__images", "variant_offers__variant")
            .get(pk=listing.pk)
        )
        inv_map, branch_map = services.get_listing_branch_inventory_map([listing])
        return Response(
            serialize_listing_dict(
                listing,
                inv_map,
                branch_map.get(listing.id),
                public_only=False,
                request=request,
            ),
            status=status.HTTP_201_CREATED,
        )


class SellerMarketplaceListingDetailView(APIView):
    def get_permissions(self):
        if self.request.method in permissions.SAFE_METHODS:
            return [IsAuthenticated(), CanAccessShop()]
        return [IsAuthenticated(), CanManageShop()]

    def get(self, request, shop_id, listing_id):
        listing = get_object_or_404(
            MarketplaceListing.objects.filter(shop=request.shop)
            .select_related(
                "shop",
                "shop__marketplace_settings",
                "shop__marketplace_settings__default_fulfillment_branch",
                "product",
                "product__category",
            )
            .prefetch_related("product__images", "variant_offers__variant"),
            pk=listing_id,
        )
        inv_map, branch_map = services.get_listing_branch_inventory_map([listing])
        return Response(
            serialize_listing_dict(
                listing,
                inv_map,
                branch_map.get(listing.id),
                public_only=False,
                request=request,
            ),
            status=status.HTTP_200_OK,
        )

    def patch(self, request, shop_id, listing_id):
        serializer = SellerMarketplaceListingUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        listing = services.update_marketplace_listing(
            request.shop.id,
            listing_id,
            request.user,
            serializer.validated_data,
        )
        listing = (
            MarketplaceListing.objects.select_related(
                "shop",
                "shop__marketplace_settings",
                "shop__marketplace_settings__default_fulfillment_branch",
                "product",
                "product__category",
            )
            .prefetch_related("product__images", "variant_offers__variant")
            .get(pk=listing.pk)
        )
        inv_map, branch_map = services.get_listing_branch_inventory_map([listing])
        return Response(
            serialize_listing_dict(
                listing,
                inv_map,
                branch_map.get(listing.id),
                public_only=False,
                request=request,
            ),
            status=status.HTTP_200_OK,
        )


class _SellerListingTransitionView(APIView):
    permission_classes = [IsAuthenticated, CanManageShop]
    target_status = None

    def post(self, request, shop_id, listing_id):
        listing = services.transition_marketplace_listing_status(
            request.shop.id,
            listing_id,
            request.user,
            self.target_status,
        )
        listing = (
            MarketplaceListing.objects.select_related(
                "shop",
                "shop__marketplace_settings",
                "shop__marketplace_settings__default_fulfillment_branch",
                "product",
                "product__category",
            )
            .prefetch_related("product__images", "variant_offers__variant")
            .get(pk=listing.pk)
        )
        inv_map, branch_map = services.get_listing_branch_inventory_map([listing])
        return Response(
            serialize_listing_dict(
                listing,
                inv_map,
                branch_map.get(listing.id),
                public_only=False,
                request=request,
            ),
            status=status.HTTP_200_OK,
        )


class SellerListingPublishView(_SellerListingTransitionView):
    target_status = MarketplaceListingStatus.PUBLISHED


class SellerListingPauseView(_SellerListingTransitionView):
    target_status = MarketplaceListingStatus.PAUSED


class SellerListingArchiveView(_SellerListingTransitionView):
    target_status = MarketplaceListingStatus.ARCHIVED
