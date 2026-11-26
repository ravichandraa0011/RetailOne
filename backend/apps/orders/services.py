import hashlib
import json
import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.catalog.models import Product, ProductStatus, ProductVariant
from apps.inventory import services as inv_services
from apps.inventory.models import BranchInventory
from apps.marketplace import services as mkt_services
from apps.notifications import events as notif_events
from apps.marketplace.models import (
    MarketplaceListing,
    MarketplaceListingStatus,
    MarketplaceListingVariant,
    ShopMarketplaceSettings,
)
from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchRole,
    BranchStatus,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import _check_tampered_headers, get_effective_branch_role
from .models import (
    BuyerOrderOperation,
    BuyerOrderOperationType,
    Cart,
    CartItem,
    FulfillmentType,
    MarketplaceOrder,
    MarketplaceOrderCounter,
    MarketplaceOrderStatus,
    MarketplacePaymentMethodSummary,
    OrderActorRole,
    OrderPaymentMethod,
    OrderPaymentStatus,
    OrderStatusHistory,
    ShopOrder,
    ShopOrderCounter,
    ShopOrderItem,
    ShopOrderOperation,
    ShopOrderOperationType,
    ShopOrderStatus,
)


class OrderOperationIntegrityError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Order operation state inconsistency detected."
    default_code = "order_operation_integrity_error"


SELLER_ACTION_CONFIG = {
    "confirm": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_CONFIRM,
        "from_statuses": {ShopOrderStatus.PLACED},
        "to_status": ShopOrderStatus.CONFIRMED,
        "fulfillment_filter": None,
        "manager_only": False,
        "stock_action": None,
    },
    "pack": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_PACK,
        "from_statuses": {ShopOrderStatus.CONFIRMED},
        "to_status": ShopOrderStatus.PACKED,
        "fulfillment_filter": None,
        "manager_only": False,
        "stock_action": None,
    },
    "ready_for_pickup": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_READY_PICKUP,
        "from_statuses": {ShopOrderStatus.PACKED},
        "to_status": ShopOrderStatus.READY_FOR_PICKUP,
        "fulfillment_filter": FulfillmentType.PICKUP,
        "manager_only": False,
        "stock_action": None,
    },
    "dispatch": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_DISPATCH,
        "from_statuses": {ShopOrderStatus.PACKED},
        "to_status": ShopOrderStatus.DISPATCHED,
        "fulfillment_filter": FulfillmentType.DELIVERY,
        "manager_only": False,
        "stock_action": "fulfill",
    },
    "deliver": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_DELIVER,
        "from_statuses": {ShopOrderStatus.DISPATCHED},
        "to_status": ShopOrderStatus.DELIVERED,
        "fulfillment_filter": FulfillmentType.DELIVERY,
        "manager_only": False,
        "stock_action": None,
    },
    "complete": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_COMPLETE,
        "from_statuses": {ShopOrderStatus.READY_FOR_PICKUP, ShopOrderStatus.DELIVERED},
        "to_status": ShopOrderStatus.COMPLETED,
        "fulfillment_filter": None,
        "manager_only": False,
        "stock_action": "fulfill_if_pickup",
    },
    "cancel": {
        "op_type": ShopOrderOperationType.SHOP_ORDER_CANCEL,
        "from_statuses": {
            ShopOrderStatus.PLACED,
            ShopOrderStatus.CONFIRMED,
            ShopOrderStatus.PACKED,
            ShopOrderStatus.READY_FOR_PICKUP,
        },
        "to_status": ShopOrderStatus.CANCELLED_BY_SELLER,
        "fulfillment_filter": None,
        "manager_only": True,
        "stock_action": "release",
    },
}


BUYER_CANCELLABLE_STATUSES = {ShopOrderStatus.PLACED, ShopOrderStatus.CONFIRMED}
CANCELLED_STATUSES = {ShopOrderStatus.CANCELLED_BY_BUYER, ShopOrderStatus.CANCELLED_BY_SELLER}
PROGRESSED_STATUSES = {
    ShopOrderStatus.CONFIRMED,
    ShopOrderStatus.PACKED,
    ShopOrderStatus.READY_FOR_PICKUP,
    ShopOrderStatus.DISPATCHED,
    ShopOrderStatus.DELIVERED,
}


