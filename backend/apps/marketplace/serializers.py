from decimal import Decimal

from rest_framework import serializers

from apps.marketplace import services
from .models import MarketplaceListing, MarketplaceListingStatus, MarketplaceListingVariant


class ShopMarketplaceSettingsUpdateSerializer(serializers.Serializer):
    default_fulfillment_branch_id = serializers.UUIDField(required=False, allow_null=False)
    accepts_delivery = serializers.BooleanField(required=False)
    accepts_pickup = serializers.BooleanField(required=False)
    accepts_cod = serializers.BooleanField(required=False)
    accepts_pay_at_pickup = serializers.BooleanField(required=False)
    accepts_online_payment = serializers.BooleanField(required=False)
    public_tagline = serializers.CharField(max_length=255, required=False, allow_blank=True)


class ListingVariantOfferInputSerializer(serializers.Serializer):
    variant_id = serializers.UUIDField(required=True)
    is_listed = serializers.BooleanField(required=False, default=True)
    marketplace_price = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    max_qty_per_order = serializers.IntegerField(min_value=1, max_value=100, required=False, default=10)


class SellerMarketplaceListingCreateSerializer(serializers.Serializer):
    product_id = serializers.UUIDField(required=True)
    title_override = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    description_override = serializers.CharField(required=False, allow_blank=True, default="")
    featured_rank = serializers.IntegerField(min_value=0, required=False, default=0)
    variant_offers = ListingVariantOfferInputSerializer(many=True, required=False)


class SellerMarketplaceListingUpdateSerializer(serializers.Serializer):
    title_override = serializers.CharField(max_length=255, required=False, allow_blank=True)
    description_override = serializers.CharField(required=False, allow_blank=True)
    featured_rank = serializers.IntegerField(min_value=0, required=False)
    variant_offers = ListingVariantOfferInputSerializer(many=True, required=False)


def serialize_public_shop(shop, request=None) -> dict:
    payload = services.get_shop_marketplace_settings_payload(shop)
    return {
        "id": str(shop.id),
        "name": shop.name,
        "slug": shop.slug,
        "code": shop.code,
        "shop_type": shop.shop_type,
        "description": shop.description,
        "currency": shop.currency,
        "public_tagline": payload["public_tagline"],
        "accepts_delivery": payload["accepts_delivery"],
        "accepts_pickup": payload["accepts_pickup"],
        "accepts_cod": payload["accepts_cod"],
        "accepts_pay_at_pickup": payload["accepts_pay_at_pickup"],
        "accepts_online_payment": payload["accepts_online_payment"],
        "fulfillment_branch_name": payload["default_fulfillment_branch_name"],
    }


def _primary_image_url(product, request=None):
    images = list(product.images.all())
    if not images:
        return None
    images.sort(key=lambda im: (not im.is_primary, im.display_order, im.created_at))
    url = images[0].image.url
    return request.build_absolute_uri(url) if request else url


def serialize_listing_dict(
    listing: MarketplaceListing,
    inv_map: dict,
    branch_id,
    *,
    public_only=False,
    request=None,
) -> dict:
    offers = list(listing.variant_offers.all())
    offers.sort(key=lambda o: o.variant.sku)

    serialized_offers = []
    min_price = None
    max_price = None
    total_available = 0

    for off in offers:
        if public_only and (not off.is_listed or not off.variant.is_active):
            continue
        effective_price = None
        try:
            effective_price = services.resolve_effective_variant_price(off)
        except Exception:
            if public_only:
                continue

        inv = inv_map.get((branch_id, off.variant_id)) if branch_id else None
        avail = inv.available if inv is not None else 0
        if avail < 0:
            avail = 0

        if effective_price is not None and off.is_listed and off.variant.is_active:
            if min_price is None or effective_price < min_price:
                min_price = effective_price
            if max_price is None or effective_price > max_price:
                max_price = effective_price
        if off.is_listed and off.variant.is_active:
            total_available += avail

        entry = {
            "id": str(off.id),
            "variant_id": str(off.variant_id),
            "sku": off.variant.sku,
            "size": off.variant.size,
            "color": off.variant.color,
            "is_active": off.variant.is_active,
            "is_listed": off.is_listed,
            "marketplace_price": str(off.marketplace_price) if off.marketplace_price is not None else None,
            "variant_price_override": str(off.variant.price_override) if off.variant.price_override is not None else None,
            "effective_price": str(effective_price) if effective_price is not None else None,
            "max_qty_per_order": off.max_qty_per_order,
            "available_qty": avail,
            "in_stock": avail > 0,
        }
        if not public_only:
            entry["on_hand"] = inv.on_hand if inv is not None else 0
            entry["reserved"] = inv.reserved if inv is not None else 0
        serialized_offers.append(entry)

    settings_payload = services.get_shop_marketplace_settings_payload(listing.shop)
    images = [
        {
            "id": str(im.id),
            "url": request.build_absolute_uri(im.image.url) if request else im.image.url,
            "alt_text": im.alt_text,
            "photo_type": im.photo_type,
            "variant_id": str(im.variant_id) if im.variant_id else None,
            "is_primary": im.is_primary,
            "display_order": im.display_order,
        }
        for im in sorted(listing.product.images.all(), key=lambda x: (not x.is_primary, x.display_order, x.created_at))
    ]

    data = {
        "id": str(listing.id),
        "shop_id": str(listing.shop_id),
        "shop_name": listing.shop.name,
        "shop_slug": listing.shop.slug,
        "shop_currency": listing.shop.currency,
        "product_id": str(listing.product_id),
        "product_code": listing.product.product_code,
        "product_name": listing.product.name,
        "product_status": listing.product.status,
        "brand": listing.product.brand,
        "category_name": listing.product.category.name if listing.product.category else None,
        "gender_audience": listing.product.gender_audience,
        "fabric": listing.product.fabric,
        "fit": listing.product.fit,
        "title": listing.display_title,
        "title_override": listing.title_override,
        "description": listing.display_description,
        "description_override": listing.description_override,
        "base_price": str(listing.product.base_price) if listing.product.base_price is not None else None,
        "min_price": str(min_price) if min_price is not None else None,
        "max_price": str(max_price) if max_price is not None else None,
        "total_available_qty": total_available,
        "in_stock": total_available > 0,
        "primary_image_url": _primary_image_url(listing.product, request=request),
        "images": images,
        "status": listing.status,
        "featured_rank": listing.featured_rank,
        "published_at": listing.published_at.isoformat() if listing.published_at else None,
        "accepts_delivery": settings_payload["accepts_delivery"],
        "accepts_pickup": settings_payload["accepts_pickup"],
        "accepts_cod": settings_payload["accepts_cod"],
        "accepts_pay_at_pickup": settings_payload["accepts_pay_at_pickup"],
        "accepts_online_payment": settings_payload["accepts_online_payment"],
        "variant_offers": serialized_offers,
        "created_at": listing.created_at.isoformat(),
        "updated_at": listing.updated_at.isoformat(),
    }
    if not public_only:
        data["fulfillment_branch_id"] = str(branch_id) if branch_id else None
        data["is_marketplace_enabled"] = listing.shop.is_marketplace_enabled
    return data
