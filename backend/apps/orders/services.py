import hashlib
import json
import uuid
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.catalog import services as catalog_services
from apps.catalog.models import ItemSerialNumber, Product, ProductStatus, ProductVariant, SerialStatus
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
    OrderReturnDisposition,
    OrderStatusHistory,
    ShopOrder,
    ShopOrderCounter,
    ShopOrderItem,
    ShopOrderItemSerial,
    ShopOrderOperation,
    ShopOrderOperationType,
    ShopOrderReturn,
    ShopOrderReturnItem,
    ShopOrderReturnItemSerial,
    ShopOrderReturnStatus,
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
    item_list = list(
        items
        if items is not None
        else shop_order.items.select_related("variant", "variant__product")
        .prefetch_related("serial_links")
        .order_by("sku_snapshot", "id")
    )
    history_list = list(
        history if history is not None else shop_order.status_history.select_related("actor").order_by("created_at", "id")
    )
    order_returns = list(
        shop_order.returns.select_related("return_branch", "inspected_by", "completed_by")
        .prefetch_related("items__serial_links")
        .order_by("-created_at", "-id")
    )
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
        "can_buyer_return": shop_order.status in (ShopOrderStatus.DELIVERED, ShopOrderStatus.COMPLETED),
        "items": [
            {
                "id": str(it.id),
                "listing_variant_id": str(it.listing_variant_id),
                "variant_id": str(it.variant_id),
                "allocated_branch_id": str(it.allocated_branch_id),
                "track_serial_numbers": it.variant.product.track_serial_numbers,
                "product_name": it.product_name_snapshot,
                "sku": it.sku_snapshot,
                "size": it.size_snapshot,
                "color": it.color_snapshot,
                "unit_price": str(it.unit_price),
                "quantity": it.quantity,
                "reserved_quantity": it.reserved_quantity,
                "line_total": str(it.line_total),
                "serial_numbers": [s.serial_number_snapshot for s in it.serial_links.all()],
                "serials": [
                    {"id": str(s.serial_item_id), "serial_number": s.serial_number_snapshot}
                    for s in it.serial_links.all()
                ],
            }
            for it in item_list
        ],
        "returns": [serialize_order_return_dict(r) for r in order_returns],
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
    prefetch_cache = getattr(mkt_order, "_prefetched_objects_cache", {})
    if "shop_orders" in prefetch_cache:
        child_orders = sorted(
            list(mkt_order.shop_orders.all()),
            key=lambda so: (so.created_at, so.id),
        )
    else:
        child_orders = list(
            mkt_order.shop_orders.select_related("marketplace_order", "shop", "fulfillment_branch")
            .prefetch_related(
                "items__serial_links",
                "items__variant__product",
                "returns__return_branch",
                "returns__inspected_by",
                "returns__completed_by",
                "returns__items__serial_links",
                "status_history__actor",
            )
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
                ShopOrderCounter.objects.create(shop=shop, next_order_seq=1, next_return_seq=1)
        except IntegrityError:
            pass
        counter = ShopOrderCounter.objects.select_for_update().get(shop=shop)
    seq = counter.next_order_seq
    counter.next_order_seq = seq + 1
    counter.save(update_fields=["next_order_seq", "updated_at"])
    return f"ORD-{seq:06d}"


def _allocate_order_return_number(shop: Shop) -> str:
    counter = ShopOrderCounter.objects.select_for_update().filter(shop=shop).first()
    if counter is None:
        try:
            with transaction.atomic():
                ShopOrderCounter.objects.create(shop=shop, next_order_seq=1, next_return_seq=1)
        except IntegrityError:
            pass
        counter = ShopOrderCounter.objects.select_for_update().get(shop=shop)
    seq = counter.next_return_seq
    counter.next_return_seq = seq + 1
    counter.save(update_fields=["next_return_seq", "updated_at"])
    return f"MRET-{seq:05d}"


def _collect_order_serial_ids_by_pair_locked(shop_order: ShopOrder) -> dict[str, list[str]]:
    by_pair = {}
    for lnk in (
        ShopOrderItemSerial.objects.select_for_update(of=("self",))
        .filter(shop_order=shop_order)
        .select_related("shop_order_item")
        .order_by("id")
    ):
        pair_key = f"{lnk.shop_order_item.allocated_branch_id}:{lnk.shop_order_item.variant_id}"
        by_pair.setdefault(pair_key, []).append(str(lnk.serial_item_id))
    return by_pair


def serialize_order_return_dict(order_return: ShopOrderReturn) -> dict:
    item_list = list(
        order_return.items.select_related("variant", "variant__product")
        .prefetch_related("serial_links")
        .order_by("sku_snapshot", "id")
    )
    return {
        "id": str(order_return.id),
        "shop_id": str(order_return.shop_id),
        "shop_order_id": str(order_return.shop_order_id),
        "shop_order_number": order_return.shop_order.order_number,
        "marketplace_order_id": str(order_return.marketplace_order_id),
        "return_branch_id": str(order_return.return_branch_id),
        "return_branch_code": order_return.return_branch.code,
        "inventory_operation_id": str(order_return.inventory_operation_id) if order_return.inventory_operation_id else None,
        "return_number": order_return.return_number,
        "status": order_return.status,
        "reason": order_return.reason,
        "notes": order_return.notes,
        "inspection_notes": order_return.inspection_notes,
        "inspected_by_email": order_return.inspected_by.email if order_return.inspected_by_id else None,
        "completed_by_email": order_return.completed_by.email if order_return.completed_by_id else None,
        "inspected_at": order_return.inspected_at.isoformat() if order_return.inspected_at else None,
        "completed_at": order_return.completed_at.isoformat() if order_return.completed_at else None,
        "created_at": order_return.created_at.isoformat(),
        "items": [
            {
                "id": str(ri.id),
                "shop_order_item_id": str(ri.shop_order_item_id),
                "variant_id": str(ri.variant_id),
                "track_serial_numbers": ri.variant.product.track_serial_numbers,
                "product_name": ri.product_name_snapshot,
                "sku": ri.sku_snapshot,
                "quantity": ri.quantity,
                "qty_restock": ri.qty_restock,
                "qty_damaged": ri.qty_damaged,
                "qty_quarantine": ri.qty_quarantine,
                "notes": ri.notes,
                "serial_numbers": [s.serial_number_snapshot for s in ri.serial_links.all()],
                "serials": [
                    {
                        "id": str(s.id),
                        "serial_id": str(s.serial_item_id),
                        "shop_order_item_serial_id": str(s.shop_order_item_serial_id),
                        "serial_number": s.serial_number_snapshot,
                        "disposition": s.disposition,
                        "notes": s.notes,
                    }
                    for s in ri.serial_links.all()
                ],
            }
            for ri in item_list
        ],
    }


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
    if not shop.organization.is_active or shop.status != ShopStatus.ACTIVE or not shop.is_marketplace_enabled:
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
            .select_related("organization")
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
            if (
                shop is None
                or not shop.organization.is_active
                or shop.status != ShopStatus.ACTIVE
                or not shop.is_marketplace_enabled
            ):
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
            created_items = []
            for ls in sp["lines"]:
                var = ls["variant"]
                ord_item = ShopOrderItem.objects.create(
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
                created_items.append(ord_item)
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
            reserve_payload, _ = inv_services.reserve_marketplace_order_stock(
                shop_id=shop.id,
                shop_order_id=shop_order.id,
                items=inv_items,
                actor=buyer,
                reference_code=shop_order.order_number,
                reason=f"Reserved at checkout for {shop_order.order_number}",
            )
            serials_by_pair = reserve_payload.get("serials_by_pair") or {}
            for ord_item in created_items:
                for ser_meta in serials_by_pair.get(
                    f"{ord_item.allocated_branch_id}:{ord_item.variant_id}", []
                ):
                    ShopOrderItemSerial.objects.create(
                        shop=shop,
                        shop_order=shop_order,
                        shop_order_item=ord_item,
                        serial_item_id=uuid.UUID(ser_meta["id"]),
                        serial_number_snapshot=ser_meta["serial_number"],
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
                serials_by_pair = _collect_order_serial_ids_by_pair_locked(so)
                inv_services.release_marketplace_order_stock(
                    shop_id=so.shop_id,
                    shop_order_id=so.id,
                    items=release_items,
                    actor=buyer,
                    reference_code=so.order_number,
                    reason=norm_reason or f"Buyer cancelled {so.order_number}",
                    expected_reserved_map=expected_reserved,
                    serial_ids_by_pair=serials_by_pair or None,
                )
                if serials_by_pair:
                    ShopOrderItemSerial.objects.filter(shop_order=so).delete()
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
    raw_serial_assignments = validated_data.get("serial_assignments")
    if raw_serial_assignments and action not in ("pack", "dispatch", "complete"):
        raise ValidationError(
            {"serial_assignments": f"serial_assignments is not permitted on action '{action}'."}
        )
    if action == "cancel" and not reason:
        raise ValidationError({"reason": "A cancellation reason is required when cancelling as seller."})

    canon_payload = {}
    if action == "cancel":
        canon_payload["reason"] = reason
    if seller_notes:
        canon_payload["seller_notes"] = seller_notes
    if raw_serial_assignments:
        canon_payload["serial_assignments"] = _normalize_order_serial_assignments(raw_serial_assignments)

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

        items = list(
            ShopOrderItem.objects.select_for_update()
            .filter(shop_order=target)
            .select_related("variant", "variant__product")
            .order_by("id")
        )
        if raw_serial_assignments:
            if action == "complete" and target.fulfillment_type != FulfillmentType.PICKUP:
                raise ValidationError(
                    {"serial_assignments": "serial_assignments on complete is only supported for PICKUP orders."}
                )
            _apply_seller_serial_assignments_locked(target, items, actor, raw_serial_assignments)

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

            serials_by_pair = _collect_order_serial_ids_by_pair_locked(target)
            if should_fulfill:
                inv_services.fulfill_marketplace_order_stock(
                    shop_id=shop.id,
                    shop_order_id=target.id,
                    items=inv_items,
                    actor=actor,
                    reference_code=target.order_number,
                    reason=f"Fulfilled {target.order_number} via {action}",
                    expected_reserved_map=expected_reserved,
                    serial_ids_by_pair=serials_by_pair or None,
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
                    serial_ids_by_pair=serials_by_pair or None,
                )
                if serials_by_pair:
                    ShopOrderItemSerial.objects.filter(shop_order=target).delete()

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
# PHASE 16D: ORDER SERIAL ASSIGNMENT & MARKETPLACE CUSTOMER RETURNS
# =============================================================================


def _normalize_order_serial_assignments(raw_assignments) -> list[dict]:
    if not raw_assignments or not isinstance(raw_assignments, list):
        raise ValidationError({"items": "Provide serial assignments for at least one order line item."})
    seen_items = set()
    seen_sids = set()
    seen_snums = set()
    normalized = []
    for row in raw_assignments:
        item_id = str(uuid.UUID(str(row["shop_order_item_id"])))
        if item_id in seen_items:
            raise ValidationError({"items": "Duplicate shop_order_item_id in serial assignments."})
        seen_items.add(item_id)
        raw_sids = row.get("serial_ids") or []
        raw_snums = row.get("serial_numbers") or []
        if raw_sids and raw_snums:
            raise ValidationError({"items": "Specify either serial_ids or serial_numbers per line item, not both."})
        if not raw_sids and not raw_snums:
            raise ValidationError({"items": "Provide serial_ids or serial_numbers for each assigned item."})
        clean_sids = (
            inv_services._normalize_serial_id_inputs(raw_sids, seen_global=seen_sids, field_name="serial_ids")
            if raw_sids
            else None
        )
        clean_snums = (
            inv_services._normalize_serial_number_inputs(raw_snums, seen_global=seen_snums, field_name="serial_numbers")
            if raw_snums
            else None
        )
        entry = {"shop_order_item_id": item_id}
        if clean_sids is not None:
            entry["serial_ids"] = sorted(clean_sids)
        if clean_snums is not None:
            entry["serial_numbers"] = sorted(clean_snums)
        normalized.append(entry)
    normalized.sort(key=lambda x: x["shop_order_item_id"])
    return normalized


def _apply_seller_serial_assignments_locked(
    shop_order: ShopOrder,
    order_items: list[ShopOrderItem],
    actor,
    raw_assignments,
):
    norm = _normalize_order_serial_assignments(raw_assignments)
    item_map = {str(it.id): it for it in order_items}

    existing_links = list(
        ShopOrderItemSerial.objects.select_for_update(of=("self",))
        .filter(shop_order=shop_order)
        .order_by("id")
    )
    existing_by_item = {}
    for lnk in existing_links:
        existing_by_item.setdefault(str(lnk.shop_order_item_id), []).append(lnk)

    # Lock BranchInventories across affected pairs in deterministic order
    inv_pairs = sorted({(it.allocated_branch_id, it.variant_id) for it in order_items}, key=lambda p: (str(p[0]), str(p[1])))
    inv_map = inv_services._lock_and_ensure_branch_inventories(shop_order.shop, inv_pairs, create_missing=False)

    # First pass: validate targets and lock all candidate serials
    claimed_global = set()
    plan = []
    for entry in norm:
        it = item_map.get(entry["shop_order_item_id"])
        if it is None:
            raise ValidationError({"items": f"Order item '{entry['shop_order_item_id']}' does not belong to this shop order."})
        if not it.variant.product.track_serial_numbers:
            raise ValidationError({"items": f"SKU '{it.sku_snapshot}' does not track serial numbers."})
        if it.reserved_quantity <= 0:
            raise inv_services.ConflictError(f"Order item '{it.sku_snapshot}' has no reserved quantity left to assign.")

        req_vals = entry.get("serial_ids") if entry.get("serial_ids") is not None else entry.get("serial_numbers")
        if len(req_vals) != it.reserved_quantity:
            raise ValidationError(
                {
                    "items": (
                        f"Order item '{it.sku_snapshot}' requires exact {it.reserved_quantity} serial(s), "
                        f"got {len(req_vals)}."
                    )
                }
            )

        if entry.get("serial_ids") is not None:
            req_uuids = [uuid.UUID(x) for x in entry["serial_ids"]]
            locked = list(
                ItemSerialNumber.objects.select_for_update()
                .filter(shop=shop_order.shop, pk__in=req_uuids)
                .order_by("id")
            )
            found_map = {str(s.id): s for s in locked}
            target_serials = []
            for s_id in entry["serial_ids"]:
                ser = found_map.get(s_id)
                if ser is None:
                    raise ValidationError({"items": f"Serial ID '{s_id}' was not found in this shop."})
                target_serials.append(ser)
        else:
            locked = list(
                ItemSerialNumber.objects.select_for_update()
                .filter(shop=shop_order.shop, serial_number__in=entry["serial_numbers"])
                .order_by("id")
            )
            found_map = {s.serial_number: s for s in locked}
            target_serials = []
            for sn in entry["serial_numbers"]:
                ser = found_map.get(sn)
                if ser is None:
                    raise ValidationError({"items": f"Serial '{sn}' was not found in this shop."})
                target_serials.append(ser)

        for ser in target_serials:
            if ser.id in claimed_global:
                raise ValidationError({"items": f"Serial '{ser.serial_number}' cannot be assigned twice."})
            claimed_global.add(ser.id)
            if ser.variant_id != it.variant_id or ser.branch_id != it.allocated_branch_id:
                raise ValidationError(
                    {
                        "items": (
                            f"Serial '{ser.serial_number}' does not match SKU '{it.sku_snapshot}' at fulfillment branch "
                            f"'{shop_order.branch_code_snapshot}'."
                        )
                    }
                )
            is_already_mine = (
                ser.status == SerialStatus.RESERVED
                and ser.reference_type == "SHOP_ORDER"
                and ser.reference_id == shop_order.id
            )
            if ser.status != SerialStatus.IN_STOCK and not is_already_mine:
                raise ValidationError(
                    {"items": f"Serial '{ser.serial_number}' has status '{ser.status}' and cannot be assigned."}
                )

        old_links = existing_by_item.get(str(it.id), [])
        old_ser_map = {
            s.id: s
            for s in ItemSerialNumber.objects.select_for_update()
            .filter(pk__in=[lnk.serial_item_id for lnk in old_links])
            .order_by("id")
        }
        new_id_set = {s.id for s in target_serials}
        old_id_set = set(old_ser_map.keys())
        to_release = [old_ser_map[sid] for sid in sorted(old_id_set - new_id_set, key=str)]
        to_reserve = [ser for ser in target_serials if ser.id not in old_id_set]

        already_reserved_count = max(len(old_id_set), it.reserved_quantity)
        needed_extra = max(0, len(target_serials) - already_reserved_count)
        if needed_extra > 0:
            inv = inv_map.get((it.allocated_branch_id, it.variant_id))
            avail = inv.available if inv else 0
            if avail < needed_extra:
                raise inv_services.ConflictError(
                    f"Insufficient available stock to assign serials for '{it.sku_snapshot}'."
                )

        plan.append(
            (
                it,
                inv_map[(it.allocated_branch_id, it.variant_id)],
                to_release,
                to_reserve,
                target_serials,
                already_reserved_count,
            )
        )

    # Execute swaps
    for it, inv, to_release, to_reserve, target_serials, already_reserved_count in plan:
        net_delta = len(target_serials) - already_reserved_count
        if net_delta != 0:
            inv.reserved += net_delta
            inv.save(update_fields=["reserved", "updated_at"])
        for ser in to_release:
            catalog_services.transition_serial_record_locked(
                ser,
                target_status=SerialStatus.IN_STOCK,
                actor=actor,
                reference_type="",
                reference_id=None,
                reference_code="",
                reason=f"Reassigned away from order {shop_order.order_number}",
            )
        for ser in to_reserve:
            catalog_services.transition_serial_record_locked(
                ser,
                target_status=SerialStatus.RESERVED,
                actor=actor,
                reference_type="SHOP_ORDER",
                reference_id=shop_order.id,
                reference_code=shop_order.order_number,
                reason=f"Assigned to order {shop_order.order_number}",
            )
        ShopOrderItemSerial.objects.filter(shop_order=shop_order, shop_order_item=it).delete()
        for ser in target_serials:
            ShopOrderItemSerial.objects.create(
                shop=shop_order.shop,
                shop_order=shop_order,
                shop_order_item=it,
                serial_item=ser,
                serial_number_snapshot=ser.serial_number,
            )


def assign_seller_order_serials(
    shop_id,
    shop_order_id,
    actor,
    validated_data: dict,
    *,
    raw_header_key=None,
    request=None,
):
    shop, _branch_id, mkt_order_id = _authorize_seller_order_action(
        request,
        shop_id,
        shop_order_id,
        actor,
        manager_only=False,
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    norm_assignments = _normalize_order_serial_assignments(validated_data.get("items"))
    req_hash = _compute_order_request_hash(
        "shop",
        shop.id,
        ShopOrderOperationType.SHOP_ORDER_ASSIGN_SERIALS,
        "assign_serials",
        mkt_order_id,
        shop_order_id,
        {"items": norm_assignments},
    )

    with transaction.atomic():
        inv_services._lock_shop_context(shop.id, actor)
        claim, replay_payload, replay_status = _claim_or_replay_shop_operation(
            shop=shop,
            op_type=ShopOrderOperationType.SHOP_ORDER_ASSIGN_SERIALS,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_payload, replay_status

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=mkt_order_id)
        target = (
            ShopOrder.objects.select_for_update()
            .filter(pk=shop_order_id, shop=shop, marketplace_order=mkt_order)
            .select_related("shop", "fulfillment_branch", "marketplace_order")
            .first()
        )
        if target is None:
            raise Http404("Shop order not found.")
        if target.status not in (
            ShopOrderStatus.CONFIRMED,
            ShopOrderStatus.PACKED,
            ShopOrderStatus.READY_FOR_PICKUP,
        ):
            raise inv_services.ConflictError(
                f"Serial numbers can only be assigned while order is CONFIRMED, PACKED, or READY_FOR_PICKUP (current: '{target.status}')."
            )
        if target.payment_method == OrderPaymentMethod.ONLINE_PREPAID and target.payment_status != OrderPaymentStatus.PAID:
            raise inv_services.ConflictError(
                "Online prepaid orders cannot assign fulfillment serials until payment is PAID."
            )

        items = list(
            ShopOrderItem.objects.select_for_update()
            .filter(shop_order=target)
            .select_related("variant", "variant__product")
            .order_by("id")
        )
        _apply_seller_serial_assignments_locked(target, items, actor, validated_data.get("items"))
        payload_out = serialize_shop_order_dict(target)
        ShopOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            shop_order=target,
        )
    return payload_out, status.HTTP_200_OK


def create_buyer_order_return(
    buyer,
    marketplace_order_id,
    shop_order_id,
    validated_data: dict,
    *,
    raw_header_key=None,
):
    if not buyer or not buyer.is_authenticated or not buyer.is_active:
        raise PermissionDenied("Active authenticated user required.")
    mkt_meta = MarketplaceOrder.objects.filter(pk=marketplace_order_id).values("id", "buyer_id").first()
    if mkt_meta is None:
        raise Http404("Marketplace order not found.")
    if mkt_meta["buyer_id"] != buyer.id:
        raise PermissionDenied("You do not have permission to request a return on this order.")

    so_exists = ShopOrder.objects.filter(pk=shop_order_id, marketplace_order_id=marketplace_order_id).exists()
    if not so_exists:
        raise Http404("Shop order not found in this marketplace order.")

    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A reason is required to request a return."})
    notes = (validated_data.get("notes") or "").strip()

    raw_items = validated_data.get("items") or []
    seen_item_ids = set()
    seen_sids_global = set()
    seen_snums_global = set()
    norm_items = []
    for row in raw_items:
        oi_id = str(uuid.UUID(str(row["shop_order_item_id"])))
        if oi_id in seen_item_ids:
            raise ValidationError({"items": "Duplicate shop_order_item_id values are not allowed."})
        seen_item_ids.add(oi_id)
        qty = int(row["quantity"])
        raw_sids = row.get("serial_ids") or []
        raw_snums = row.get("serial_numbers") or []
        if raw_sids and raw_snums:
            raise ValidationError({"items": "Provide either serial_ids or serial_numbers per item, not both."})
        clean_sids = (
            inv_services._normalize_serial_id_inputs(raw_sids, seen_global=seen_sids_global, field_name="serial_ids")
            if raw_sids
            else None
        )
        clean_snums = (
            inv_services._normalize_serial_number_inputs(
                raw_snums, seen_global=seen_snums_global, field_name="serial_numbers"
            )
            if raw_snums
            else None
        )
        entry = {"shop_order_item_id": oi_id, "quantity": qty}
        if clean_sids is not None:
            entry["serial_ids"] = sorted(clean_sids)
        if clean_snums is not None:
            entry["serial_numbers"] = sorted(clean_snums)
        norm_items.append(entry)
    norm_items.sort(key=lambda x: x["shop_order_item_id"])

    req_hash = _compute_order_request_hash(
        "buyer",
        buyer.id,
        BuyerOrderOperationType.MKT_ORDER_RETURN_CREATE,
        "create_order_return",
        marketplace_order_id,
        shop_order_id,
        {"reason": reason, "notes": notes, "items": norm_items},
    )

    with transaction.atomic():
        claim, replay_payload, replay_status = _claim_or_replay_buyer_operation(
            buyer=buyer,
            op_type=BuyerOrderOperationType.MKT_ORDER_RETURN_CREATE,
            key=key,
            req_hash=req_hash,
        )
        if claim is None:
            return replay_payload, replay_status

        mkt_order = MarketplaceOrder.objects.select_for_update().get(pk=marketplace_order_id)
        if mkt_order.buyer_id != buyer.id:
            raise PermissionDenied("You do not have permission to request a return on this order.")

        so = (
            ShopOrder.objects.select_for_update()
            .filter(pk=shop_order_id, marketplace_order=mkt_order)
            .select_related("shop", "fulfillment_branch", "marketplace_order")
            .first()
        )
        if so is None:
            raise Http404("Shop order not found.")
        if so.status not in (ShopOrderStatus.DELIVERED, ShopOrderStatus.COMPLETED):
            raise inv_services.ConflictError(
                f"Returns can only be requested once a shop order is DELIVERED or COMPLETED (current: '{so.status}')."
            )

        list(
            ShopOrderReturn.objects.select_for_update()
            .filter(shop_order=so)
            .exclude(status=ShopOrderReturnStatus.CANCELLED)
            .order_by("id")
        )
        order_items_map = {
            str(it.id): it
            for it in ShopOrderItem.objects.select_for_update()
            .filter(shop_order=so)
            .select_related("variant", "variant__product")
            .order_by("id")
        }
        already_qty = {}
        for row_q in (
            ShopOrderReturnItem.objects.filter(order_return__shop_order=so)
            .exclude(order_return__status=ShopOrderReturnStatus.CANCELLED)
            .values("shop_order_item_id", "quantity")
        ):
            already_qty[row_q["shop_order_item_id"]] = already_qty.get(row_q["shop_order_item_id"], 0) + row_q["quantity"]

        active_ret_sids = set(
            ShopOrderReturnItemSerial.objects.filter(order_return__shop_order=so)
            .exclude(order_return__status=ShopOrderReturnStatus.CANCELLED)
            .values_list("shop_order_item_serial_id", flat=True)
        )

        resolved_lines = []
        for entry in norm_items:
            oi = order_items_map.get(entry["shop_order_item_id"])
            if oi is None:
                raise ValidationError({"items": f"Order item '{entry['shop_order_item_id']}' does not belong to this shop order."})
            rem = oi.quantity - already_qty.get(oi.id, 0)
            if entry["quantity"] > rem:
                raise ValidationError(
                    {"items": f"SKU '{oi.sku_snapshot}' only has {rem} returnable quantity remaining."}
                )

            matched_serials = []
            links = list(
                ShopOrderItemSerial.objects.select_for_update(of=("self",))
                .filter(shop_order=so, shop_order_item=oi)
                .order_by("serial_number_snapshot", "id")
            )
            if oi.variant.product.track_serial_numbers or bool(links):
                req_vals = entry.get("serial_ids") if entry.get("serial_ids") is not None else entry.get("serial_numbers")
                if not req_vals or len(req_vals) != entry["quantity"]:
                    raise ValidationError(
                        {"items": f"Serial-tracked SKU '{oi.sku_snapshot}' requires {entry['quantity']} exact delivered serial(s) to return."}
                    )
                ser_objs = {
                    s.id: s
                    for s in ItemSerialNumber.objects.select_for_update()
                    .filter(pk__in=[lnk.serial_item_id for lnk in links])
                    .order_by("id")
                }
                by_sid = {str(lnk.serial_item_id): lnk for lnk in links}
                by_snum = {lnk.serial_number_snapshot.upper(): lnk for lnk in links}
                if entry.get("serial_ids") is not None:
                    for sid_str in entry["serial_ids"]:
                        lnk = by_sid.get(sid_str)
                        if lnk is None:
                            raise ValidationError({"items": f"Serial '{sid_str}' was not delivered on item '{oi.sku_snapshot}'."})
                        matched_serials.append(lnk)
                else:
                    for snum in entry["serial_numbers"]:
                        lnk = by_snum.get(snum.upper())
                        if lnk is None:
                            raise ValidationError({"items": f"Serial '{snum}' was not delivered on item '{oi.sku_snapshot}'."})
                        matched_serials.append(lnk)
                for lnk in matched_serials:
                    if lnk.id in active_ret_sids:
                        raise ValidationError({"items": f"Serial '{lnk.serial_number_snapshot}' already has an active return."})
                    ser = ser_objs.get(lnk.serial_item_id)
                    if ser is None or ser.status != SerialStatus.SOLD:
                        raise ValidationError(
                            {"items": f"Serial '{lnk.serial_number_snapshot}' has status '{ser.status if ser else 'UNKNOWN'}' and cannot be returned."}
                        )
            elif entry.get("serial_ids") or entry.get("serial_numbers"):
                raise ValidationError({"items": f"SKU '{oi.sku_snapshot}' does not track serial numbers."})

            resolved_lines.append((oi, entry["quantity"], matched_serials))

        ret_number = _allocate_order_return_number(so.shop)
        order_ret = ShopOrderReturn.objects.create(
            shop=so.shop,
            shop_order=so,
            marketplace_order=mkt_order,
            return_branch=so.fulfillment_branch,
            buyer=buyer,
            return_number=ret_number,
            status=ShopOrderReturnStatus.REQUESTED,
            reason=reason,
            notes=notes,
        )
        for oi, qty, matched_serials in resolved_lines:
            ri = ShopOrderReturnItem.objects.create(
                order_return=order_ret,
                shop_order_item=oi,
                variant=oi.variant,
                product_name_snapshot=oi.product_name_snapshot,
                sku_snapshot=oi.sku_snapshot,
                quantity=qty,
            )
            for lnk in matched_serials:
                ShopOrderReturnItemSerial.objects.create(
                    shop=so.shop,
                    order_return=order_ret,
                    return_item=ri,
                    shop_order_item_serial=lnk,
                    serial_item_id=lnk.serial_item_id,
                    serial_number_snapshot=lnk.serial_number_snapshot,
                )

        payload_out = serialize_order_return_dict(order_ret)
        BuyerOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_201_CREATED,
            response_payload=payload_out,
            marketplace_order=mkt_order,
        )
    return payload_out, status.HTTP_201_CREATED


def _authorize_seller_order_return_action(request_or_none, shop_id, order_return_id, actor, *, manager_only: bool):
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

    ret_meta = (
        ShopOrderReturn.objects.filter(pk=order_return_id, shop_id=shop.id)
        .values("id", "return_branch_id", "shop_order_id", "marketplace_order_id")
        .first()
    )
    if ret_meta is None:
        raise Http404("Order return not found in this shop.")
    if shop.status != ShopStatus.ACTIVE:
        raise PermissionDenied("Order return actions require an ACTIVE shop.")

    branch = Branch.objects.get(pk=ret_meta["return_branch_id"])
    effective_role, is_all_branches_mgr = get_effective_branch_role(org_mem, shop_mem, branch)
    if manager_only:
        allowed = bool(
            is_org_privileged
            or is_all_branches_mgr
            or (shop_mem and shop_mem.role == ShopRole.SHOP_OWNER)
            or effective_role == BranchRole.BRANCH_MANAGER
        )
        if not allowed:
            raise PermissionDenied("Manager or Owner permission required for this return action.")
    else:
        allowed = bool(effective_role in (BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF))
        if not allowed:
            raise PermissionDenied("Branch staff or manager permission required for this return branch.")
    return shop, ret_meta["return_branch_id"], ret_meta["shop_order_id"], ret_meta["marketplace_order_id"]


def inspect_seller_order_return(
    shop_id,
    order_return_id,
    actor,
    validated_data: dict,
    *,
    raw_header_key=None,
    request=None,
):
    raw_items = validated_data.get("items") or []
    inspection_notes = (validated_data.get("inspection_notes") or "").strip()

    requires_manager = False
    norm_items = []
    seen_item_ids = set()
    for row in raw_items:
        ri_id = str(uuid.UUID(str(row["order_return_item_id"])))
        if ri_id in seen_item_ids:
            raise ValidationError({"items": "Duplicate order_return_item_id values are not allowed."})
        seen_item_ids.add(ri_id)
        raw_sdisps = row.get("serial_dispositions") or []
        uniform_disp = row.get("disposition")
        notes = (row.get("notes") or "").strip()

        if raw_sdisps:
            clean_sdisps = []
            seen_ser = set()
            for sd in raw_sdisps:
                sd_sid = str(uuid.UUID(str(sd["serial_id"]))) if sd.get("serial_id") else None
                sd_snum = (
                    catalog_services.normalize_and_validate_serial_code(sd["serial_number"])
                    if sd.get("serial_number")
                    else None
                )
                if bool(sd_sid) == bool(sd_snum):
                    raise ValidationError({"items": "Each serial_dispositions entry must specify either serial_id or serial_number."})
                skey = f"id:{sd_sid}" if sd_sid else f"sn:{sd_snum}"
                if skey in seen_ser:
                    raise ValidationError({"items": "Duplicate serial reference in serial_dispositions."})
                seen_ser.add(skey)
                disp = sd["disposition"]
                if disp == OrderReturnDisposition.DAMAGED_UNSELLABLE:
                    requires_manager = True
                entry_sd = {"disposition": disp, "notes": (sd.get("notes") or "").strip()}
                if sd_sid:
                    entry_sd["serial_id"] = sd_sid
                if sd_snum:
                    entry_sd["serial_number"] = sd_snum
                clean_sdisps.append(entry_sd)
            clean_sdisps.sort(key=lambda x: x.get("serial_id") or x.get("serial_number") or "")
            norm_items.append({"order_return_item_id": ri_id, "serial_dispositions": clean_sdisps, "notes": notes})
        elif uniform_disp:
            if uniform_disp == OrderReturnDisposition.DAMAGED_UNSELLABLE:
                requires_manager = True
            norm_items.append({"order_return_item_id": ri_id, "disposition": uniform_disp, "notes": notes})
        else:
            q_r = int(row.get("qty_restock") or 0)
            q_d = int(row.get("qty_damaged") or 0)
            q_q = int(row.get("qty_quarantine") or 0)
            if q_r + q_d + q_q <= 0:
                raise ValidationError({"items": "Provide disposition, split quantities, or serial_dispositions."})
            if q_d > 0:
                requires_manager = True
            norm_items.append(
                {
                    "order_return_item_id": ri_id,
                    "qty_restock": q_r,
                    "qty_damaged": q_d,
                    "qty_quarantine": q_q,
                    "notes": notes,
                }
            )
    norm_items.sort(key=lambda x: x["order_return_item_id"])

    shop, _branch_id, shop_order_id, mkt_order_id = _authorize_seller_order_return_action(
        request, shop_id, order_return_id, actor, manager_only=requires_manager
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    req_hash = _compute_order_request_hash(
        "shop",
        shop.id,
        ShopOrderOperationType.SHOP_ORDER_RETURN_INSPECT,
        "inspect_order_return",
        mkt_order_id,
        shop_order_id,
        {"order_return_id": str(order_return_id), "inspection_notes": inspection_notes, "items": norm_items},
    )

    with transaction.atomic():
        inv_services._lock_shop_context(shop.id, actor)
        claim, replay_payload, replay_status = _claim_or_replay_shop_operation(
            shop=shop,
            op_type=ShopOrderOperationType.SHOP_ORDER_RETURN_INSPECT,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_payload, replay_status

        order_ret = (
            ShopOrderReturn.objects.select_for_update()
            .filter(pk=order_return_id, shop=shop)
            .select_related("shop_order", "return_branch")
            .first()
        )
        if order_ret is None:
            raise Http404("Order return not found.")
        if order_ret.status not in (ShopOrderReturnStatus.REQUESTED, ShopOrderReturnStatus.INSPECTED):
            raise inv_services.ConflictError(
                f"Only REQUESTED or INSPECTED order returns can be inspected (current: '{order_ret.status}')."
            )

        ret_items = list(
            ShopOrderReturnItem.objects.select_for_update()
            .filter(order_return=order_ret)
            .select_related("variant", "variant__product")
            .order_by("id")
        )
        item_map = {str(ri.id): ri for ri in ret_items}
        if set(item_map.keys()) != {x["order_return_item_id"] for x in norm_items}:
            raise ValidationError({"items": "Inspection payload must cover every order return item exactly once."})

        ret_serials = list(
            ShopOrderReturnItemSerial.objects.select_for_update(of=("self",))
            .filter(order_return=order_ret)
            .order_by("id")
        )
        ser_objs_map = (
            {
                s.id: s
                for s in ItemSerialNumber.objects.select_for_update()
                .filter(pk__in=[rs.serial_item_id for rs in ret_serials])
                .order_by("id")
            }
            if ret_serials
            else {}
        )
        serials_by_ri = {}
        for rs in ret_serials:
            serials_by_ri.setdefault(str(rs.return_item_id), []).append(rs)

        for entry in norm_items:
            ri = item_map[entry["order_return_item_id"]]
            ri_serials = serials_by_ri.get(str(ri.id), [])
            if ri.variant.product.track_serial_numbers or bool(ri_serials):
                if len(ri_serials) != ri.quantity:
                    raise ValidationError({"items": f"Missing returned serial links for SKU '{ri.sku_snapshot}'."})
                if entry.get("serial_dispositions") is not None:
                    if len(entry["serial_dispositions"]) != len(ri_serials):
                        raise ValidationError({"items": f"serial_dispositions must cover all {len(ri_serials)} serial(s) for '{ri.sku_snapshot}'."})
                    by_sid = {str(rs.serial_item_id): rs for rs in ri_serials}
                    by_snum = {rs.serial_number_snapshot.upper(): rs for rs in ri_serials}
                    pairs = []
                    seen_r = set()
                    for sd in entry["serial_dispositions"]:
                        rs = by_sid.get(sd["serial_id"]) if sd.get("serial_id") else by_snum.get(sd["serial_number"].upper())
                        if rs is None or rs.id in seen_r:
                            raise ValidationError({"items": f"Invalid serial reference for '{ri.sku_snapshot}'."})
                        seen_r.add(rs.id)
                        pairs.append((rs, sd["disposition"], sd["notes"]))
                elif entry.get("disposition"):
                    pairs = [(rs, entry["disposition"], entry["notes"]) for rs in ri_serials]
                else:
                    raise ValidationError(
                        {"items": f"Serial-tracked SKU '{ri.sku_snapshot}' requires disposition or serial_dispositions."}
                    )

                q_r = q_d = q_q = 0
                for rs, disp, sd_notes in pairs:
                    if disp == OrderReturnDisposition.RESTOCK_SELLABLE:
                        q_r += 1
                    elif disp == OrderReturnDisposition.DAMAGED_UNSELLABLE:
                        q_d += 1
                    else:
                        q_q += 1
                    rs.disposition = disp
                    rs.notes = sd_notes
                    rs.save(update_fields=["disposition", "notes"])
                    ser = ser_objs_map[rs.serial_item_id]
                    if ser.status == SerialStatus.SOLD:
                        catalog_services.transition_serial_record_locked(
                            ser,
                            target_status=SerialStatus.RETURNED,
                            actor=actor,
                            branch=order_ret.return_branch,
                            update_branch=True,
                            reference_type="ORDER_RETURN",
                            reference_id=order_ret.id,
                            reference_code=order_ret.return_number,
                            reason=f"Order return {order_ret.return_number} inspection ({disp})",
                        )
                    elif ser.status == SerialStatus.RETURNED and ser.reference_type == "ORDER_RETURN" and ser.reference_id == order_ret.id:
                        pass
                    else:
                        raise ValidationError(
                            {"items": f"Serial '{ser.serial_number}' has status '{ser.status}' and cannot be inspected."}
                        )
            else:
                if entry.get("serial_dispositions"):
                    raise ValidationError({"items": f"SKU '{ri.sku_snapshot}' does not track serial numbers."})
                if entry.get("disposition"):
                    d_choice = entry["disposition"]
                    q_r = ri.quantity if d_choice == OrderReturnDisposition.RESTOCK_SELLABLE else 0
                    q_d = ri.quantity if d_choice == OrderReturnDisposition.DAMAGED_UNSELLABLE else 0
                    q_q = ri.quantity if d_choice == OrderReturnDisposition.QUARANTINE_REVIEW else 0
                else:
                    q_r = entry["qty_restock"]
                    q_d = entry["qty_damaged"]
                    q_q = entry["qty_quarantine"]
                    if q_r + q_d + q_q != ri.quantity:
                        raise ValidationError(
                            {"items": f"Inspection quantities ({q_r}+{q_d}+{q_q}) must equal {ri.quantity} for '{ri.sku_snapshot}'."}
                        )

            if q_r > 0 and (not ri.variant.is_active or ri.variant.product.status != ProductStatus.ACTIVE):
                raise ValidationError(
                    {"items": f"SKU '{ri.sku_snapshot}' is inactive/archived and cannot be restocked as sellable."}
                )
            ri.qty_restock = q_r
            ri.qty_damaged = q_d
            ri.qty_quarantine = q_q
            ri.notes = entry["notes"]
            ri.save(update_fields=["qty_restock", "qty_damaged", "qty_quarantine", "notes"])

        order_ret.status = ShopOrderReturnStatus.INSPECTED
        if inspection_notes:
            order_ret.inspection_notes = inspection_notes
        order_ret.inspected_by = actor
        order_ret.inspected_at = timezone.now()
        order_ret.save(update_fields=["status", "inspection_notes", "inspected_by", "inspected_at", "updated_at"])

        payload_out = serialize_order_return_dict(order_ret)
        ShopOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            shop_order=order_ret.shop_order,
        )
    return payload_out, status.HTTP_200_OK


def complete_seller_order_return(
    shop_id,
    order_return_id,
    actor,
    validated_data: dict,
    *,
    raw_header_key=None,
    request=None,
):
    shop, _branch_id, shop_order_id, mkt_order_id = _authorize_seller_order_return_action(
        request, shop_id, order_return_id, actor, manager_only=True
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    req_hash = _compute_order_request_hash(
        "shop",
        shop.id,
        ShopOrderOperationType.SHOP_ORDER_RETURN_COMPLETE,
        "complete_order_return",
        mkt_order_id,
        shop_order_id,
        {"order_return_id": str(order_return_id)},
    )

    with transaction.atomic():
        inv_services._lock_shop_context(shop.id, actor)
        claim, replay_payload, replay_status = _claim_or_replay_shop_operation(
            shop=shop,
            op_type=ShopOrderOperationType.SHOP_ORDER_RETURN_COMPLETE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_payload, replay_status

        order_ret = (
            ShopOrderReturn.objects.select_for_update()
            .filter(pk=order_return_id, shop=shop)
            .select_related("shop_order", "return_branch")
            .first()
        )
        if order_ret is None:
            raise Http404("Order return not found.")
        if order_ret.status != ShopOrderReturnStatus.INSPECTED:
            raise inv_services.ConflictError(
                f"Only INSPECTED order returns can be completed (current: '{order_ret.status}')."
            )

        ret_items = list(
            ShopOrderReturnItem.objects.select_for_update()
            .filter(order_return=order_ret)
            .select_related("variant", "variant__product")
            .order_by("id")
        )
        ret_serials = list(
            ShopOrderReturnItemSerial.objects.select_for_update(of=("self",))
            .filter(order_return=order_ret)
            .select_related("return_item")
            .order_by("id")
        )
        ser_objs_map = (
            {
                s.id: s
                for s in ItemSerialNumber.objects.select_for_update()
                .filter(pk__in=[rs.serial_item_id for rs in ret_serials])
                .order_by("id")
            }
            if ret_serials
            else {}
        )

        restock_serials_by_variant = {}
        damaged_serial_links = []
        for rs in ret_serials:
            if rs.disposition == OrderReturnDisposition.RESTOCK_SELLABLE:
                restock_serials_by_variant.setdefault(str(rs.return_item.variant_id), []).append(str(rs.serial_item_id))
            elif rs.disposition == OrderReturnDisposition.DAMAGED_UNSELLABLE:
                damaged_serial_links.append(rs)

        restock_items = [
            {"variant_id": ri.variant_id, "quantity": ri.qty_restock}
            for ri in ret_items
            if ri.qty_restock > 0
        ]
        inv_op_id = None
        if restock_items:
            inv_payload, _ = inv_services.record_customer_return(
                shop_id=shop.id,
                branch_id=order_ret.return_branch_id,
                actor=actor,
                validated_data={
                    "reference_code": order_ret.return_number,
                    "reason": f"Marketplace order return {order_ret.return_number}",
                    "items": restock_items,
                },
                raw_header_key=f"order-return-complete:{order_ret.id}",
                reference_type="ORDER_RETURN",
                reference_id=order_ret.id,
                serial_ids_by_variant=restock_serials_by_variant or None,
            )
            inv_op_id = uuid.UUID(inv_payload["operation_id"])

        for rs in damaged_serial_links:
            ser = ser_objs_map[rs.serial_item_id]
            if ser.status == SerialStatus.RETURNED:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.DAMAGED,
                    actor=actor,
                    reference_type="ORDER_RETURN",
                    reference_id=order_ret.id,
                    reference_code=order_ret.return_number,
                    reason=f"DAMAGED_UNSELLABLE: Order return {order_ret.return_number}",
                )

        order_ret.status = ShopOrderReturnStatus.COMPLETED
        order_ret.inventory_operation_id = inv_op_id
        order_ret.completed_by = actor
        order_ret.completed_at = timezone.now()
        order_ret.save(update_fields=["status", "inventory_operation", "completed_by", "completed_at", "updated_at"])

        payload_out = serialize_order_return_dict(order_ret)
        ShopOrderOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            shop_order=order_ret.shop_order,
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
            serials_by_pair = _collect_order_serial_ids_by_pair_locked(so)
            inv_services.release_marketplace_order_stock(
                shop_id=so.shop_id,
                shop_order_id=so.id,
                items=release_items,
                actor=actor,
                reference_code=so.order_number,
                reason=reason,
                expected_reserved_map=expected_reserved,
                serial_ids_by_pair=serials_by_pair or None,
            )
            if serials_by_pair:
                ShopOrderItemSerial.objects.filter(shop_order=so).delete()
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