def _compute_order_request_hash(scope_key: str, scope_id, op_type: str, action: str, mkt_order_id, shop_order_id, payload: dict) -> str:
    envelope = {
        "scope": scope_key,
        "scope_id": str(uuid.UUID(str(scope_id))),
        "operation_type": str(op_type),
        "action": str(action),
        "marketplace_order_id": str(uuid.UUID(str(mkt_order_id))) if mkt_order_id else None,
        "shop_order_id": str(uuid.UUID(str(shop_order_id))) if shop_order_id else None,
        "payload": payload,
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _format_branch_address(branch: Branch) -> str:
    parts = [
        branch.address_line1,
        branch.address_line2,
        branch.city,
        branch.state,
        branch.postal_code,
        branch.country,
    ]
    return ", ".join(p.strip() for p in parts if p and p.strip())


def serialize_shop_order_dict(shop_order: ShopOrder, items=None, history=None) -> dict:
    item_list = list(items if items is not None else shop_order.items.all().order_by("sku_snapshot", "id"))
    history_list = list(history if history is not None else shop_order.status_history.select_related("actor").order_by("created_at", "id"))
    parent = shop_order.marketplace_order

    return {
        "id": str(shop_order.id),
        "marketplace_order_id": str(shop_order.marketplace_order_id),
        "marketplace_order_number": parent.order_number,
        "shop_id": str(shop_order.shop_id),
        "shop_name": shop_order.shop_name_snapshot,
        "fulfillment_branch_id": str(shop_order.fulfillment_branch_id),
        "branch_name": shop_order.branch_name_snapshot,
        "branch_code": shop_order.branch_code_snapshot,
        "pickup_address_snapshot": shop_order.pickup_address_snapshot,
        "order_number": shop_order.order_number,
        "fulfillment_type": shop_order.fulfillment_type,
        "payment_method": shop_order.payment_method,
        "payment_status": shop_order.payment_status,
        "status": shop_order.status,
        "currency": shop_order.currency,
        "subtotal_amount": str(shop_order.subtotal_amount),
        "total_amount": str(shop_order.total_amount),
        "buyer_name": parent.buyer_name,
        "buyer_email": parent.buyer_email,
        "buyer_phone": parent.buyer_phone,
        "shipping_address": (
            {
                "recipient_name": parent.shipping_recipient_name,
                "phone": parent.shipping_phone,
                "address_line1": parent.shipping_address_line1,
                "address_line2": parent.shipping_address_line2,
                "city": parent.shipping_city,
                "state": parent.shipping_state,
                "postal_code": parent.shipping_postal_code,
                "country": parent.shipping_country,
            }
            if shop_order.fulfillment_type == FulfillmentType.DELIVERY
            else None
        ),
        "buyer_notes": shop_order.buyer_notes,
        "seller_notes": shop_order.seller_notes,
        "cancellation_reason": shop_order.cancellation_reason,
        "can_buyer_cancel": shop_order.status in BUYER_CANCELLABLE_STATUSES,
        "items": [
            {
                "id": str(it.id),
                "listing_variant_id": str(it.listing_variant_id),
                "variant_id": str(it.variant_id),
                "allocated_branch_id": str(it.allocated_branch_id),
                "product_name": it.product_name_snapshot,
                "sku": it.sku_snapshot,
                "size": it.size_snapshot,
                "color": it.color_snapshot,
                "unit_price": str(it.unit_price),
                "quantity": it.quantity,
                "reserved_quantity": it.reserved_quantity,
                "line_total": str(it.line_total),
            }
            for it in item_list
        ],
        "status_history": [
            {
                "id": str(ev.id),
                "from_status": ev.from_status,
                "to_status": ev.to_status,
                "actor_id": str(ev.actor_id) if ev.actor_id else None,
                "actor_email": ev.actor.email if ev.actor_id else None,
                "actor_role": ev.actor_role,
                "reason": ev.reason,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in history_list
        ],
        "confirmed_at": shop_order.confirmed_at.isoformat() if shop_order.confirmed_at else None,
        "packed_at": shop_order.packed_at.isoformat() if shop_order.packed_at else None,
        "ready_for_pickup_at": shop_order.ready_for_pickup_at.isoformat() if shop_order.ready_for_pickup_at else None,
        "dispatched_at": shop_order.dispatched_at.isoformat() if shop_order.dispatched_at else None,
        "delivered_at": shop_order.delivered_at.isoformat() if shop_order.delivered_at else None,
        "completed_at": shop_order.completed_at.isoformat() if shop_order.completed_at else None,
        "cancelled_at": shop_order.cancelled_at.isoformat() if shop_order.cancelled_at else None,
        "created_at": shop_order.created_at.isoformat(),
        "updated_at": shop_order.updated_at.isoformat(),
    }


def serialize_marketplace_order_dict(mkt_order: MarketplaceOrder) -> dict:
    child_orders = list(
        mkt_order.shop_orders.select_related("marketplace_order", "shop", "fulfillment_branch")
        .prefetch_related("items", "status_history__actor")
        .order_by("created_at", "id")
    )
    return {
        "id": str(mkt_order.id),
        "order_number": mkt_order.order_number,
        "buyer_id": str(mkt_order.buyer_id),
        "status": mkt_order.status,
        "payment_method_summary": mkt_order.payment_method_summary,
        "payment_status": mkt_order.payment_status,
        "currency": mkt_order.currency,
        "subtotal_amount": str(mkt_order.subtotal_amount),
        "total_amount": str(mkt_order.total_amount),
        "shipping_fee": "0.00",
        "buyer_name": mkt_order.buyer_name,
        "buyer_email": mkt_order.buyer_email,
        "buyer_phone": mkt_order.buyer_phone,
        "shipping_address": (
            {
                "recipient_name": mkt_order.shipping_recipient_name,
                "phone": mkt_order.shipping_phone,
                "address_line1": mkt_order.shipping_address_line1,
                "address_line2": mkt_order.shipping_address_line2,
                "city": mkt_order.shipping_city,
                "state": mkt_order.shipping_state,
                "postal_code": mkt_order.shipping_postal_code,
                "country": mkt_order.shipping_country,
            }
            if mkt_order.shipping_address_line1
            else None
        ),
        "buyer_notes": mkt_order.buyer_notes,
        "shop_orders": [serialize_shop_order_dict(so) for so in child_orders],
        "placed_at": mkt_order.placed_at.isoformat(),
        "completed_at": mkt_order.completed_at.isoformat() if mkt_order.completed_at else None,
        "cancelled_at": mkt_order.cancelled_at.isoformat() if mkt_order.cancelled_at else None,
        "updated_at": mkt_order.updated_at.isoformat(),
    }


def _recompute_marketplace_order_rollup(mkt_order: MarketplaceOrder, children: list[ShopOrder], now):
    total = len(children)
    if total == 0:
        raise OrderOperationIntegrityError("MarketplaceOrder has zero child ShopOrders.")
    placed_cnt = sum(1 for c in children if c.status == ShopOrderStatus.PLACED)
    progressed_cnt = sum(1 for c in children if c.status in PROGRESSED_STATUSES)
    completed_cnt = sum(1 for c in children if c.status == ShopOrderStatus.COMPLETED)
    cancelled_cnt = sum(1 for c in children if c.status in CANCELLED_STATUSES)

    if cancelled_cnt == total:
        new_status = MarketplaceOrderStatus.CANCELLED
        if mkt_order.cancelled_at is None:
            mkt_order.cancelled_at = now
        mkt_order.completed_at = None
    elif completed_cnt == total:
        new_status = MarketplaceOrderStatus.COMPLETED
        if mkt_order.completed_at is None:
            mkt_order.completed_at = now
        mkt_order.cancelled_at = None
    elif completed_cnt >= 1 and (cancelled_cnt >= 1 or (placed_cnt + progressed_cnt) >= 1):
        new_status = MarketplaceOrderStatus.PARTIALLY_COMPLETED
        if (placed_cnt + progressed_cnt) == 0 and mkt_order.completed_at is None:
            mkt_order.completed_at = now
    elif completed_cnt == 0 and cancelled_cnt >= 1 and (placed_cnt + progressed_cnt) >= 1:
        new_status = MarketplaceOrderStatus.PARTIALLY_CANCELLED
    elif completed_cnt == 0 and cancelled_cnt == 0 and placed_cnt == total:
        new_status = MarketplaceOrderStatus.PLACED
    elif completed_cnt == 0 and cancelled_cnt == 0 and progressed_cnt >= 1:
        new_status = MarketplaceOrderStatus.IN_PROGRESS
    else:
        raise OrderOperationIntegrityError("Unhandled child status combination in parent rollup.")

    mkt_order.status = new_status
    mkt_order.save(update_fields=["status", "completed_at", "cancelled_at", "updated_at"])


def _allocate_marketplace_order_number() -> str:
    counter = MarketplaceOrderCounter.objects.select_for_update().filter(pk=1).first()
    if counter is None:
        try:
            with transaction.atomic():
                MarketplaceOrderCounter.objects.create(id=1, next_seq=1)
        except IntegrityError:
            pass
        counter = MarketplaceOrderCounter.objects.select_for_update().get(pk=1)
    seq = counter.next_seq
    counter.next_seq = seq + 1
    counter.save(update_fields=["next_seq", "updated_at"])
    return f"MKT-{seq:06d}"


def _allocate_shop_order_number(shop: Shop) -> str:
    counter = ShopOrderCounter.objects.select_for_update().filter(shop=shop).first()
    if counter is None:
        try:
            with transaction.atomic():
                ShopOrderCounter.objects.create(shop=shop, next_order_seq=1)
        except IntegrityError:
            pass
        counter = ShopOrderCounter.objects.select_for_update().get(shop=shop)
    seq = counter.next_order_seq
    counter.next_order_seq = seq + 1
    counter.save(update_fields=["next_order_seq", "updated_at"])
    return f"ORD-{seq:06d}"


# =============================================================================
# SAVEPOINT-SAFE PERSISTED IDEMPOTENCY CLAIMS
# =============================================================================


def _claim_or_replay_buyer_operation(*, buyer, op_type, key, req_hash):
    existing = BuyerOrderOperation.objects.select_for_update().filter(buyer=buyer, idempotency_key=key).first()
    if existing is not None:
        if not existing.is_finalized:
            raise OrderOperationIntegrityError("Unfinalized buyer order operation encountered.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, order, or payload."
        )

    try:
        with transaction.atomic():
            claim = BuyerOrderOperation.objects.create(
                buyer=buyer,
                operation_type=op_type,
                idempotency_key=key,
                request_hash=req_hash,
                is_finalized=False,
                actor=buyer,
            )
            return claim, None, None
    except IntegrityError:
        existing = BuyerOrderOperation.objects.select_for_update().get(buyer=buyer, idempotency_key=key)
        if not existing.is_finalized:
            raise OrderOperationIntegrityError("Concurrent buyer order operation is unfinalized.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, order, or payload."
        )


def _claim_or_replay_shop_operation(*, shop, op_type, key, req_hash, actor):
    existing = ShopOrderOperation.objects.select_for_update().filter(shop=shop, idempotency_key=key).first()
    if existing is not None:
        if not existing.is_finalized:
            raise OrderOperationIntegrityError("Unfinalized shop order operation encountered.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, order, or payload."
        )

    try:
        with transaction.atomic():
            claim = ShopOrderOperation.objects.create(
                shop=shop,
                operation_type=op_type,
                idempotency_key=key,
                request_hash=req_hash,
                is_finalized=False,
                actor=actor,
            )
            return claim, None, None
    except IntegrityError:
        existing = ShopOrderOperation.objects.select_for_update().get(shop=shop, idempotency_key=key)
        if not existing.is_finalized:
            raise OrderOperationIntegrityError("Concurrent shop order operation is unfinalized.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, order, or payload."
        )


# =============================================================================
# CONSUMER CART OPERATIONS
# =============================================================================


def _evaluate_offer_for_cart(offer: MarketplaceListingVariant):
    listing = offer.listing
    shop = listing.shop
    product = listing.product
    variant = offer.variant

    branch = mkt_services.resolve_effective_fulfillment_branch(shop)
    if shop.status != ShopStatus.ACTIVE or not shop.is_marketplace_enabled:
        return None, None, "Shop is currently unavailable on the marketplace."
    if branch is None or branch.status != BranchStatus.ACTIVE:
        return None, None, "Shop has no active fulfillment branch."
    if listing.status != MarketplaceListingStatus.PUBLISHED:
        return None, None, "Listing is no longer published."
    if not offer.is_listed or product.status != ProductStatus.ACTIVE or not variant.is_active:
        return None, None, "Product variant is inactive or unlisted."

    try:
        price = mkt_services.resolve_effective_variant_price(offer)
    except ValidationError:
        return None, None, "Product variant does not have a valid price."

    return price, branch, None


def get_buyer_cart_payload(user) -> dict:
    cart = Cart.objects.filter(user=user).first()
    if cart is None:
        return {
            "id": None,
            "groups": [],
            "subtotal_amount": "0.00",
            "total_amount": "0.00",
            "shipping_fee": "0.00",
            "item_count": 0,
            "has_unavailable_items": False,
        }

    items = list(
        CartItem.objects.filter(cart=cart)
        .select_related(
            "listing_variant",
            "listing_variant__variant",
            "listing_variant__listing",
            "listing_variant__listing__product",
            "listing_variant__listing__shop",
            "listing_variant__listing__shop__marketplace_settings",
            "listing_variant__listing__shop__marketplace_settings__default_fulfillment_branch",
        )
        .order_by("listing_variant__listing__shop__name", "created_at", "id")
    )

    branch_ids = set()
    variant_ids = set()
    resolved_branches = {}
    for ci in items:
        shop = ci.listing_variant.listing.shop
        if shop.id not in resolved_branches:
            resolved_branches[shop.id] = mkt_services.resolve_effective_fulfillment_branch(shop)
        br = resolved_branches[shop.id]
        if br is not None:
            branch_ids.add(br.id)
            variant_ids.add(ci.listing_variant.variant_id)

    inv_map = {}
    if branch_ids and variant_ids:
        for inv in BranchInventory.objects.filter(branch_id__in=branch_ids, variant_id__in=variant_ids):
            inv_map[(inv.branch_id, inv.variant_id)] = inv

    groups_map = {}
    total_amount = Decimal("0.00")
    total_qty = 0
    has_unavailable = False

    for ci in items:
        offer = ci.listing_variant
        listing = offer.listing
        shop = listing.shop
        variant = offer.variant
        price, branch, err_reason = _evaluate_offer_for_cart(offer)
        avail = 0
        if branch is not None:
            inv = inv_map.get((branch.id, variant.id))
            avail = max(0, inv.available) if inv else 0

        if err_reason is None and ci.quantity > avail:
            err_reason = f"Only {avail} unit(s) currently available."
        if err_reason is None and ci.quantity > offer.max_qty_per_order:
            err_reason = f"Maximum {offer.max_qty_per_order} unit(s) allowed per order."

        is_available = err_reason is None
        if not is_available:
            has_unavailable = True

        line_total = (price * ci.quantity) if price is not None else Decimal("0.00")
        if is_available and price is not None:
            total_amount += line_total

        total_qty += ci.quantity

        sid = str(shop.id)
        if sid not in groups_map:
            settings_payload = mkt_services.get_shop_marketplace_settings_payload(shop)
            groups_map[sid] = {
                "shop_id": sid,
                "shop_name": shop.name,
                "shop_slug": shop.slug,
                "currency": shop.currency,
                "accepts_delivery": settings_payload["accepts_delivery"],
                "accepts_pickup": settings_payload["accepts_pickup"],
                "accepts_cod": settings_payload["accepts_cod"],
                "accepts_pay_at_pickup": settings_payload["accepts_pay_at_pickup"],
                "accepts_online_payment": settings_payload["accepts_online_payment"],
                "fulfillment_branch_name": branch.name if branch else None,
                "shop_subtotal": Decimal("0.00"),
                "items": [],
            }

        if is_available and price is not None:
            groups_map[sid]["shop_subtotal"] += line_total

        groups_map[sid]["items"].append(
            {
                "id": str(ci.id),
                "listing_id": str(listing.id),
                "listing_variant_id": str(offer.id),
                "variant_id": str(variant.id),
                "product_name": listing.display_title,
                "sku": variant.sku,
                "size": variant.size,
                "color": variant.color,
                "quantity": ci.quantity,
                "unit_price": str(price) if price is not None else None,
                "line_total": str(line_total) if price is not None else None,
                "available_qty": avail,
                "max_qty_per_order": offer.max_qty_per_order,
                "is_available": is_available,
                "unavailable_reason": err_reason,
            }
        )

    groups = []
    for g in groups_map.values():
        g["shop_subtotal"] = str(g["shop_subtotal"])
        groups.append(g)

    return {
        "id": str(cart.id),
        "groups": groups,
        "subtotal_amount": str(total_amount),
        "total_amount": str(total_amount),
        "shipping_fee": "0.00",
        "item_count": total_qty,
        "has_unavailable_items": has_unavailable,
    }


def add_or_increment_cart_item(user, listing_variant_id, quantity: int) -> dict:
    if not user or not user.is_authenticated or not user.is_active:
        raise PermissionDenied("Active authenticated user required.")
    if quantity <= 0:
        raise ValidationError({"quantity": "Quantity must be at least 1."})

    with transaction.atomic():
        offer = (
            MarketplaceListingVariant.objects.select_related(
                "listing",
                "listing__product",
                "listing__shop",
                "listing__shop__marketplace_settings",
                "listing__shop__marketplace_settings__default_fulfillment_branch",
                "variant",
            )
            .filter(pk=listing_variant_id)
            .first()
        )
        if not offer:
            raise ValidationError({"listing_variant_id": "Marketplace variant offer not found."})

        price, branch, err_reason = _evaluate_offer_for_cart(offer)
        if err_reason or price is None or branch is None:
            raise ValidationError({"listing_variant_id": err_reason or "Variant is unavailable for purchase."})

        cart, _ = Cart.objects.get_or_create(user=user)
        existing = CartItem.objects.select_for_update().filter(cart=cart, listing_variant=offer).first()
        new_qty = (existing.quantity if existing else 0) + quantity
        if new_qty > offer.max_qty_per_order:
            raise ValidationError({"quantity": f"Maximum {offer.max_qty_per_order} unit(s) allowed per order."})

        inv = BranchInventory.objects.filter(branch=branch, variant=offer.variant).first()
        avail = inv.available if inv else 0
        if new_qty > avail:
            raise ValidationError({"quantity": f"Only {avail} unit(s) available for purchase."})

        if existing:
            existing.quantity = new_qty
            existing.save(update_fields=["quantity", "updated_at"])
        else:
            CartItem.objects.create(cart=cart, listing_variant=offer, quantity=new_qty)

    return get_buyer_cart_payload(user)


def update_cart_item_quantity(user, item_id, quantity: int) -> dict:
    with transaction.atomic():
        ci = (
            CartItem.objects.select_for_update()
            .select_related(
                "listing_variant",
                "listing_variant__variant",
                "listing_variant__listing",
                "listing_variant__listing__product",
                "listing_variant__listing__shop",
            )
            .filter(pk=item_id, cart__user=user)
            .first()
        )
        if not ci:
            raise Http404("Cart item not found.")
        if quantity == 0:
            ci.delete()
        else:
            price, branch, err_reason = _evaluate_offer_for_cart(ci.listing_variant)
            if err_reason or price is None or branch is None:
                raise ValidationError({"listing_variant_id": err_reason or "Variant is unavailable."})
            if quantity > ci.listing_variant.max_qty_per_order:
                raise ValidationError(
                    {"quantity": f"Maximum {ci.listing_variant.max_qty_per_order} unit(s) allowed per order."}
                )
            inv = BranchInventory.objects.filter(branch=branch, variant=ci.listing_variant.variant).first()
            avail = inv.available if inv else 0
            if quantity > avail:
                raise ValidationError({"quantity": f"Only {avail} unit(s) available for purchase."})
            ci.quantity = quantity
            ci.save(update_fields=["quantity", "updated_at"])
    return get_buyer_cart_payload(user)


def clear_buyer_cart(user) -> dict:
    CartItem.objects.filter(cart__user=user).delete()
    return get_buyer_cart_payload(user)


# =============================================================================
# CHECKOUT (MULTI-SHOP SPLIT & ATOMIC RESERVATION)
# =============================================================================


def _canonicalize_checkout_request(validated_data: dict) -> dict:
    fulfillments = []
    for entry in validated_data.get("shop_fulfillments", []):
        fulfillments.append(
            {
                "shop_id": str(uuid.UUID(str(entry["shop_id"]))),
                "fulfillment_type": entry["fulfillment_type"],
                "payment_method": entry["payment_method"],
                "notes": (entry.get("notes") or "").strip(),
            }
        )
    fulfillments.sort(key=lambda x: x["shop_id"])

    shipping = validated_data.get("shipping_address") or {}
    canon = {
        "buyer_name": (validated_data.get("buyer_name") or "").strip(),
        "buyer_phone": (validated_data.get("buyer_phone") or "").strip(),
        "buyer_notes": (validated_data.get("buyer_notes") or "").strip(),
        "shop_fulfillments": fulfillments,
        "shipping_address": {
            "recipient_name": (shipping.get("recipient_name") or "").strip(),
            "phone": (shipping.get("phone") or "").strip(),
            "address_line1": (shipping.get("address_line1") or "").strip(),
            "address_line2": (shipping.get("address_line2") or "").strip(),
            "city": (shipping.get("city") or "").strip(),
            "state": (shipping.get("state") or "").strip(),
            "postal_code": (shipping.get("postal_code") or "").strip(),
            "country": (shipping.get("country") or "India").strip(),
        },
    }
    if validated_data.get("items") is not None:
        canon["items"] = sorted(
            [
                {
                    "listing_variant_id": str(uuid.UUID(str(it["listing_variant_id"]))),
                    "quantity": int(it["quantity"]),
                }
                for it in validated_data["items"]
            ],
            key=lambda x: x["listing_variant_id"],
        )
    if validated_data.get("expected_total") is not None:
        canon["expected_total"] = inv_services.canonicalize_decimal(validated_data["expected_total"])
    return canon


def checkout_marketplace_order(buyer, validated_data: dict, raw_header_key=None):
    if not buyer or not buyer.is_authenticated or not buyer.is_active:
        raise PermissionDenied("Active authenticated user required.")

    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    canonical_payload = _canonicalize_checkout_request(validated_data)
    req_hash = _compute_order_request_hash(
        "buyer",
        buyer.id,
        BuyerOrderOperationType.MKT_CHECKOUT,
        "checkout",
        None,
        None,
        canonical_payload,
    )

    with transaction.atomic():
        # Step 1: Claim / replay using buyer-scoped persisted operation BEFORE querying mutable DB cart
        claim, replay_payload, replay_status = _claim_or_replay_buyer_operation(
            buyer=buyer,
            op_type=BuyerOrderOperationType.MKT_CHECKOUT,
            key=key,
            req_hash=req_hash,
        )
        if claim is None:
            return replay_payload, replay_status

        # Step 2: Validate cart items & shop_fulfillments
        cart_items = list(
            CartItem.objects.select_for_update()
            .filter(cart__user=buyer)
            .select_related(
                "listing_variant",
                "listing_variant__listing",
                "listing_variant__listing__product",
                "listing_variant__variant",
            )
            .order_by("listing_variant__listing__shop_id", "listing_variant_id")
        )
        if not cart_items:
            raise ValidationError({"cart": "Your marketplace cart is empty."})

        if canonical_payload.get("items") is not None:
            cart_snapshot = sorted(
                [
                    {"listing_variant_id": str(ci.listing_variant_id), "quantity": ci.quantity}
                    for ci in cart_items
                ],
                key=lambda x: x["listing_variant_id"],
            )
            if cart_snapshot != canonical_payload["items"]:
                raise inv_services.ConflictError(
                    "Cart contents changed since checkout was initiated; please review updated totals."
                )

        items_by_shop = {}
        for ci in cart_items:
            sid = ci.listing_variant.listing.shop_id
            items_by_shop.setdefault(sid, []).append(ci)

        fulfillment_map = {}
        for entry in canonical_payload["shop_fulfillments"]:
            sid = uuid.UUID(entry["shop_id"])
            if sid in fulfillment_map:
                raise ValidationError({"shop_fulfillments": f"Duplicate entry for shop '{sid}'."})
            fulfillment_map[sid] = entry

        if set(fulfillment_map.keys()) != set(items_by_shop.keys()):
            raise ValidationError(
                {"shop_fulfillments": "Fulfillment instructions must match the exact set of participating shops in cart."}
            )

        any_delivery = any(e["fulfillment_type"] == FulfillmentType.DELIVERY for e in fulfillment_map.values())
        ship_addr = canonical_payload["shipping_address"]
        if any_delivery:
            for req_field in ("recipient_name", "phone", "address_line1", "city", "state", "postal_code"):
                if not ship_addr[req_field]:
                    raise ValidationError(
                        {"shipping_address": f"Field '{req_field}' is required when any shop uses DELIVERY."}
                    )

        buyer_name = canonical_payload["buyer_name"] or f"{buyer.first_name} {buyer.last_name}".strip() or buyer.email
        buyer_phone = canonical_payload["buyer_phone"] or (getattr(buyer, "phone_number", "") or "").strip()
        if not buyer_phone:
            raise ValidationError({"buyer_phone": "A contact phone number is required for marketplace checkout."})

        # Validate per-shop fulfillment/payment pairing and uniform online vs offline mode
        has_online = any(e["payment_method"] == OrderPaymentMethod.ONLINE_PREPAID for e in fulfillment_map.values())
        has_offline = any(e["payment_method"] != OrderPaymentMethod.ONLINE_PREPAID for e in fulfillment_map.values())
        if has_online and has_offline:
            raise ValidationError(
                {"shop_fulfillments": "Cannot mix ONLINE_PREPAID with offline COD/PAY_AT_PICKUP in a single checkout."}
            )
        for sid, entry in fulfillment_map.items():
            ftype = entry["fulfillment_type"]
            pmethod = entry["payment_method"]
            if ftype == FulfillmentType.DELIVERY and pmethod not in (
                OrderPaymentMethod.CASH_ON_DELIVERY,
                OrderPaymentMethod.ONLINE_PREPAID,
            ):
                raise ValidationError(
                    {"shop_fulfillments": "DELIVERY fulfillment requires CASH_ON_DELIVERY or ONLINE_PREPAID."}
                )
            if ftype == FulfillmentType.PICKUP and pmethod not in (
                OrderPaymentMethod.PAY_AT_PICKUP,
                OrderPaymentMethod.ONLINE_PREPAID,
            ):
                raise ValidationError(
                    {"shop_fulfillments": "PICKUP fulfillment requires PAY_AT_PICKUP or ONLINE_PREPAID."}
                )

        # Step 3: Lock shops, settings, listings, products, variants in deterministic ID order
        sorted_shop_ids = sorted(items_by_shop.keys(), key=lambda x: str(x))
        shops_locked = {
            s.id: s
            for s in Shop.objects.select_for_update()
            .filter(pk__in=sorted_shop_ids)
            .order_by("id")
        }
        settings_locked = {
            st.shop_id: st
            for st in ShopMarketplaceSettings.objects.select_for_update()
            .filter(shop_id__in=sorted_shop_ids)
            .order_by("shop_id")
        }
        listing_ids = sorted({ci.listing_variant.listing_id for ci in cart_items}, key=lambda x: str(x))
        offer_ids = sorted({ci.listing_variant_id for ci in cart_items}, key=lambda x: str(x))
        listings_locked = {
            lst.id: lst
            for lst in MarketplaceListing.objects.select_for_update().filter(pk__in=listing_ids).order_by("id")
        }
        offers_locked = {
            off.id: off
            for off in MarketplaceListingVariant.objects.select_for_update().filter(pk__in=offer_ids).order_by("id")
        }
        product_ids = sorted({lst.product_id for lst in listings_locked.values()}, key=lambda x: str(x))
        variant_ids = sorted({off.variant_id for off in offers_locked.values()}, key=lambda x: str(x))
        products_locked = {
            p.id: p for p in Product.objects.select_for_update().filter(pk__in=product_ids).order_by("id")
        }
        variants_locked = {
            v.id: v for v in ProductVariant.objects.select_for_update().filter(pk__in=variant_ids).order_by("id")
        }

        # Step 4: Validate shop eligibility, fulfillment settings, single default branch & prices
        shop_plans = []
        grand_subtotal = Decimal("0.00")
        currencies = set()

        for sid in sorted_shop_ids:
            shop = shops_locked.get(sid)
            if shop is None or shop.status != ShopStatus.ACTIVE or not shop.is_marketplace_enabled:
                raise ValidationError({"shop_fulfillments": f"Shop '{sid}' is not currently eligible on the marketplace."})
            currencies.add(shop.currency)

            st_obj = settings_locked.get(sid)
            if st_obj is not None:
                accepts_delivery = st_obj.accepts_delivery
                accepts_pickup = st_obj.accepts_pickup
                accepts_cod = st_obj.accepts_cod
                accepts_pay_at_pickup = st_obj.accepts_pay_at_pickup
                accepts_online_payment = st_obj.accepts_online_payment
                branch_id = st_obj.default_fulfillment_branch_id
                if branch_id is None:
                    branch = shop.branches.select_for_update().filter(is_primary=True, status=BranchStatus.ACTIVE).first()
                else:
                    branch = Branch.objects.select_for_update().filter(pk=branch_id, shop=shop).first()
            else:
                accepts_delivery = True
                accepts_pickup = True
                accepts_cod = True
                accepts_pay_at_pickup = True
                accepts_online_payment = True
                branch = shop.branches.select_for_update().filter(is_primary=True, status=BranchStatus.ACTIVE).first()

            if branch is None or branch.status != BranchStatus.ACTIVE or branch.shop_id != shop.id:
                raise ValidationError(
                    {"shop_fulfillments": f"Shop '{shop.name}' has no ACTIVE default fulfillment branch."}
                )

            f_entry = fulfillment_map[sid]
            if f_entry["fulfillment_type"] == FulfillmentType.DELIVERY:
                if not accepts_delivery:
                    raise ValidationError({"shop_fulfillments": f"Shop '{shop.name}' does not accept DELIVERY."})
                if f_entry["payment_method"] == OrderPaymentMethod.CASH_ON_DELIVERY and not accepts_cod:
                    raise ValidationError({"shop_fulfillments": f"Shop '{shop.name}' does not accept COD orders."})
            else:
                if not accepts_pickup:
                    raise ValidationError({"shop_fulfillments": f"Shop '{shop.name}' does not accept PICKUP."})
                if f_entry["payment_method"] == OrderPaymentMethod.PAY_AT_PICKUP and not accepts_pay_at_pickup:
                    raise ValidationError({"shop_fulfillments": f"Shop '{shop.name}' does not accept Pay at Pickup."})
            if f_entry["payment_method"] == OrderPaymentMethod.ONLINE_PREPAID and not accepts_online_payment:
                raise ValidationError({"shop_fulfillments": f"Shop '{shop.name}' does not accept online prepaid orders."})

            shop_subtotal = Decimal("0.00")
            line_specs = []
            for ci in sorted(items_by_shop[sid], key=lambda c: str(c.listing_variant.variant_id)):
                off = offers_locked[ci.listing_variant_id]
                lst = listings_locked[off.listing_id]
                prod = products_locked[lst.product_id]
                var = variants_locked[off.variant_id]

                if lst.shop_id != shop.id or prod.shop_id != shop.id or var.shop_id != shop.id or var.product_id != prod.id:
                    raise ValidationError({"items": "Listing/product/variant shop consistency check failed."})
                if (
                    lst.status != MarketplaceListingStatus.PUBLISHED
                    or not off.is_listed
                    or prod.status != ProductStatus.ACTIVE
                    or not var.is_active
                ):
                    raise ValidationError({"items": f"SKU '{var.sku}' is no longer available for marketplace checkout."})
                if ci.quantity < 1 or ci.quantity > off.max_qty_per_order:
                    raise ValidationError(
                        {"items": f"Quantity for '{var.sku}' exceeds max per-order limit ({off.max_qty_per_order})."}
                    )

                unit_price = mkt_services.resolve_effective_variant_price(off)
                line_total = (unit_price * ci.quantity).quantize(Decimal("0.01"))
                shop_subtotal += line_total
                line_specs.append(
                    {
                        "offer": off,
                        "listing": lst,
                        "product": prod,
                        "variant": var,
                        "unit_price": unit_price,
                        "quantity": ci.quantity,
                        "line_total": line_total,
                    }
                )

            grand_subtotal += shop_subtotal
            shop_plans.append(
                {
                    "shop": shop,
                    "branch": branch,
                    "fulfillment_type": f_entry["fulfillment_type"],
                    "payment_method": f_entry["payment_method"],
                    "notes": f_entry["notes"],
                    "subtotal": shop_subtotal,
                    "lines": line_specs,
                }
            )

        if len(currencies) != 1:
            raise ValidationError({"shop_fulfillments": "All shops in a single checkout must share the same currency."})
        cart_currency = next(iter(currencies))

        if canonical_payload.get("expected_total") is not None:
            if Decimal(canonical_payload["expected_total"]).quantize(Decimal("0.01")) != grand_subtotal:
                raise inv_services.ConflictError(
                    f"Order total changed (current authoritative total is {grand_subtotal})."
                )

        # Step 5: Create parent MarketplaceOrder + child ShopOrders + reserve inventory atomically
        pm_methods = {sp["payment_method"] for sp in shop_plans}
        if len(pm_methods) > 1:
            pm_summary = MarketplacePaymentMethodSummary.MIXED
        else:
            pm_summary = next(iter(pm_methods))

        initial_payment_status = (
            OrderPaymentStatus.PAYMENT_PENDING
            if pm_summary == MarketplacePaymentMethodSummary.ONLINE_PREPAID
            else OrderPaymentStatus.UNPAID
        )

        mkt_order = MarketplaceOrder.objects.create(
            order_number=_allocate_marketplace_order_number(),
            buyer=buyer,
            status=MarketplaceOrderStatus.PLACED,
            payment_method_summary=pm_summary,
            payment_status=initial_payment_status,
            currency=cart_currency,
            subtotal_amount=grand_subtotal,
            total_amount=grand_subtotal,
            buyer_name=buyer_name,
            buyer_email=buyer.email,
            buyer_phone=buyer_phone,
            shipping_recipient_name=ship_addr["recipient_name"] if any_delivery else "",
            shipping_phone=ship_addr["phone"] if any_delivery else "",
            shipping_address_line1=ship_addr["address_line1"] if any_delivery else "",
            shipping_address_line2=ship_addr["address_line2"] if any_delivery else "",
            shipping_city=ship_addr["city"] if any_delivery else "",
            shipping_state=ship_addr["state"] if any_delivery else "",
            shipping_postal_code=ship_addr["postal_code"] if any_delivery else "",
            shipping_country=ship_addr["country"] if any_delivery else "",
            buyer_notes=canonical_payload["buyer_notes"],
        )

        notify_orders_meta = []
        for sp in shop_plans:
            shop = sp["shop"]
            branch = sp["branch"]
            pickup_addr = _format_branch_address(branch) if sp["fulfillment_type"] == FulfillmentType.PICKUP else ""
            shop_order = ShopOrder.objects.create(
                marketplace_order=mkt_order,
                shop=shop,
                fulfillment_branch=branch,
                order_number=_allocate_shop_order_number(shop),
                fulfillment_type=sp["fulfillment_type"],
                payment_method=sp["payment_method"],
                payment_status=initial_payment_status,
                status=ShopOrderStatus.PLACED,
                currency=shop.currency,
                shop_name_snapshot=shop.name,
                branch_name_snapshot=branch.name,
                branch_code_snapshot=branch.code,
                pickup_address_snapshot=pickup_addr,
                subtotal_amount=sp["subtotal"],
                total_amount=sp["subtotal"],
                buyer_notes=sp["notes"] or canonical_payload["buyer_notes"],
            )

            inv_items = []
            for ls in sp["lines"]:
                var = ls["variant"]
                ShopOrderItem.objects.create(
                    shop_order=shop_order,
                    listing_variant=ls["offer"],
                    variant=var,
                    allocated_branch=branch,
                    product_name_snapshot=ls["listing"].display_title,
                    sku_snapshot=var.sku,
                    size_snapshot=var.size,
                    color_snapshot=var.color,
                    unit_price=ls["unit_price"],
                    quantity=ls["quantity"],
                    reserved_quantity=ls["quantity"],
                    line_total=ls["line_total"],
                )
                inv_items.append(
                    {
                        "branch_id": branch.id,
                        "variant_id": var.id,
                        "quantity": ls["quantity"],
                    }
                )

            OrderStatusHistory.objects.create(
                shop_order=shop_order,
                from_status="",
                to_status=ShopOrderStatus.PLACED,
                actor=buyer,
                actor_role=OrderActorRole.BUYER,
                reason="Order placed at marketplace checkout.",
            )

            # Atomic reservation via apps.inventory.services (raises ConflictError on short stock -> rolls back all)
            inv_services.reserve_marketplace_order_stock(
                shop_id=shop.id,
                shop_order_id=shop_order.id,
                items=inv_items,
                actor=buyer,
                reference_code=shop_order.order_number,
                reason=f"Reserved at checkout for {shop_order.order_number}",
            )
            notify_orders_meta.append(
                {
                    "shop": shop,
                    "branch": branch,
                    "shop_order_id": shop_order.id,
                    "order_number": shop_order.order_number,
                    "fulfillment_type": shop_order.fulfillment_type,
                    "status": shop_order.status,
                }
            )

        # Clear checked-out cart items & finalize persisted idempotency claim
        CartItem.objects.filter(pk__in=[ci.id for ci in cart_items]).delete()
        payload_out = serialize_marketplace_order_dict(mkt_order)
        BuyerOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_201_CREATED,
            response_payload=payload_out,
            marketplace_order=mkt_order,
        )

    notif_events.notify_shop_orders_placed(notify_orders_meta)
    return payload_out, status.HTTP_201_CREATED


# =============================================================================
# BUYER CANCELLATION (GLOBAL LOCK ORDER + AUTH BEFORE REPLAY)
# =============================================================================


def cancel_buyer_marketplace_order(
    buyer,
    marketplace_order_id,
    *,
    shop_order_id=None,
    reason="",
    raw_header_key=None,
    body_key=None,
):
    if not buyer or not buyer.is_authenticated or not buyer.is_active:
        raise PermissionDenied("Active authenticated user required.")

    # Authorization BEFORE idempotency claim/replay (read-only, no lock)
    mkt_meta = (
        MarketplaceOrder.objects.filter(pk=marketplace_order_id)
        .values("id", "buyer_id")
        .first()
    )
    if mkt_meta is None:
        raise Http404("Marketplace order not found.")
    if mkt_meta["buyer_id"] != buyer.id:
        raise PermissionDenied("You do not have permission to access this order.")

    if shop_order_id is not None:
        so_exists = ShopOrder.objects.filter(pk=shop_order_id, marketplace_order_id=marketplace_order_id).exists()
        if not so_exists:
            raise Http404("Shop order not found in this marketplace order.")

    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    norm_reason = (reason or "").strip()
    op_type = (
        BuyerOrderOperationType.MKT_SHOP_ORDER_CANCEL
        if shop_order_id is not None
        else BuyerOrderOperationType.MKT_ORDER_CANCEL
    )
    action = "cancel_shop_order" if shop_order_id is not None else "cancel_marketplace_order"
    req_hash = _compute_order_request_hash(
        "buyer",
        buyer.id,
        op_type,
        action,
        marketplace_order_id,
        shop_order_id,
        {"reason": norm_reason},
    )

    with transaction.atomic():
        claim, replay_payload, replay_status = _claim_or_replay_buyer_operation(
            buyer=buyer,
            op_type=op_type,
            key=key,
            req_hash=req_hash,
        )
        if claim is None:
            return replay_payload, replay_status

        # Strict Global Lock Order: MarketplaceOrder -> ShopOrders asc by ID -> BranchInventory (in inv_services)
        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        if mkt_order.buyer_id != buyer.id:
            raise PermissionDenied("You do not have permission to modify this order.")

        all_children = list(
            ShopOrder.objects.select_for_update()
            .filter(marketplace_order=mkt_order)
            .select_related("shop", "fulfillment_branch")
            .order_by("id")
        )

        if shop_order_id is not None:
            target = next((c for c in all_children if str(c.id) == str(shop_order_id)), None)
            if target is None:
                raise Http404("Shop order not found.")
            if target.status not in BUYER_CANCELLABLE_STATUSES:
                raise inv_services.ConflictError(
                    f"Buyer cancellation is only allowed when order is PLACED or CONFIRMED (currently '{target.status}')."
                )
            targets = [target]
        else:
            targets = [c for c in all_children if c.status in BUYER_CANCELLABLE_STATUSES]
            if not targets:
                raise inv_services.ConflictError(
                    "No child shop orders are in PLACED or CONFIRMED status for buyer cancellation."
                )

        now = timezone.now()
        notify_cancelled_meta = []
        for so in targets:
            items = list(ShopOrderItem.objects.select_for_update().filter(shop_order=so).order_by("id"))
            release_items = []
            expected_reserved = {}
            for it in items:
                if it.reserved_quantity > 0:
                    release_items.append(
                        {
                            "branch_id": it.allocated_branch_id,
                            "variant_id": it.variant_id,
                            "quantity": it.reserved_quantity,
                        }
                    )
                    expected_reserved[(it.allocated_branch_id, it.variant_id)] = it.reserved_quantity

            if release_items:
                inv_services.release_marketplace_order_stock(
                    shop_id=so.shop_id,
                    shop_order_id=so.id,
                    items=release_items,
                    actor=buyer,
                    reference_code=so.order_number,
                    reason=norm_reason or f"Buyer cancelled {so.order_number}",
                    expected_reserved_map=expected_reserved,
                )
                for it in items:
                    if it.reserved_quantity > 0:
                        it.reserved_quantity = 0
                        it.save(update_fields=["reserved_quantity"])

            old_status = so.status
            so.status = ShopOrderStatus.CANCELLED_BY_BUYER
            so.cancelled_at = now
            so.cancellation_reason = norm_reason or "Cancelled by buyer"
            so.save(update_fields=["status", "cancelled_at", "cancellation_reason", "updated_at"])

            history = OrderStatusHistory.objects.create(
                shop_order=so,
                from_status=old_status,
                to_status=ShopOrderStatus.CANCELLED_BY_BUYER,
                actor=buyer,
                actor_role=OrderActorRole.BUYER,
                reason=so.cancellation_reason,
            )
            notify_cancelled_meta.append(
                {
                    "shop": so.shop,
                    "branch": so.fulfillment_branch,
                    "shop_order_id": so.id,
                    "order_number": so.order_number,
                    "history_id": history.id,
                    "from_status": old_status,
                    "to_status": ShopOrderStatus.CANCELLED_BY_BUYER,
                }
            )

        _recompute_marketplace_order_rollup(mkt_order, all_children, now)
        payload_out = serialize_marketplace_order_dict(mkt_order)
        BuyerOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            marketplace_order=mkt_order,
        )

    notif_events.notify_seller_orders_cancelled_by_buyer(notify_cancelled_meta)
    return payload_out, status.HTTP_200_OK


