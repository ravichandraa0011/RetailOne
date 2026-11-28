from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.catalog.models import Product, ProductStatus, ProductVariant
from apps.inventory.models import BranchInventory
from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchStatus,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from .models import (
    MarketplaceListing,
    MarketplaceListingStatus,
    MarketplaceListingVariant,
    ShopMarketplaceSettings,
)


def _quantize_valid_price(raw_price, field_name="price") -> Decimal:
    if raw_price is None:
        raise ValidationError({field_name: "A valid price greater than zero is required."})
    try:
        d = Decimal(str(raw_price))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError({field_name: "Price must be a valid decimal."}) from exc
    if not d.is_finite() or d <= Decimal("0.00"):
        raise ValidationError({field_name: "Price must be finite and strictly greater than 0."})
    return d.quantize(Decimal("0.01"))


def resolve_effective_variant_price(offer: MarketplaceListingVariant) -> Decimal:
    """
    Resolve authoritative price using precedence:
    1. MarketplaceListingVariant.marketplace_price
    2. ProductVariant.price_override
    3. Product.base_price
    Raises ValidationError when missing, non-finite, zero, or negative.
    """
    for candidate in (
        offer.marketplace_price,
        offer.variant.price_override,
        offer.listing.product.base_price,
    ):
        if candidate is not None:
            return _quantize_valid_price(candidate, "price")
    raise ValidationError(
        {"price": f"SKU '{offer.variant.sku}' has no valid price (listing override, variant price, or base price)."}
    )


def resolve_effective_fulfillment_branch(shop: Shop):
    """
    Return the shop's single configured default fulfillment branch if set and ACTIVE,
    falling back to the shop's primary ACTIVE branch when settings have not yet persisted one.
    """
    settings_obj = getattr(shop, "marketplace_settings", None)
    if settings_obj is None:
        settings_obj = ShopMarketplaceSettings.objects.filter(shop=shop).select_related("default_fulfillment_branch").first()
    if settings_obj is not None:
        if settings_obj.default_fulfillment_branch_id is None:
            return shop.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).first()
        branch = settings_obj.default_fulfillment_branch
        if branch and branch.shop_id == shop.id and branch.status == BranchStatus.ACTIVE:
            return branch
        return None
    return shop.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).first()


def _assert_can_manage_shop_locked(shop: Shop, actor):
    if not shop.organization.is_active:
        raise PermissionDenied("Organization is inactive.")
    if shop.status != ShopStatus.ACTIVE:
        raise PermissionDenied("Marketplace management requires an ACTIVE shop.")
    org_mem = OrganizationMembership.objects.filter(
        organization=shop.organization,
        user=actor,
        status=MembershipStatus.ACTIVE,
    ).first()
    if not org_mem:
        raise PermissionDenied("Active organization membership required.")
    if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return
    shop_mem = ShopMembership.objects.filter(
        shop=shop,
        organization_membership=org_mem,
        status=AssignmentStatus.ACTIVE,
    ).first()
    if shop_mem and (
        shop_mem.role == ShopRole.SHOP_OWNER
        or (shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES)
    ):
        return
    raise PermissionDenied("Shop Manager (ALL_BRANCHES), Shop Owner, or Org Owner/Admin required.")


def _get_or_create_settings_locked(shop: Shop, actor) -> ShopMarketplaceSettings:
    settings_obj = ShopMarketplaceSettings.objects.select_for_update().filter(shop=shop).first()
    if settings_obj is not None:
        return settings_obj
    primary = shop.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).first()
    return ShopMarketplaceSettings.objects.create(
        shop=shop,
        default_fulfillment_branch=primary,
        accepts_delivery=True,
        accepts_pickup=True,
        accepts_cod=True,
        accepts_pay_at_pickup=True,
        updated_by=actor,
    )