# =============================================================================
# SELLER ACCESS & TRANSITION SERVICE (AUTH BEFORE REPLAY + PARENT-FIRST LOCKS)
# =============================================================================


def _authorize_seller_order_action(request_or_none, shop_id, shop_order_id, actor, *, manager_only: bool):
    """
    Read-only DB authorization before idempotency replay/claim.
    Returns (shop, fulfillment_branch_id, marketplace_order_id).
    """
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Active authenticated user required.")

    shop = Shop.objects.select_related("organization").filter(pk=shop_id).first()
    if shop is None:
        raise Http404("Shop not found.")
    if request_or_none is not None and not _check_tampered_headers(request_or_none, shop):
        raise PermissionDenied("Context header mismatch.")

    org_mem = (
        OrganizationMembership.objects.filter(
            organization_id=shop.organization_id,
            user=actor,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        .select_related("organization")
        .first()
    )
    if not org_mem:
        raise PermissionDenied("Active organization membership required.")

    shop_mem = ShopMembership.objects.filter(
        shop=shop,
        organization_membership=org_mem,
        status=AssignmentStatus.ACTIVE,
    ).first()
    is_org_privileged = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
    if not is_org_privileged and not shop_mem:
        raise PermissionDenied("Active shop membership required.")

    so_meta = (
        ShopOrder.objects.filter(pk=shop_order_id, shop_id=shop.id)
        .values("id", "marketplace_order_id", "fulfillment_branch_id")
        .first()
    )
    if so_meta is None:
        raise Http404("Shop order not found in this shop.")

    if shop.status != ShopStatus.ACTIVE:
        raise PermissionDenied("Seller order actions require an ACTIVE shop.")

    branch = Branch.objects.get(pk=so_meta["fulfillment_branch_id"])
    effective_role, is_all_branches_mgr = get_effective_branch_role(org_mem, shop_mem, branch)

    if manager_only:
        allowed = bool(
            is_org_privileged
            or is_all_branches_mgr
            or (shop_mem and shop_mem.role == ShopRole.SHOP_OWNER)
            or effective_role == BranchRole.BRANCH_MANAGER
        )
        if not allowed:
            raise PermissionDenied("Manager or Owner tier is required to cancel a shop order.")
    else:
        allowed = bool(effective_role in (BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF))
        if not allowed:
            raise PermissionDenied("Branch staff or manager permission is required for this fulfillment branch.")

    return shop, so_meta["fulfillment_branch_id"], so_meta["marketplace_order_id"]


def transition_seller_shop_order(
    shop_id,
    shop_order_id,
    actor,
    action: str,
    validated_data: dict,
    *,
    raw_header_key=None,
    request=None,
):
    cfg = SELLER_ACTION_CONFIG[action]
    op_type = cfg["op_type"]
    manager_only = cfg["manager_only"]

    # Step 1: Read-only Auth BEFORE idempotency claim/replay
    shop, _branch_id, mkt_order_id = _authorize_seller_order_action(
        request,
        shop_id,
        shop_order_id,
        actor,
        manager_only=manager_only,
    )

    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    seller_notes = (validated_data.get("seller_notes") or "").strip()
    if action == "cancel" and not reason:
        raise ValidationError({"reason": "A cancellation reason is required when cancelling as seller."})

    canon_payload = {}
    if action == "cancel":
        canon_payload["reason"] = reason
    if seller_notes:
        canon_payload["seller_notes"] = seller_notes

    req_hash = _compute_order_request_hash(
        "shop",
        shop.id,
        op_type,
        action,
        mkt_order_id,
        shop_order_id,
        canon_payload,
    )

    with transaction.atomic():
        # Step 2: Claim or replay ShopOrderOperation (keyed on (shop, key))
        claim, replay_payload, replay_status = _claim_or_replay_shop_operation(
            shop=shop,
            op_type=op_type,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_payload, replay_status

        # Step 3: Strict Global Lock Order: MarketplaceOrder -> ALL ShopOrders ascending by id -> BranchInventory
        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=mkt_order_id)
        all_children = list(
            ShopOrder.objects.select_for_update()
            .filter(marketplace_order=mkt_order)
            .select_related("shop", "fulfillment_branch", "marketplace_order")
            .order_by("id")
        )
        target = next((c for c in all_children if str(c.id) == str(shop_order_id) and c.shop_id == shop.id), None)
        if target is None:
            raise Http404("Shop order not found.")

        # Re-verify permissions under locked shop state
        shop_locked = Shop.objects.select_for_update().get(pk=shop.id)
        if shop_locked.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Shop must be ACTIVE.")

        if cfg["fulfillment_filter"] and target.fulfillment_type != cfg["fulfillment_filter"]:
            raise inv_services.ConflictError(
                f"Action '{action}' is only valid for {cfg['fulfillment_filter']} orders."
            )
        if (
            action != "cancel"
            and target.payment_method == OrderPaymentMethod.ONLINE_PREPAID
            and target.payment_status != OrderPaymentStatus.PAID
        ):
            raise inv_services.ConflictError(
                "Online prepaid orders cannot be fulfilled until payment is verified PAID."
            )
        if target.status not in cfg["from_statuses"]:
            raise inv_services.ConflictError(
                f"Cannot transition order from '{target.status}' via '{action}'."
            )
        if (
            action == "complete"
            and target.fulfillment_type == FulfillmentType.DELIVERY
            and target.status != ShopOrderStatus.DELIVERED
        ):
            raise inv_services.ConflictError("DELIVERY orders must be DELIVERED before COMPLETED.")
        if (
            action == "complete"
            and target.fulfillment_type == FulfillmentType.PICKUP
            and target.status != ShopOrderStatus.READY_FOR_PICKUP
        ):
            raise inv_services.ConflictError("PICKUP orders must be READY_FOR_PICKUP before COMPLETED.")

        # Step 4: Execute inventory action inside the same transaction
        stock_action = cfg["stock_action"]
        should_fulfill = stock_action == "fulfill" or (
            stock_action == "fulfill_if_pickup" and target.fulfillment_type == FulfillmentType.PICKUP
        )
        should_release = stock_action == "release"

        items = list(ShopOrderItem.objects.select_for_update().filter(shop_order=target).order_by("id"))
        if should_fulfill or should_release:
            inv_items = []
            expected_reserved = {}
            for it in items:
                if it.reserved_quantity <= 0:
                    raise OrderOperationIntegrityError(
                        f"Order item '{it.sku_snapshot}' has no remaining reserved_quantity for '{action}'."
                    )
                inv_items.append(
                    {
                        "branch_id": it.allocated_branch_id,
                        "variant_id": it.variant_id,
                        "quantity": it.reserved_quantity,
                    }
                )
                expected_reserved[(it.allocated_branch_id, it.variant_id)] = it.reserved_quantity

            if should_fulfill:
                inv_services.fulfill_marketplace_order_stock(
                    shop_id=shop.id,
                    shop_order_id=target.id,
                    items=inv_items,
                    actor=actor,
                    reference_code=target.order_number,
                    reason=f"Fulfilled {target.order_number} via {action}",
                    expected_reserved_map=expected_reserved,
                )
            else:
                inv_services.release_marketplace_order_stock(
                    shop_id=shop.id,
                    shop_order_id=target.id,
                    items=inv_items,
                    actor=actor,
                    reference_code=target.order_number,
                    reason=reason,
                    expected_reserved_map=expected_reserved,
                )

            for it in items:
                it.reserved_quantity = 0
                it.save(update_fields=["reserved_quantity"])

        # Step 5: Update ShopOrder state, timestamps, OrderStatusHistory, and parent rollup
        now = timezone.now()
        old_status = target.status
        to_status = cfg["to_status"]
        target.status = to_status
        if seller_notes:
            target.seller_notes = seller_notes
        if to_status == ShopOrderStatus.CONFIRMED:
            target.confirmed_at = now
        elif to_status == ShopOrderStatus.PACKED:
            target.packed_at = now
        elif to_status == ShopOrderStatus.READY_FOR_PICKUP:
            target.ready_for_pickup_at = now
        elif to_status == ShopOrderStatus.DISPATCHED:
            target.dispatched_at = now
        elif to_status == ShopOrderStatus.DELIVERED:
            target.delivered_at = now
        elif to_status == ShopOrderStatus.COMPLETED:
            target.completed_at = now
        elif to_status == ShopOrderStatus.CANCELLED_BY_SELLER:
            target.cancelled_at = now
            target.cancellation_reason = reason

        target.save()

        history = OrderStatusHistory.objects.create(
            shop_order=target,
            from_status=old_status,
            to_status=to_status,
            actor=actor,
            actor_role=OrderActorRole.SELLER,
            reason=reason or seller_notes or f"Seller transitioned order to {to_status}",
        )

        _recompute_marketplace_order_rollup(mkt_order, all_children, now)
        payload_out = serialize_shop_order_dict(target)

        ShopOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            shop_order=target,
        )

    notif_events.notify_buyer_order_status_changed(
        buyer=mkt_order.buyer,
        mkt_order=mkt_order,
        shop_order=target,
        history_id=history.id,
        from_status=old_status,
        to_status=to_status,
    )
    return payload_out, status.HTTP_200_OK


# =============================================================================
# PHASE 10 CROSS-DOMAIN PAYMENT LIFECYCLE HOOKS (CALLED BY apps.payments)
# =============================================================================


def apply_online_payment_status_locked(
    mkt_order: MarketplaceOrder,
    children: list[ShopOrder],
    *,
    order_payment_status: str,
    shop_payment_status_map: dict | None = None,
):
    """
    Update payment_status on locked ONLINE_PREPAID orders inside an active transaction.
    Never modifies COD/PAY_AT_PICKUP orders.
    """
    if mkt_order.payment_method_summary != MarketplacePaymentMethodSummary.ONLINE_PREPAID:
        raise OrderOperationIntegrityError("Only ONLINE_PREPAID orders may transition payment_status.")

    for so in children:
        if so.payment_method != OrderPaymentMethod.ONLINE_PREPAID:
            raise OrderOperationIntegrityError("Mixed offline child found on ONLINE_PREPAID parent order.")
        next_so_ps = (shop_payment_status_map or {}).get(so.id, order_payment_status)
        if so.payment_status != next_so_ps:
            so.payment_status = next_so_ps
            so.save(update_fields=["payment_status", "updated_at"])

    if mkt_order.payment_status != order_payment_status:
        mkt_order.payment_status = order_payment_status
        mkt_order.save(update_fields=["payment_status", "updated_at"])