def get_shop_marketplace_settings_payload(shop: Shop) -> dict:
    settings_obj = (
        ShopMarketplaceSettings.objects.filter(shop=shop)
        .select_related("default_fulfillment_branch")
        .first()
    )
    if settings_obj is not None:
        branch = settings_obj.default_fulfillment_branch
        return {
            "shop": str(shop.id),
            "is_marketplace_enabled": shop.is_marketplace_enabled,
            "default_fulfillment_branch": str(branch.id) if branch else None,
            "default_fulfillment_branch_name": branch.name if branch else None,
            "default_fulfillment_branch_code": branch.code if branch else None,
            "default_fulfillment_branch_status": branch.status if branch else None,
            "accepts_delivery": settings_obj.accepts_delivery,
            "accepts_pickup": settings_obj.accepts_pickup,
            "accepts_cod": settings_obj.accepts_cod,
            "accepts_pay_at_pickup": settings_obj.accepts_pay_at_pickup,
            "accepts_online_payment": settings_obj.accepts_online_payment,
            "public_tagline": settings_obj.public_tagline,
            "updated_at": settings_obj.updated_at.isoformat(),
        }
    primary = shop.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).first()
    return {
        "shop": str(shop.id),
        "is_marketplace_enabled": shop.is_marketplace_enabled,
        "default_fulfillment_branch": str(primary.id) if primary else None,
        "default_fulfillment_branch_name": primary.name if primary else None,
        "default_fulfillment_branch_code": primary.code if primary else None,
        "default_fulfillment_branch_status": primary.status if primary else None,
        "accepts_delivery": True,
        "accepts_pickup": True,
        "accepts_cod": True,
        "accepts_pay_at_pickup": True,
        "accepts_online_payment": True,
        "public_tagline": "",
        "updated_at": shop.updated_at.isoformat(),
    }


def update_shop_marketplace_settings(shop_id, actor, validated_data: dict) -> dict:
    with transaction.atomic():
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        _assert_can_manage_shop_locked(shop, actor)
        settings_obj = _get_or_create_settings_locked(shop, actor)

        if "default_fulfillment_branch_id" in validated_data:
            branch_id = validated_data["default_fulfillment_branch_id"]
            if branch_id is None:
                raise ValidationError({"default_fulfillment_branch_id": "A default fulfillment branch is required."})
            branch = Branch.objects.select_for_update().filter(pk=branch_id, shop=shop).first()
            if not branch:
                raise ValidationError({"default_fulfillment_branch_id": "Branch does not belong to this shop."})
            if branch.status != BranchStatus.ACTIVE:
                raise ValidationError({"default_fulfillment_branch_id": "Default fulfillment branch must be ACTIVE."})
            settings_obj.default_fulfillment_branch = branch
        elif settings_obj.default_fulfillment_branch_id is None:
            primary = shop.branches.filter(is_primary=True, status=BranchStatus.ACTIVE).first()
            if primary:
                settings_obj.default_fulfillment_branch = primary

        for field in (
            "accepts_delivery",
            "accepts_pickup",
            "accepts_cod",
            "accepts_pay_at_pickup",
            "accepts_online_payment",
            "public_tagline",
        ):
            if field in validated_data:
                setattr(settings_obj, field, validated_data[field])

        if settings_obj.accepts_delivery and not settings_obj.accepts_cod:
            raise ValidationError({"accepts_cod": "Delivery requires Cash on Delivery (accepts_cod=true) in Phase 9."})
        if settings_obj.accepts_pickup and not settings_obj.accepts_pay_at_pickup:
            raise ValidationError(
                {"accepts_pay_at_pickup": "Pickup requires Pay at Pickup (accepts_pay_at_pickup=true) in Phase 9."}
            )
        if not (
            (settings_obj.accepts_delivery and settings_obj.accepts_cod)
            or (settings_obj.accepts_pickup and settings_obj.accepts_pay_at_pickup)
        ):
            raise ValidationError("At least one valid fulfillment and payment option must remain enabled.")

        if settings_obj.default_fulfillment_branch_id is None:
            raise ValidationError({"default_fulfillment_branch_id": "An ACTIVE default fulfillment branch is required."})
        if settings_obj.default_fulfillment_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"default_fulfillment_branch_id": "Default fulfillment branch must be ACTIVE."})

        settings_obj.updated_by = actor
        settings_obj.full_clean()
        settings_obj.save()
        return get_shop_marketplace_settings_payload(shop)


def _sync_listing_variant_offers(listing: MarketplaceListing, raw_offers: list | None, create_missing=False):
    product = listing.product
    existing_offers = {
        off.variant_id: off
        for off in MarketplaceListingVariant.objects.select_for_update().filter(listing=listing).select_related("variant")
    }
    product_variants = {
        v.id: v
        for v in ProductVariant.objects.filter(product=product, shop=listing.shop).order_by("sku")
    }

    if raw_offers is not None:
        seen = set()
        for entry in raw_offers:
            vid = entry["variant_id"]
            if vid in seen:
                raise ValidationError({"variant_offers": f"Duplicate variant_id '{vid}'."})
            seen.add(vid)
            v = product_variants.get(vid)
            if v is None:
                raise ValidationError(
                    {"variant_offers": f"Variant '{vid}' does not belong to product '{product.id}' in this shop."}
                )
            mkt_price = entry.get("marketplace_price", None)
            if "marketplace_price" in entry and mkt_price is not None:
                mkt_price = _quantize_valid_price(mkt_price, "marketplace_price")
            max_qty = entry.get("max_qty_per_order", 10)
            is_listed = entry.get("is_listed", True)

            offer = existing_offers.get(vid)
            if offer is None:
                offer = MarketplaceListingVariant(
                    listing=listing,
                    variant=v,
                    is_listed=is_listed,
                    marketplace_price=mkt_price if "marketplace_price" in entry else None,
                    max_qty_per_order=max_qty,
                )
            else:
                if "is_listed" in entry:
                    offer.is_listed = is_listed
                if "marketplace_price" in entry:
                    offer.marketplace_price = mkt_price
                if "max_qty_per_order" in entry:
                    offer.max_qty_per_order = max_qty
            offer.full_clean()
            offer.save()
            existing_offers[vid] = offer

    if create_missing:
        for vid, v in product_variants.items():
            if vid not in existing_offers:
                offer = MarketplaceListingVariant(
                    listing=listing,
                    variant=v,
                    is_listed=v.is_active,
                    marketplace_price=None,
                    max_qty_per_order=10,
                )
                offer.full_clean()
                offer.save()