def cancel_online_order_for_payment_failure_locked(
    mkt_order: MarketplaceOrder,
    children: list[ShopOrder],
    *,
    actor,
    reason: str = "Online payment failed or cancelled.",
):
    """
    Release reserved BranchInventory via apps.inventory.services and cancel unfulfilled
    ONLINE_PREPAID ShopOrders under the caller's held parent-first row locks.
    """
    if mkt_order.payment_method_summary != MarketplacePaymentMethodSummary.ONLINE_PREPAID:
        raise OrderOperationIntegrityError("Cannot fail-cancel non-prepaid order via online payment failure.")
    if mkt_order.payment_status in (
        OrderPaymentStatus.PAID,
        OrderPaymentStatus.PARTIALLY_REFUNDED,
        OrderPaymentStatus.REFUNDED,
    ):
        raise inv_services.ConflictError("Cannot cancel as payment failure after order payment was captured.")

    now = timezone.now()
    for so in children:
        if so.status in CANCELLED_STATUSES:
            if so.payment_status != OrderPaymentStatus.FAILED:
                so.payment_status = OrderPaymentStatus.FAILED
                so.save(update_fields=["payment_status", "updated_at"])
            continue
        if so.status not in BUYER_CANCELLABLE_STATUSES:
            raise OrderOperationIntegrityError(f"Unexpected child status '{so.status}' on unpaid order cancellation.")

        items = list(ShopOrderItem.objects.select_for_update().filter(shop_order=so).order_by("id"))
        release_items = []
        expected_reserved = {}
        for it in items:
            if it.reserved_quantity > 0:
                release_items.append(
                    {
                        "branch_id": it.allocated_branch_id,
                        "variant_id": it.variant_id,
                        "quantity": it.reserved_quantity,
                    }
                )
                expected_reserved[(it.allocated_branch_id, it.variant_id)] = it.reserved_quantity

        if release_items:
            inv_services.release_marketplace_order_stock(
                shop_id=so.shop_id,
                shop_order_id=so.id,
                items=release_items,
                actor=actor,
                reference_code=so.order_number,
                reason=reason,
                expected_reserved_map=expected_reserved,
            )
            for it in items:
                if it.reserved_quantity > 0:
                    it.reserved_quantity = 0
                    it.save(update_fields=["reserved_quantity"])

        old_status = so.status
        so.status = ShopOrderStatus.CANCELLED_BY_BUYER
        so.payment_status = OrderPaymentStatus.FAILED
        so.cancelled_at = now
        so.cancellation_reason = reason
        so.save(update_fields=["status", "payment_status", "cancelled_at", "cancellation_reason", "updated_at"])

        OrderStatusHistory.objects.create(
            shop_order=so,
            from_status=old_status,
            to_status=ShopOrderStatus.CANCELLED_BY_BUYER,
            actor=actor,
            actor_role=OrderActorRole.SYSTEM,
            reason=reason,
        )

    mkt_order.payment_status = OrderPaymentStatus.FAILED
    _recompute_marketplace_order_rollup(mkt_order, children, now)
    mkt_order.save(update_fields=["payment_status", "updated_at"])