def create_marketplace_listing(shop_id, actor, validated_data: dict) -> MarketplaceListing:
    with transaction.atomic():
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        _assert_can_manage_shop_locked(shop, actor)

        product = Product.objects.select_for_update().filter(pk=validated_data["product_id"], shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product does not belong to this shop."})
        if product.status == ProductStatus.ARCHIVED:
            raise ValidationError({"product_id": "Archived products cannot be listed on the marketplace."})
        if MarketplaceListing.objects.filter(product=product).exists():
            raise ValidationError({"product_id": "A marketplace listing already exists for this product."})

        listing = MarketplaceListing(
            shop=shop,
            product=product,
            status=MarketplaceListingStatus.DRAFT,
            title_override=(validated_data.get("title_override") or "").strip(),
            description_override=(validated_data.get("description_override") or "").strip(),
            featured_rank=validated_data.get("featured_rank", 0),
            created_by=actor,
            updated_by=actor,
        )
        listing.full_clean()
        listing.save()

        raw_offers = validated_data.get("variant_offers")
        _sync_listing_variant_offers(listing, raw_offers, create_missing=raw_offers is None)
        return listing


def _validate_listing_publishable_locked(listing: MarketplaceListing):
    shop = listing.shop
    if shop.status != ShopStatus.ACTIVE or not shop.is_marketplace_enabled:
        raise ValidationError(
            {"listing": "Shop must be ACTIVE with marketplace participation enabled before publishing listings."}
        )
    branch = resolve_effective_fulfillment_branch(shop)
    if branch is None or branch.status != BranchStatus.ACTIVE or branch.shop_id != shop.id:
        raise ValidationError(
            {"listing": "Shop must have an ACTIVE default fulfillment branch configured before publishing listings."}
        )
    if listing.product.status != ProductStatus.ACTIVE:
        raise ValidationError({"listing": "Underlying catalog product must be ACTIVE before publishing."})

    offers = list(
        MarketplaceListingVariant.objects.filter(listing=listing, is_listed=True)
        .select_related("variant", "listing__product")
    )
    active_priced = [off for off in offers if off.variant.is_active]
    if not active_priced:
        raise ValidationError(
            {"listing": "At least one listed active product variant is required before publishing."}
        )
    for off in active_priced:
        resolve_effective_variant_price(off)


def update_marketplace_listing(shop_id, listing_id, actor, validated_data: dict) -> MarketplaceListing:
    with transaction.atomic():
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        _assert_can_manage_shop_locked(shop, actor)

        listing = get_object_or_404(
            MarketplaceListing.objects.select_for_update().select_related("shop", "product"),
            pk=listing_id,
            shop=shop,
        )
        if listing.status == MarketplaceListingStatus.ARCHIVED:
            raise ValidationError({"listing": "Archived marketplace listings cannot be edited."})

        if "title_override" in validated_data:
            listing.title_override = (validated_data["title_override"] or "").strip()
        if "description_override" in validated_data:
            listing.description_override = (validated_data["description_override"] or "").strip()
        if "featured_rank" in validated_data:
            listing.featured_rank = validated_data["featured_rank"]
        listing.updated_by = actor
        listing.full_clean()
        listing.save()

        if "variant_offers" in validated_data:
            _sync_listing_variant_offers(listing, validated_data["variant_offers"], create_missing=False)

        if listing.status == MarketplaceListingStatus.PUBLISHED:
            _validate_listing_publishable_locked(listing)
        return listing


def transition_marketplace_listing_status(shop_id, listing_id, actor, target_status: str) -> MarketplaceListing:
    with transaction.atomic():
        shop = Shop.objects.select_for_update().select_related("organization").get(pk=shop_id)
        _assert_can_manage_shop_locked(shop, actor)

        listing = get_object_or_404(
            MarketplaceListing.objects.select_for_update().select_related("shop", "product"),
            pk=listing_id,
            shop=shop,
        )

        if target_status == MarketplaceListingStatus.PUBLISHED:
            if listing.status not in (MarketplaceListingStatus.DRAFT, MarketplaceListingStatus.PAUSED):
                raise ValidationError({"status": f"Cannot publish listing from status '{listing.status}'."})
            _get_or_create_settings_locked(shop, actor)
            _sync_listing_variant_offers(listing, None, create_missing=True)
            _validate_listing_publishable_locked(listing)
            listing.status = MarketplaceListingStatus.PUBLISHED
            if listing.published_at is None:
                listing.published_at = timezone.now()
        elif target_status == MarketplaceListingStatus.PAUSED:
            if listing.status != MarketplaceListingStatus.PUBLISHED:
                raise ValidationError({"status": f"Cannot pause listing from status '{listing.status}'."})
            listing.status = MarketplaceListingStatus.PAUSED
        elif target_status == MarketplaceListingStatus.ARCHIVED:
            if listing.status == MarketplaceListingStatus.ARCHIVED:
                raise ValidationError({"status": "Listing is already ARCHIVED."})
            listing.status = MarketplaceListingStatus.ARCHIVED
        else:
            raise ValidationError({"status": "Unsupported listing transition."})

        listing.updated_by = actor
        listing.save(update_fields=["status", "published_at", "updated_by", "updated_at"])
        return listing


def public_eligible_shops_queryset(mall_slug: str | None = None):
    """Shops that are ACTIVE, opted into marketplace, and have an ACTIVE default fulfillment branch."""
    has_configured_active = Q(
        marketplace_settings__isnull=False,
        marketplace_settings__default_fulfillment_branch__status=BranchStatus.ACTIVE,
        marketplace_settings__default_fulfillment_branch__shop=OuterRef("pk"),
    )
    has_primary_fallback = Q(
        marketplace_settings__isnull=True,
        branches__is_primary=True,
        branches__status=BranchStatus.ACTIVE,
    )
    valid_settings_shops = Shop.objects.filter(
        pk=OuterRef("pk"),
        organization__is_active=True,
        status=ShopStatus.ACTIVE,
        is_marketplace_enabled=True,
    ).filter(has_configured_active | has_primary_fallback)
    qs = (
        Shop.objects.filter(
            organization__is_active=True,
            status=ShopStatus.ACTIVE,
            is_marketplace_enabled=True,
        )
        .filter(Exists(valid_settings_shops))
        .select_related("marketplace_settings", "marketplace_settings__default_fulfillment_branch")
        .order_by("name")
    )
    clean_mall_slug = (mall_slug or "").strip()
    if clean_mall_slug:
        from apps.malls.models import MallLease, MallLeaseStatus, MallStatus, MallUnitStatus

        base_lease_q = dict(
            mall__slug=clean_mall_slug,
            mall__status=MallStatus.ACTIVE,
            mall__is_public_directory_enabled=True,
            mall__organization__is_active=True,
            status=MallLeaseStatus.ACTIVE,
            unit__status=MallUnitStatus.OCCUPIED,
            shop_id=OuterRef("pk"),
            branch__status=BranchStatus.ACTIVE,
        )
        configured_branch_match = Exists(
            MallLease.objects.filter(
                branch_id=OuterRef("marketplace_settings__default_fulfillment_branch_id"),
                **base_lease_q,
            )
        )
        primary_branch_match = Exists(
            MallLease.objects.filter(
                branch__is_primary=True,
                **base_lease_q,
            )
        )
        qs = qs.filter(
            Q(marketplace_settings__default_fulfillment_branch__isnull=False) & configured_branch_match
            | Q(marketplace_settings__default_fulfillment_branch__isnull=True) & primary_branch_match
        )
    return qs


def public_listings_queryset(mall_slug: str | None = None):
    eligible_shops = public_eligible_shops_queryset(mall_slug=mall_slug).values("pk")
    active_offer_subq = MarketplaceListingVariant.objects.filter(
        listing_id=OuterRef("pk"),
        is_listed=True,
        variant__is_active=True,
    )
    return (
        MarketplaceListing.objects.filter(
            status=MarketplaceListingStatus.PUBLISHED,
            shop_id__in=eligible_shops,
            product__status=ProductStatus.ACTIVE,
        )
        .filter(Exists(active_offer_subq))
        .select_related(
            "shop",
            "shop__marketplace_settings",
            "shop__marketplace_settings__default_fulfillment_branch",
            "product",
            "product__category",
        )
        .prefetch_related("product__images", "variant_offers__variant")
        .order_by("-featured_rank", "-published_at", "product__name")
    )


def get_listing_branch_inventory_map(listings) -> dict:
    """Bulk-fetch BranchInventory (on_hand, reserved) for each listing's fulfillment branch."""
    branch_ids = set()
    variant_ids = set()
    listing_branch = {}
    for lst in listings:
        br = resolve_effective_fulfillment_branch(lst.shop)
        if br is not None:
            listing_branch[lst.id] = br.id
            branch_ids.add(br.id)
            for off in lst.variant_offers.all():
                variant_ids.add(off.variant_id)
    if not branch_ids or not variant_ids:
        return {}, listing_branch
    invs = BranchInventory.objects.filter(branch_id__in=branch_ids, variant_id__in=variant_ids)
    return {(inv.branch_id, inv.variant_id): inv for inv in invs}, listing_branch
