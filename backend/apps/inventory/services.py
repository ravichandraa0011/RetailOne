import hashlib
import json
import re
import uuid
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.catalog import services as catalog_services
from apps.catalog.models import ItemSerialEvent, ItemSerialNumber, Product, ProductStatus, ProductVariant, SerialStatus
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    BranchStatus,
    SHOP_ROLE_LEVEL,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import get_effective_branch_role
from .models import (
    BranchInventory,
    BranchTransfer,
    BranchTransferItem,
    BranchTransferItemSerial,
    InventoryOperation,
    MovementType,
    OperationType,
    ReasonCode,
    StockMovement,
    TransferStatus,
)


class ConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Operation conflict."
    default_code = "conflict"


VALID_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


# =============================================================================
# CANONICALIZATION & IDEMPOTENCY HELPERS
# =============================================================================


def resolve_idempotency_key(header_key=None, body_key=None) -> str:
    """
    Validate and normalize mandatory idempotency key from header and/or body.
    """
    norm_header = None
    norm_body = None

    if header_key is not None:
        if not isinstance(header_key, str):
            raise ValidationError({"idempotency_key": "Idempotency-Key must be a string."})
        norm_header = header_key.strip()

    if body_key is not None:
        if not isinstance(body_key, str):
            raise ValidationError({"idempotency_key": "idempotency_key must be a string."})
        norm_body = body_key.strip()

    if norm_header is not None and norm_body is not None and norm_header != norm_body:
        raise ValidationError(
            {"idempotency_key": "Idempotency-Key header does not match request body idempotency_key."}
        )

    key = norm_header if norm_header is not None else norm_body
    if not key:
        raise ValidationError(
            {"idempotency_key": "A non-empty Idempotency-Key header or idempotency_key is required."}
        )
    if len(key) > 128:
        raise ValidationError({"idempotency_key": "Idempotency key cannot exceed 128 characters."})
    if VALID_CONTROL_RE.search(key):
        raise ValidationError({"idempotency_key": "Idempotency key cannot contain control characters."})
    return key


def canonicalize_decimal(value) -> str:
    """
    Lossless fixed-point decimal canonicalization without Decimal.normalize().
    """
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError("Invalid decimal value.") from exc

    if not d.is_finite():
        raise ValidationError("Non-finite decimal values (NaN, Infinity, -Infinity) are not allowed.")

    if d.is_zero():
        return "0"

    fixed = format(d, "f")
    if "." in fixed:
        fixed = fixed.rstrip("0").rstrip(".")
    return fixed


def _canon_uuid(val) -> str:
    return str(uuid.UUID(str(val)))


def compute_request_hash(operation_type: str, shop_id, target_id, payload: dict) -> str:
    envelope = {
        "operation_type": str(operation_type),
        "shop_id": _canon_uuid(shop_id),
        "target_id": _canon_uuid(target_id) if target_id is not None else None,
        "payload": payload,
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# =============================================================================
# RESPONSE SERIALIZATION HELPERS (STORED FOR IDEMPOTENT REPLAY)
# =============================================================================


def serialize_movement_dict(m: StockMovement) -> dict:
    reversal_id = None
    try:
        reversal_id = str(m.reversal_movement.id)
    except StockMovement.DoesNotExist:
        reversal_id = None

    return {
        "id": str(m.id),
        "shop": str(m.shop_id),
        "operation": str(m.operation_id),
        "branch": str(m.branch_id),
        "branch_code": m.branch.code,
        "branch_name": m.branch.name,
        "variant": str(m.variant_id),
        "sku": m.variant.sku,
        "product_id": str(m.variant.product_id),
        "product_name": m.variant.product.name,
        "size": m.variant.size,
        "color": m.variant.color,
        "movement_type": m.movement_type,
        "quantity_delta": m.quantity_delta,
        "before_on_hand": m.before_on_hand,
        "after_on_hand": m.after_on_hand,
        "reversed_movement": str(m.reversed_movement_id) if m.reversed_movement_id else None,
        "reversal_movement_id": reversal_id,
        "reason_code": m.reason_code,
        "reason": m.reason,
        "reference_type": m.reference_type,
        "reference_id": str(m.reference_id) if m.reference_id else None,
        "reference_code": m.reference_code,
        "actor": str(m.actor_id),
        "actor_email": m.actor.email,
        "created_at": m.created_at.isoformat(),
    }


def serialize_transfer_dict(t: BranchTransfer, items=None) -> dict:
    item_list = list(
        items
        if items is not None
        else t.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
    )
    return {
        "id": str(t.id),
        "shop": str(t.shop_id),
        "transfer_number": t.transfer_number,
        "source_branch": str(t.source_branch_id),
        "source_branch_code": t.source_branch.code,
        "source_branch_name": t.source_branch.name,
        "destination_branch": str(t.destination_branch_id),
        "destination_branch_code": t.destination_branch.code,
        "destination_branch_name": t.destination_branch.name,
        "received_branch": str(t.received_branch_id) if t.received_branch_id else None,
        "received_branch_code": t.received_branch.code if t.received_branch else None,
        "received_branch_name": t.received_branch.name if t.received_branch else None,
        "status": t.status,
        "notes": t.notes,
        "recovery_reason": t.recovery_reason,
        "items": [
            {
                "id": str(it.id),
                "variant": str(it.variant_id),
                "sku": it.variant.sku,
                "product_name": it.variant.product.name,
                "track_serial_numbers": it.variant.product.track_serial_numbers,
                "size": it.variant.size,
                "color": it.variant.color,
                "quantity": it.quantity,
                "serial_numbers": [link.serial_number_snapshot for link in it.serial_links.all()],
            }
            for it in item_list
        ],
        "created_by": str(t.created_by_id),
        "dispatched_by": str(t.dispatched_by_id) if t.dispatched_by_id else None,
        "received_by": str(t.received_by_id) if t.received_by_id else None,
        "returned_by": str(t.returned_by_id) if t.returned_by_id else None,
        "cancelled_by": str(t.cancelled_by_id) if t.cancelled_by_id else None,
        "dispatched_at": t.dispatched_at.isoformat() if t.dispatched_at else None,
        "received_at": t.received_at.isoformat() if t.received_at else None,
        "returned_at": t.returned_at.isoformat() if t.returned_at else None,
        "cancelled_at": t.cancelled_at.isoformat() if t.cancelled_at else None,
        "created_at": t.created_at.isoformat(),
        "updated_at": t.updated_at.isoformat(),
    }


def serialize_operation_batch_dict(
    op: InventoryOperation,
    movements: list,
    serials_by_variant: dict | None = None,
) -> dict:
    serialized_movements = []
    for m in movements:
        row = serialize_movement_dict(m)
        if serials_by_variant and str(m.variant_id) in serials_by_variant:
            row["serial_numbers"] = serials_by_variant[str(m.variant_id)]
        serialized_movements.append(row)
    return {
        "operation_id": str(op.id),
        "shop": str(op.shop_id),
        "branch": str(op.branch_id) if op.branch_id else None,
        "operation_type": op.operation_type,
        "idempotency_key": op.idempotency_key,
        "reference_type": op.reference_type,
        "reference_id": str(op.reference_id) if op.reference_id else None,
        "reference_code": op.reference_code,
        "reason": op.reason,
        "created_at": op.created_at.isoformat(),
        "movements": serialized_movements,
    }


# =============================================================================
# CANONICAL LOCKING & ROLE AUTHORIZATION HELPERS
# =============================================================================


def _resolve_shop_and_org_ids(shop_id):
    row = Shop.objects.filter(pk=shop_id).values("id", "organization_id").first()
    if not row:
        raise ValidationError({"shop": "Shop not found."})
    return row["organization_id"], row["id"]


def _is_shop_wide_inventory_manager(org_mem, shop_mem) -> bool:
    if not org_mem or org_mem.status != MembershipStatus.ACTIVE:
        return False
    if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return True
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return False
    if shop_mem.role == ShopRole.SHOP_OWNER:
        return True
    if shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        return True
    return False


def _lock_shop_context(shop_id, actor):
    """
    Canonical Steps 1 -> 2 -> 3 -> 4:
    Organization -> OrganizationMembership -> Shop -> ShopMembership.
    Rejects inactive orgs, SUSPENDED shops, and INACTIVE shops.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    org = Organization.objects.select_for_update().get(pk=org_id)
    if not org.is_active:
        raise PermissionDenied("Organization is inactive.")

    org_memberships = list(
        OrganizationMembership.objects.select_for_update()
        .filter(organization=org)
        .order_by("id")
    )
    caller_org_mem = next(
        (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
        None,
    )
    if not caller_org_mem:
        raise PermissionDenied("You do not hold active membership in this organization.")

    shop = Shop.objects.select_for_update().get(pk=shop_id)
    if shop.status == ShopStatus.SUSPENDED:
        raise PermissionDenied("This shop is suspended by platform administration and cannot be modified.")
    if shop.status == ShopStatus.INACTIVE:
        raise PermissionDenied("This shop is inactive. Reactivate the shop before performing inventory operations.")

    shop_memberships = list(
        ShopMembership.objects.select_for_update()
        .filter(shop=shop)
        .order_by("id")
    )
    caller_shop_mem = next(
        (
            m
            for m in shop_memberships
            if m.organization_membership_id == caller_org_mem.id and m.status == AssignmentStatus.ACTIVE
        ),
        None,
    )
    return org, caller_org_mem, shop, caller_shop_mem


def _lock_branches_and_assignments(shop, branch_ids):
    """Canonical Step 5: Lock all target branches and their assignments in sorted ID order."""
    unique_ids = sorted({uuid.UUID(str(bid)) for bid in branch_ids if bid is not None})
    branches = list(
        Branch.objects.select_for_update()
        .filter(shop=shop, id__in=unique_ids)
        .order_by("id")
    )
    branch_map = {b.id: b for b in branches}
    for bid in unique_ids:
        if bid not in branch_map:
            raise ValidationError({"branch_id": f"Branch '{bid}' does not belong to this shop."})

    list(
        BranchAssignment.objects.select_for_update()
        .filter(branch_id__in=unique_ids)
        .order_by("id")
    )
    return branch_map


def _assert_branch_manager(caller_org_mem, caller_shop_mem, branch):
    effective_role, is_shop_wide = get_effective_branch_role(caller_org_mem, caller_shop_mem, branch)
    if is_shop_wide:
        return True
    if effective_role == BranchRole.BRANCH_MANAGER:
        return False
    raise PermissionDenied("You do not have inventory write permission for this branch.")


def _assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch):
    effective_role, is_shop_wide = get_effective_branch_role(caller_org_mem, caller_shop_mem, branch)
    if is_shop_wide:
        return True
    if effective_role in (BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF):
        return False
    raise PermissionDenied("You do not have POS operation permission for this branch.")


def _lock_products_and_variants(shop, variant_ids):
    """Canonical Step 6: Lock target Products then ProductVariants in sorted ID order."""
    unique_vids = sorted({uuid.UUID(str(vid)) for vid in variant_ids})
    prod_rows = list(
        ProductVariant.objects.filter(shop=shop, id__in=unique_vids).values_list("product_id", flat=True)
    )
    unique_pids = sorted(set(prod_rows))
    if unique_pids:
        list(Product.objects.select_for_update().filter(shop=shop, id__in=unique_pids).order_by("id"))

    variants = list(
        ProductVariant.objects.select_for_update()
        .filter(shop=shop, id__in=unique_vids)
        .select_related("product")
        .order_by("id")
    )
    variant_map = {v.id: v for v in variants}
    for vid in unique_vids:
        if vid not in variant_map:
            raise ValidationError({"variant_id": f"Product variant '{vid}' does not belong to this shop."})
    return variant_map


def _lock_and_ensure_branch_inventories(shop, pairs, create_missing=True):
    """
    Canonical Step 8: Lock all existing BranchInventory rows for (branch_id, variant_id) pairs
    in one deterministic `.order_by("id")` query; lazily create missing rows in sorted order.
    """
    sorted_pairs = sorted({(uuid.UUID(str(b_id)), uuid.UUID(str(v_id))) for b_id, v_id in pairs})
    branch_ids = sorted({b_id for b_id, _ in sorted_pairs})
    variant_ids = sorted({v_id for _, v_id in sorted_pairs})

    existing = list(
        BranchInventory.objects.select_for_update()
        .filter(shop=shop, branch_id__in=branch_ids, variant_id__in=variant_ids)
        .order_by("id")
    )
    inv_map = {(inv.branch_id, inv.variant_id): inv for inv in existing}

    if create_missing:
        for b_id, v_id in sorted_pairs:
            if (b_id, v_id) not in inv_map:
                try:
                    with transaction.atomic():
                        inv = BranchInventory.objects.create(
                            shop=shop,
                            branch_id=b_id,
                            variant_id=v_id,
                            on_hand=0,
                            reserved=0,
                        )
                except IntegrityError:
                    inv = BranchInventory.objects.select_for_update().get(branch_id=b_id, variant_id=v_id)
                inv_map[(b_id, v_id)] = inv
    return inv_map


def _check_idempotency(shop, op_type, target_id, key, payload):
    req_hash = compute_request_hash(op_type, shop.id, target_id, payload)
    existing = InventoryOperation.objects.filter(shop=shop, idempotency_key=key).first()
    if existing:
        if existing.request_hash == req_hash:
            return req_hash, existing.response_status, existing.response_payload, True
        raise ConflictError(
            "Idempotency key has already been used with a different operation, target, or request payload."
        )
    return req_hash, None, None, False


def _validate_distinct_items(raw_items):
    if not raw_items:
        raise ValidationError({"items": "At least one item is required."})
    seen = set()
    cleaned = []
    for entry in raw_items:
        vid = _canon_uuid(entry["variant_id"])
        if vid in seen:
            raise ValidationError({"items": f"Duplicate variant_id '{vid}' in items list."})
        qty = int(entry["quantity"])
        if qty <= 0:
            raise ValidationError({"items": "Item quantity must be a positive integer."})
        seen.add(vid)
        cleaned.append({"variant_id": vid, "quantity": qty})
    cleaned.sort(key=lambda x: x["variant_id"])
    return cleaned


def _normalize_serial_number_inputs(raw_serial_numbers, *, seen_global=None, field_name="serial_numbers"):
    if not raw_serial_numbers:
        return []
    seen_local = set()
    normalized = []
    for raw in raw_serial_numbers:
        norm = catalog_services.normalize_and_validate_serial_code(raw, field_name=field_name)
        if norm in seen_local or (seen_global is not None and norm in seen_global):
            raise ValidationError({field_name: f"Duplicate serial number '{norm}' in request."})
        seen_local.add(norm)
        if seen_global is not None:
            seen_global.add(norm)
        normalized.append(norm)
    return normalized


def _normalize_serial_id_inputs(raw_serial_ids, *, seen_global=None, field_name="serial_ids"):
    if not raw_serial_ids:
        return []
    seen_local = set()
    normalized = []
    for raw in raw_serial_ids:
        sid = _canon_uuid(raw)
        if sid in seen_local or (seen_global is not None and sid in seen_global):
            raise ValidationError({field_name: f"Duplicate serial_id '{sid}' in request."})
        seen_local.add(sid)
        if seen_global is not None:
            seen_global.add(sid)
        normalized.append(sid)
    return normalized


def _validate_distinct_items_with_serials(raw_items):
    if not raw_items:
        raise ValidationError({"items": "At least one item is required."})
    seen_variants = set()
    seen_serial_nums = set()
    seen_serial_ids = set()
    cleaned = []
    for entry in raw_items:
        vid = _canon_uuid(entry["variant_id"])
        if vid in seen_variants:
            raise ValidationError({"items": f"Duplicate variant_id '{vid}' in items list."})
        qty = int(entry["quantity"])
        if qty <= 0:
            raise ValidationError({"items": "Item quantity must be a positive integer."})
        seen_variants.add(vid)

        raw_snums = entry.get("serial_numbers") or []
        raw_sids = entry.get("serial_ids") or []
        if raw_snums and raw_sids:
            raise ValidationError(
                {"items": "Specify either serial_ids or serial_numbers per item, not both."}
            )
        norm_entry = {"variant_id": vid, "quantity": qty}
        if raw_snums:
            snums = _normalize_serial_number_inputs(raw_snums, seen_global=seen_serial_nums)
            if len(snums) != qty:
                raise ValidationError(
                    {"serial_numbers": f"Provided serial_numbers count ({len(snums)}) must equal quantity ({qty})."}
                )
            norm_entry["serial_numbers"] = snums
        elif raw_sids:
            sids = _normalize_serial_id_inputs(raw_sids, seen_global=seen_serial_ids)
            if len(sids) != qty:
                raise ValidationError(
                    {"serial_ids": f"Provided serial_ids count ({len(sids)}) must equal quantity ({qty})."}
                )
            norm_entry["serial_ids"] = sids
        cleaned.append(norm_entry)
    cleaned.sort(key=lambda x: x["variant_id"])
    return cleaned


def _resolve_target_serials_locked(
    shop,
    *,
    branch=None,
    require_branch_match: bool = True,
    variant=None,
    raw_serial_ids=None,
    raw_serial_numbers=None,
    allowed_statuses=(SerialStatus.IN_STOCK,),
    reference_type=None,
    reference_id=None,
):
    raw_sids = _normalize_serial_id_inputs(raw_serial_ids or [])
    raw_snums = _normalize_serial_number_inputs(raw_serial_numbers or [])
    if raw_sids and raw_snums:
        raise ValidationError({"serial_numbers": "Provide either serial_ids or serial_numbers, not both."})
    if not raw_sids and not raw_snums:
        raise ValidationError({"serial_numbers": "At least one serial_id or serial_number is required."})

    qs = ItemSerialNumber.objects.select_for_update().filter(shop=shop)
    if raw_sids:
        serials = list(qs.filter(pk__in=[uuid.UUID(s) for s in raw_sids]).order_by("id"))
        by_id = {str(s.id): s for s in serials}
        missing = [s for s in raw_sids if s not in by_id]
        if missing:
            raise ValidationError({"serial_ids": f"Serial ID '{missing[0]}' was not found in this shop."})
    else:
        serials = list(qs.filter(serial_number__in=raw_snums).order_by("id"))
        by_num = {s.serial_number: s for s in serials}
        missing = [n for n in raw_snums if n not in by_num]
        if missing:
            raise ValidationError({"serial_numbers": f"Serial number '{missing[0]}' was not found in this shop."})

    for s in serials:
        if variant is not None and (s.variant_id != variant.id or s.product_id != variant.product_id):
            raise ValidationError(
                {"serial_numbers": f"Serial '{s.serial_number}' does not belong to SKU '{variant.sku}'."}
            )
        if require_branch_match and branch is not None and s.branch_id != branch.id:
            loc = s.branch.code if s.branch_id else "IN_TRANSIT/UNASSIGNED"
            raise ValidationError(
                {"serial_numbers": f"Serial '{s.serial_number}' is currently at '{loc}', not branch '{branch.code}'."}
            )
        if allowed_statuses and s.status not in allowed_statuses:
            raise ValidationError(
                {
                    "serial_numbers": (
                        f"Serial '{s.serial_number}' is '{s.status}' and not eligible for this operation."
                    )
                }
            )
        if reference_type is not None and s.reference_type != reference_type:
            raise ValidationError(
                {"serial_numbers": f"Serial '{s.serial_number}' is reserved/linked to another reference."}
            )
        if reference_id is not None and s.reference_id != reference_id:
            raise ValidationError(
                {"serial_numbers": f"Serial '{s.serial_number}' does not belong to reference '{reference_id}'."}
            )

    return serials


def _generate_next_transfer_number(shop):
    existing = set(BranchTransfer.objects.filter(shop=shop).values_list("transfer_number", flat=True))
    seq = len(existing) + 1
    while True:
        candidate = f"TRF-{seq:05d}"
        if candidate not in existing:
            return candidate
        seq += 1


# =============================================================================
# RECEIPTS & ADJUSTMENTS
# =============================================================================


def record_stock_receipt(
    shop_id,
    branch_id,
    actor,
    validated_data,
    raw_header_key=None,
    reference_type="RECEIPT",
    reference_id=None,
):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    receipt_type = validated_data.get("receipt_type", MovementType.PURCHASE_RECEIPT)
    if receipt_type not in (MovementType.OPENING_STOCK, MovementType.PURCHASE_RECEIPT):
        raise ValidationError({"receipt_type": "Receipt type must be OPENING_STOCK or PURCHASE_RECEIPT."})

    items = _validate_distinct_items_with_serials(validated_data.get("items"))
    reference_code = (validated_data.get("reference_code") or "").strip()
    reason = (validated_data.get("reason") or "").strip()
    norm_ref_type = (reference_type or "RECEIPT").strip().upper()
    if not norm_ref_type or len(norm_ref_type) > 32:
        raise ValidationError({"reference_type": "Invalid reference_type."})
    norm_ref_id = uuid.UUID(str(reference_id)) if reference_id is not None else None

    canonical_payload = {
        "receipt_type": receipt_type,
        "reference_code": reference_code,
        "reason": reason,
        "items": items,
    }
    if norm_ref_type != "RECEIPT" or norm_ref_id is not None:
        canonical_payload["reference_type"] = norm_ref_type
        canonical_payload["reference_id"] = str(norm_ref_id) if norm_ref_id is not None else None

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            if not _is_shop_wide_inventory_manager(caller_org_mem, caller_shop_mem):
                raise PermissionDenied("Only Shop Owners or Shop-Wide Managers can seed stock during setup.")
            if receipt_type != MovementType.OPENING_STOCK:
                raise PermissionDenied("Only OPENING_STOCK receipts are permitted while shop is in PENDING_SETUP.")

        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.RECEIPT, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError(
                {"branch": "Stock receipts require an ACTIVE branch."}
            )

        variant_map = _lock_products_and_variants(shop, [i["variant_id"] for i in items])
        for i in items:
            v = variant_map[uuid.UUID(i["variant_id"])]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError(
                    {"items": f"SKU '{v.sku}' must belong to an ACTIVE product and active variant."}
                )
            if not v.product.track_serial_numbers and (i.get("serial_numbers") or i.get("serial_ids")):
                raise ValidationError(
                    {"serial_numbers": f"Product '{v.product.name}' does not have track_serial_numbers enabled."}
                )
            if v.product.track_serial_numbers and i.get("serial_ids"):
                raise ValidationError(
                    {"serial_ids": "Pass new serial_numbers (or omit to auto-generate ITEM-xxxxxx) when receiving stock."}
                )

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, uuid.UUID(i["variant_id"])) for i in items], create_missing=True
        )

        op = InventoryOperation(
            shop=shop,
            branch=branch,
            operation_type=OperationType.RECEIPT,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type=norm_ref_type,
            reference_id=norm_ref_id,
            reference_code=reference_code,
            reason=reason,
            actor=actor,
        )
        op_id = op.id
        op.save()

        reason_code = (
            ReasonCode.INITIAL_LOAD if receipt_type == MovementType.OPENING_STOCK else ReasonCode.SUPPLIER_RECEIPT
        )
        final_reason = reason or ("Opening stock load" if receipt_type == MovementType.OPENING_STOCK else "Purchase receipt")
        created_movements = []
        serials_by_variant = {}
        for i in items:
            vid = uuid.UUID(i["variant_id"])
            v = variant_map[vid]
            inv = inv_map[(branch.id, vid)]
            before = inv.on_hand
            after = before + i["quantity"]
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            if v.product.track_serial_numbers:
                supplied = i.get("serial_numbers")
                minted_list = []
                for idx in range(i["quantity"]):
                    sn = supplied[idx] if supplied else None
                    serial_obj = catalog_services.mint_serial_record_locked(
                        shop=shop,
                        product=v.product,
                        variant=v,
                        branch=branch,
                        actor=actor,
                        serial_number=sn,
                        status=SerialStatus.IN_STOCK,
                        reference_type=norm_ref_type,
                        reference_id=op_id,
                        reference_code=reference_code,
                        reason=final_reason,
                    )
                    minted_list.append(serial_obj.serial_number)
                serials_by_variant[str(vid)] = minted_list

            mv = StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=branch,
                variant=v,
                movement_type=receipt_type,
                quantity_delta=i["quantity"],
                before_on_hand=before,
                after_on_hand=after,
                reason_code=reason_code,
                reason=final_reason,
                reference_type=norm_ref_type,
                reference_id=norm_ref_id or op_id,
                reference_code=reference_code,
                actor=actor,
            )
            created_movements.append(mv)

        payload_out = serialize_operation_batch_dict(
            op, created_movements, serials_by_variant=serials_by_variant or None
        )
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_201_CREATED


def record_stock_adjustment(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    adj_type = (validated_data.get("adjustment_type") or "").strip().upper()
    if adj_type not in (
        ReasonCode.PHYSICAL_COUNT,
        ReasonCode.DAMAGE,
        ReasonCode.LOSS,
        ReasonCode.FOUND,
        ReasonCode.CORRECTION,
    ):
        raise ValidationError({"adjustment_type": "Invalid adjustment_type."})

    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required for stock adjustments."})

    variant_id_str = _canon_uuid(validated_data["variant_id"])
    reference_code = (validated_data.get("reference_code") or "").strip()

    if adj_type == ReasonCode.PHYSICAL_COUNT:
        if validated_data.get("counted_quantity") is None:
            raise ValidationError({"counted_quantity": "counted_quantity is required for PHYSICAL_COUNT."})
        counted_qty = int(validated_data["counted_quantity"])
        if counted_qty < 0:
            raise ValidationError({"counted_quantity": "counted_quantity cannot be negative."})
        canon_qty = {"counted_quantity": counted_qty}
    else:
        if validated_data.get("quantity") is None:
            raise ValidationError({"quantity": "quantity is required for this adjustment_type."})
        raw_qty = int(validated_data["quantity"])
        if raw_qty == 0:
            raise ValidationError({"quantity": "Adjustment quantity cannot be zero."})
        if adj_type in (ReasonCode.DAMAGE, ReasonCode.LOSS, ReasonCode.FOUND) and raw_qty < 0:
            raise ValidationError({"quantity": f"quantity must be positive for {adj_type}."})
        canon_qty = {"quantity": raw_qty}

    raw_sids = validated_data.get("serial_ids") or []
    raw_snums = validated_data.get("serial_numbers") or []
    if raw_sids and raw_snums:
        raise ValidationError({"serial_numbers": "Provide either serial_ids or serial_numbers, not both."})
    clean_sids = _normalize_serial_id_inputs(raw_sids) if raw_sids else None
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None

    canonical_payload = {
        "adjustment_type": adj_type,
        "variant_id": variant_id_str,
        "reason": reason,
        "reference_code": reference_code,
        **canon_qty,
    }
    if clean_sids is not None:
        canonical_payload["serial_ids"] = sorted(clean_sids)
    if clean_snums is not None:
        canonical_payload["serial_numbers"] = sorted(clean_snums)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Stock adjustments are not permitted while the shop is in PENDING_SETUP.")

        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        is_shop_wide = _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        if branch.status == BranchStatus.INACTIVE and not is_shop_wide:
            raise PermissionDenied(
                "Only Shop Owners, Organization Admins, or Shop-Wide Managers may adjust stock on an INACTIVE branch."
            )

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.ADJUSTMENT, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        vid = uuid.UUID(variant_id_str)
        variant_map = _lock_products_and_variants(shop, [vid])
        variant = variant_map[vid]
        if not variant.product.track_serial_numbers and (clean_sids is not None or clean_snums is not None):
            raise ValidationError(
                {"serial_numbers": f"Product '{variant.product.name}' does not track serial numbers."}
            )

        inv_map = _lock_and_ensure_branch_inventories(shop, [(branch.id, vid)], create_missing=True)
        inv = inv_map[(branch.id, vid)]
        before = inv.on_hand

        if adj_type == ReasonCode.PHYSICAL_COUNT:
            delta = counted_qty - before
            if delta == 0:
                raise ValidationError({"counted_quantity": "Counted quantity equals existing on_hand (no change)."})
        elif adj_type in (ReasonCode.DAMAGE, ReasonCode.LOSS):
            delta = -raw_qty
        elif adj_type == ReasonCode.FOUND:
            delta = raw_qty
        else:  # CORRECTION
            delta = raw_qty

        if delta > 0:
            if branch.status != BranchStatus.ACTIVE:
                raise ValidationError(
                    {"branch": "Positive stock increases and upward physical counts require an ACTIVE branch."}
                )
            if not variant.is_active or variant.product.status != ProductStatus.ACTIVE:
                raise ValidationError(
                    {"variant_id": "Cannot increase stock of an inactive variant or non-ACTIVE product."}
                )

        after = before + delta
        if after < inv.reserved:
            raise ValidationError(
                {"quantity": f"Insufficient available stock ({inv.available}) for negative adjustment of {abs(delta)}."}
            )

        target_serials_out = None
        if variant.product.track_serial_numbers:
            abs_delta = abs(delta)
            if delta < 0:
                if clean_sids is None and clean_snums is None:
                    raise ValidationError(
                        {
                            "serial_numbers": (
                                f"Serial-tracked SKU '{variant.sku}' requires {abs_delta} exact IN_STOCK "
                                f"serial number(s) at branch '{branch.code}' for downward adjustment."
                            )
                        }
                    )
                target_serials_out = _resolve_target_serials_locked(
                    shop,
                    branch=branch,
                    variant=variant,
                    raw_serial_ids=clean_sids,
                    raw_serial_numbers=clean_snums,
                    allowed_statuses=(SerialStatus.IN_STOCK,),
                )
                if len(target_serials_out) != abs_delta:
                    raise ValidationError(
                        {
                            "serial_numbers": (
                                f"Expected {abs_delta} serial number(s) for adjustment, got {len(target_serials_out)}."
                            )
                        }
                    )
            else:
                if clean_sids is not None:
                    raise ValidationError(
                        {"serial_ids": "Existing serial_ids cannot be used to increase stock; provide new serial_numbers or omit to auto-generate."}
                    )
                if clean_snums is not None and len(clean_snums) != abs_delta:
                    raise ValidationError(
                        {"serial_numbers": f"Expected {abs_delta} serial number(s) for positive adjustment, got {len(clean_snums)}."}
                    )

        inv.on_hand = after
        inv.save(update_fields=["on_hand", "updated_at"])

        movement_type = MovementType.ADJUSTMENT_IN if delta > 0 else MovementType.ADJUSTMENT_OUT
        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.ADJUSTMENT,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type="ADJUSTMENT",
            reference_code=reference_code,
            reason=reason,
            actor=actor,
        )

        serial_numbers_applied = []
        if variant.product.track_serial_numbers:
            if delta < 0:
                for ser in target_serials_out:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.DAMAGED,
                        actor=actor,
                        reference_type="ADJUSTMENT",
                        reference_id=op.id,
                        reference_code=reference_code,
                        reason=f"{adj_type}: {reason}",
                    )
                    serial_numbers_applied.append(ser.serial_number)
            else:
                for idx in range(delta):
                    sn = clean_snums[idx] if clean_snums else None
                    ser = catalog_services.mint_serial_record_locked(
                        shop=shop,
                        product=variant.product,
                        variant=variant,
                        branch=branch,
                        actor=actor,
                        serial_number=sn,
                        status=SerialStatus.IN_STOCK,
                        reference_type="ADJUSTMENT",
                        reference_id=op.id,
                        reference_code=reference_code,
                        reason=f"{adj_type}: {reason}",
                    )
                    serial_numbers_applied.append(ser.serial_number)

        mv = StockMovement.objects.create(
            shop=shop,
            operation=op,
            branch=branch,
            variant=variant,
            movement_type=movement_type,
            quantity_delta=delta,
            before_on_hand=before,
            after_on_hand=after,
            reason_code=adj_type,
            reason=reason,
            reference_type="ADJUSTMENT",
            reference_id=op.id,
            reference_code=reference_code,
            actor=actor,
        )
        serials_map = {str(vid): serial_numbers_applied} if serial_numbers_applied else None
        payload_out = serialize_operation_batch_dict(op, [mv], serials_by_variant=serials_map)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out, reference_id=op.id)
        return payload_out, status.HTTP_201_CREATED


# =============================================================================
# INTRA-SHOP TRANSFERS & RECOVERY
# =============================================================================


def _link_transfer_serials_locked(shop, transfer, src_branch, item_objects, variant_map, serial_inputs_by_vid):
    """
    Validate and persist explicit BranchTransferItemSerial allocations for DRAFT/DISPATCH transfers.
    `serial_inputs_by_vid` maps variant_id(UUID) -> dict with 'serial_ids' or 'serial_numbers'.
    Returns dict mapping transfer_item.id -> list[ItemSerialNumber].
    """
    BranchTransferItemSerial.objects.filter(transfer=transfer).delete()
    used_serial_ids = set()
    resolved_by_item = {}
    for it in item_objects:
        v = variant_map[it.variant_id]
        inp = serial_inputs_by_vid.get(it.variant_id) or {}
        raw_sids = inp.get("serial_ids")
        raw_snums = inp.get("serial_numbers")
        if not v.product.track_serial_numbers:
            if raw_sids or raw_snums:
                raise ValidationError(
                    {"serial_numbers": f"SKU '{v.sku}' does not have track_serial_numbers enabled."}
                )
            continue
        if not raw_sids and not raw_snums:
            continue
        serials = _resolve_target_serials_locked(
            shop,
            branch=src_branch,
            variant=v,
            raw_serial_ids=raw_sids,
            raw_serial_numbers=raw_snums,
            allowed_statuses=(SerialStatus.IN_STOCK,),
        )
        if len(serials) != it.quantity:
            raise ValidationError(
                {
                    "items": (
                        f"SKU '{v.sku}' requires {it.quantity} serial number(s), "
                        f"got {len(serials)}."
                    )
                }
            )
        for s in serials:
            if s.id in used_serial_ids:
                raise ValidationError(
                    {"items": f"Serial '{s.serial_number}' cannot be assigned twice in one transfer."}
                )
            used_serial_ids.add(s.id)
            BranchTransferItemSerial.objects.create(
                shop=shop,
                transfer=transfer,
                transfer_item=it,
                serial_item=s,
                serial_number_snapshot=s.serial_number,
            )
        resolved_by_item[it.id] = serials
    return resolved_by_item


def _arrive_transfer_serials_locked(shop, transfer, items, variant_map, arrival_branch, actor, reason):
    """Transition in-transit TRANSFER serials from RESERVED -> IN_STOCK at `arrival_branch`."""
    for it in items:
        v = variant_map[it.variant_id]
        if not v.product.track_serial_numbers:
            continue
        links = list(
            BranchTransferItemSerial.objects.select_for_update()
            .filter(transfer=transfer, transfer_item=it)
            .order_by("serial_item_id")
        )
        if len(links) != it.quantity:
            raise ConflictError(
                f"Transfer {transfer.transfer_number} is missing serial allocations for SKU '{v.sku}'."
            )
        serial_ids = [lnk.serial_item_id for lnk in links]
        serials = list(
            ItemSerialNumber.objects.select_for_update()
            .filter(shop=shop, pk__in=serial_ids)
            .order_by("id")
        )
        if len(serials) != len(serial_ids):
            raise ConflictError("Some allocated transfer serial records could not be found.")
        for s in serials:
            if s.status != SerialStatus.RESERVED or s.reference_type != "TRANSFER" or s.reference_id != transfer.id:
                raise ConflictError(
                    f"Serial '{s.serial_number}' is not held by transfer {transfer.transfer_number}."
                )
            catalog_services.transition_serial_record_locked(
                s,
                target_status=SerialStatus.IN_STOCK,
                actor=actor,
                branch=arrival_branch,
                update_branch=True,
                reference_type="TRANSFER",
                reference_id=transfer.id,
                reference_code=transfer.transfer_number,
                reason=reason,
            )


def create_transfer(shop_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    src_id = _canon_uuid(validated_data["source_branch_id"])
    dst_id = _canon_uuid(validated_data["destination_branch_id"])
    if src_id == dst_id:
        raise ValidationError({"destination_branch_id": "Source and destination branches must be distinct."})

    items = _validate_distinct_items_with_serials(validated_data.get("items"))
    notes = (validated_data.get("notes") or "").strip()
    canonical_payload = {
        "source_branch_id": src_id,
        "destination_branch_id": dst_id,
        "notes": notes,
        "items": items,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Branch transfers are not permitted while shop is in PENDING_SETUP.")

        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        src_branch = branch_map[uuid.UUID(src_id)]
        dst_branch = branch_map[uuid.UUID(dst_id)]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, src_branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_CREATE, None, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if src_branch.status != BranchStatus.ACTIVE or dst_branch.status != BranchStatus.ACTIVE:
            raise ValidationError("Both source and destination branches must be ACTIVE to create a transfer.")

        variant_map = _lock_products_and_variants(shop, [i["variant_id"] for i in items])
        for i in items:
            v = variant_map[uuid.UUID(i["variant_id"])]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError({"items": f"SKU '{v.sku}' must be active on an ACTIVE product."})

        list(BranchTransfer.objects.select_for_update().filter(shop=shop).order_by("id"))
        transfer = BranchTransfer.objects.create(
            shop=shop,
            transfer_number=_generate_next_transfer_number(shop),
            source_branch=src_branch,
            destination_branch=dst_branch,
            status=TransferStatus.DRAFT,
            notes=notes,
            created_by=actor,
        )
        created_items = [
            BranchTransferItem.objects.create(
                transfer=transfer,
                variant=variant_map[uuid.UUID(i["variant_id"])],
                quantity=i["quantity"],
            )
            for i in items
        ]
        serial_inputs = {
            uuid.UUID(i["variant_id"]): i for i in items if i.get("serial_ids") or i.get("serial_numbers")
        }
        _link_transfer_serials_locked(shop, transfer, src_branch, created_items, variant_map, serial_inputs)
        created_items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=created_items)
        InventoryOperation.objects.create(
            shop=shop,
            branch=src_branch,
            operation_type=OperationType.TRANSFER_CREATE,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            response_payload=payload_out,
            reference_type="TRANSFER",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            reason=notes,
            actor=actor,
        )
        return payload_out, status.HTTP_201_CREATED


def _preread_transfer_scope(shop, transfer_id):
    row = (
        BranchTransfer.objects.filter(shop=shop, pk=transfer_id)
        .values("id", "source_branch_id", "destination_branch_id")
        .first()
    )
    if not row:
        raise ValidationError({"transfer_id": "Transfer not found in this shop."})
    item_vids = list(
        BranchTransferItem.objects.filter(transfer_id=row["id"]).values_list("variant_id", flat=True)
    )
    return row["source_branch_id"], row["destination_branch_id"], item_vids


def edit_transfer(shop_id, transfer_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    raw_items = validated_data.get("items")
    items = _validate_distinct_items_with_serials(raw_items) if raw_items is not None else None
    notes = (validated_data["notes"] or "").strip() if "notes" in validated_data else None
    canon_payload = {}
    if items is not None:
        canon_payload["items"] = items
    if notes is not None:
        canon_payload["notes"] = notes
    if not canon_payload:
        raise ValidationError(
            {"non_field_errors": "At least one field ('notes' or 'items') must be provided to update a transfer."}
        )

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Branch transfers cannot be edited while the shop is in PENDING_SETUP.")
        src_id, dst_id, existing_vids = _preread_transfer_scope(shop, transfer_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        src_branch = branch_map[src_id]
        dst_branch = branch_map[dst_id]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, src_branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_EDIT, transfer_id, key, canon_payload
        )
        if is_replay:
            return replay_payload, replay_status

        all_vids = set(existing_vids)
        if items is not None:
            all_vids.update(uuid.UUID(i["variant_id"]) for i in items)
        variant_map = _lock_products_and_variants(shop, list(all_vids))

        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        list(BranchTransferItem.objects.select_for_update().filter(transfer=transfer).order_by("id"))

        if transfer.status != TransferStatus.DRAFT:
            raise ValidationError("Only DRAFT transfers can be edited.")
        if src_branch.status != BranchStatus.ACTIVE or dst_branch.status != BranchStatus.ACTIVE:
            raise ValidationError("Both source and destination branches must remain ACTIVE.")

        if notes is not None:
            transfer.notes = notes
            transfer.save(update_fields=["notes", "updated_at"])

        if items is not None:
            for i in items:
                v = variant_map[uuid.UUID(i["variant_id"])]
                if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                    raise ValidationError({"items": f"SKU '{v.sku}' must be active on an ACTIVE product."})
            BranchTransferItemSerial.objects.filter(transfer=transfer).delete()
            BranchTransferItem.objects.filter(transfer=transfer).delete()
            created_items = [
                BranchTransferItem.objects.create(
                    transfer=transfer,
                    variant=variant_map[uuid.UUID(i["variant_id"])],
                    quantity=i["quantity"],
                )
                for i in items
            ]
            serial_inputs = {
                uuid.UUID(i["variant_id"]): i for i in items if i.get("serial_ids") or i.get("serial_numbers")
            }
            _link_transfer_serials_locked(shop, transfer, src_branch, created_items, variant_map, serial_inputs)

        new_items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=new_items)
        InventoryOperation.objects.create(
            shop=shop,
            branch=src_branch,
            operation_type=OperationType.TRANSFER_EDIT,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            reference_type="TRANSFER",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            actor=actor,
        )
        return payload_out, status.HTTP_200_OK


def cancel_transfer(shop_id, transfer_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    canonical_payload = {"reason": reason}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Branch transfers cannot be cancelled while the shop is in PENDING_SETUP.")
        src_id, dst_id, existing_vids = _preread_transfer_scope(shop, transfer_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        src_branch = branch_map[src_id]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, src_branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_CANCEL, transfer_id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if existing_vids:
            _lock_products_and_variants(shop, existing_vids)

        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        items = list(BranchTransferItem.objects.select_for_update().filter(transfer=transfer).order_by("id"))
        if transfer.status != TransferStatus.DRAFT:
            raise ConflictError("Only DRAFT transfers can be cancelled.")

        transfer.status = TransferStatus.CANCELLED
        transfer.cancelled_by = actor
        transfer.cancelled_at = timezone.now()
        if reason:
            transfer.recovery_reason = reason
        transfer.save(update_fields=["status", "cancelled_by", "cancelled_at", "recovery_reason", "updated_at"])

        payload_out = serialize_transfer_dict(transfer, items=items)
        InventoryOperation.objects.create(
            shop=shop,
            branch=src_branch,
            operation_type=OperationType.TRANSFER_CANCEL,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
            reference_type="TRANSFER",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            reason=reason,
            actor=actor,
        )
        return payload_out, status.HTTP_200_OK


def dispatch_transfer(shop_id, transfer_id, actor, validated_data=None, raw_header_key=None):
    validated_data = validated_data or {}
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    raw_override_items = validated_data.get("items") or []
    override_by_vid = {}
    canon_payload = {}
    if raw_override_items:
        seen_ovr_vids = set()
        seen_snums = set()
        seen_sids = set()
        canon_ovr = []
        for entry in raw_override_items:
            vid = _canon_uuid(entry["variant_id"])
            if vid in seen_ovr_vids:
                raise ValidationError({"items": f"Duplicate variant_id '{vid}' in dispatch serials."})
            seen_ovr_vids.add(vid)
            raw_sids = entry.get("serial_ids") or []
            raw_snums = entry.get("serial_numbers") or []
            if raw_sids and raw_snums:
                raise ValidationError({"items": "Specify either serial_ids or serial_numbers per item, not both."})
            rec = {"variant_id": vid}
            if raw_sids:
                rec["serial_ids"] = _normalize_serial_id_inputs(raw_sids, seen_global=seen_sids)
            elif raw_snums:
                rec["serial_numbers"] = _normalize_serial_number_inputs(raw_snums, seen_global=seen_snums)
            else:
                raise ValidationError({"items": "Provide serial_ids or serial_numbers when specifying dispatch items."})
            override_by_vid[uuid.UUID(vid)] = rec
            canon_ovr.append(rec)
        canon_ovr.sort(key=lambda x: x["variant_id"])
        canon_payload["items"] = canon_ovr

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Branch transfers cannot be dispatched while shop is in PENDING_SETUP.")

        src_id, dst_id, item_vids = _preread_transfer_scope(shop, transfer_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        src_branch = branch_map[src_id]
        dst_branch = branch_map[dst_id]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, src_branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_DISPATCH, transfer_id, key, canon_payload
        )
        if is_replay:
            return replay_payload, replay_status

        variant_map = _lock_products_and_variants(shop, item_vids)
        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        items = list(
            BranchTransferItem.objects.select_for_update()
            .filter(transfer=transfer)
            .prefetch_related("serial_links")
            .order_by("id")
        )

        if transfer.status != TransferStatus.DRAFT:
            raise ConflictError(f"Cannot dispatch transfer in '{transfer.status}' status.")
        if src_branch.status != BranchStatus.ACTIVE or dst_branch.status != BranchStatus.ACTIVE:
            raise ValidationError("Both source and destination branches must be ACTIVE to dispatch.")

        for it in items:
            v = variant_map[it.variant_id]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError(f"Cannot dispatch inactive variant or non-ACTIVE product '{v.sku}'.")

        for extra_vid in override_by_vid:
            if extra_vid not in {it.variant_id for it in items}:
                raise ValidationError({"items": f"Variant '{extra_vid}' is not part of this transfer."})

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(src_branch.id, it.variant_id) for it in items], create_missing=False
        )
        for it in items:
            inv = inv_map.get((src_branch.id, it.variant_id))
            avail = inv.available if inv else 0
            if avail < it.quantity:
                raise ValidationError(
                    {"items": f"Insufficient available stock for SKU '{variant_map[it.variant_id].sku}' ({avail} < {it.quantity})."}
                )

        # Resolve and validate serials for any serial-tracked transfer items BEFORE mutating stock
        serials_to_dispatch = {}
        seen_dispatch_serial_ids = set()
        for it in items:
            v = variant_map[it.variant_id]
            ovr = override_by_vid.get(it.variant_id)
            if not v.product.track_serial_numbers:
                if ovr:
                    raise ValidationError(
                        {"serial_numbers": f"SKU '{v.sku}' does not have track_serial_numbers enabled."}
                    )
                continue

            if ovr:
                resolved = _resolve_target_serials_locked(
                    shop,
                    branch=src_branch,
                    variant=v,
                    raw_serial_ids=ovr.get("serial_ids"),
                    raw_serial_numbers=ovr.get("serial_numbers"),
                    allowed_statuses=(SerialStatus.IN_STOCK,),
                )
            else:
                links = list(it.serial_links.all())
                if not links:
                    raise ValidationError(
                        {
                            "items": (
                                f"Serial-tracked SKU '{v.sku}' requires {it.quantity} exact IN_STOCK serial "
                                f"number(s) at branch '{src_branch.code}' to dispatch."
                            )
                        }
                    )
                resolved = _resolve_target_serials_locked(
                    shop,
                    branch=src_branch,
                    variant=v,
                    raw_serial_ids=[lnk.serial_item_id for lnk in links],
                    allowed_statuses=(SerialStatus.IN_STOCK,),
                )

            if len(resolved) != it.quantity:
                raise ValidationError(
                    {
                        "items": (
                            f"SKU '{v.sku}' transfer quantity is {it.quantity}, but {len(resolved)} serial(s) were selected."
                        )
                    }
                )
            for s in resolved:
                if s.id in seen_dispatch_serial_ids:
                    raise ValidationError(
                        {"items": f"Serial '{s.serial_number}' cannot appear twice in one transfer."}
                    )
                seen_dispatch_serial_ids.add(s.id)
            serials_to_dispatch[it.id] = (it, resolved)

        if override_by_vid:
            for it_id, (it, resolved) in serials_to_dispatch.items():
                BranchTransferItemSerial.objects.filter(transfer=transfer, transfer_item=it).delete()
                for s in resolved:
                    BranchTransferItemSerial.objects.create(
                        shop=shop,
                        transfer=transfer,
                        transfer_item=it,
                        serial_item=s,
                        serial_number_snapshot=s.serial_number,
                    )

        op = InventoryOperation.objects.create(
            shop=shop,
            branch=src_branch,
            operation_type=OperationType.TRANSFER_DISPATCH,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="TRANSFER",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            actor=actor,
        )
        for it in items:
            inv = inv_map[(src_branch.id, it.variant_id)]
            before = inv.on_hand
            after = before - it.quantity
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            if it.id in serials_to_dispatch:
                _, resolved = serials_to_dispatch[it.id]
                for s in resolved:
                    catalog_services.transition_serial_record_locked(
                        s,
                        target_status=SerialStatus.RESERVED,
                        actor=actor,
                        branch=None,
                        update_branch=True,
                        reference_type="TRANSFER",
                        reference_id=transfer.id,
                        reference_code=transfer.transfer_number,
                        reason=f"Transfer {transfer.transfer_number} dispatched to {dst_branch.code}",
                    )

            StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=src_branch,
                variant=variant_map[it.variant_id],
                movement_type=MovementType.TRANSFER_OUT,
                quantity_delta=-it.quantity,
                before_on_hand=before,
                after_on_hand=after,
                reason_code=ReasonCode.BRANCH_TRANSFER,
                reason=f"Transfer {transfer.transfer_number} dispatched to {dst_branch.code}",
                reference_type="TRANSFER",
                reference_id=transfer.id,
                reference_code=transfer.transfer_number,
                actor=actor,
            )

        transfer.status = TransferStatus.DISPATCHED
        transfer.dispatched_by = actor
        transfer.dispatched_at = timezone.now()
        transfer.save(update_fields=["status", "dispatched_by", "dispatched_at", "updated_at"])

        items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=items)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_200_OK


def receive_transfer(shop_id, transfer_id, actor, validated_data=None, raw_header_key=None):
    validated_data = validated_data or {}
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Branch transfers cannot be received while the shop is in PENDING_SETUP.")
        src_id, dst_id, item_vids = _preread_transfer_scope(shop, transfer_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        dst_branch = branch_map[dst_id]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, dst_branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_RECEIVE, transfer_id, key, {}
        )
        if is_replay:
            return replay_payload, replay_status

        variant_map = _lock_products_and_variants(shop, item_vids)
        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        items = list(BranchTransferItem.objects.select_for_update().filter(transfer=transfer).order_by("id"))

        if transfer.status != TransferStatus.DISPATCHED:
            raise ConflictError(f"Cannot receive transfer in '{transfer.status}' status.")
        if dst_branch.status != BranchStatus.ACTIVE:
            raise ValidationError(
                {
                    "destination_branch": (
                        f"Destination branch is {dst_branch.status}. Use return or redirect recovery instead."
                    )
                }
            )

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(dst_branch.id, it.variant_id) for it in items], create_missing=True
        )
        _arrive_transfer_serials_locked(
            shop,
            transfer,
            items,
            variant_map,
            dst_branch,
            actor,
            f"Transfer {transfer.transfer_number} received at {dst_branch.code}",
        )
        op = InventoryOperation.objects.create(
            shop=shop,
            branch=dst_branch,
            operation_type=OperationType.TRANSFER_RECEIVE,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="TRANSFER",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            actor=actor,
        )
        for it in items:
            inv = inv_map[(dst_branch.id, it.variant_id)]
            before = inv.on_hand
            after = before + it.quantity
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=dst_branch,
                variant=variant_map[it.variant_id],
                movement_type=MovementType.TRANSFER_IN,
                quantity_delta=it.quantity,
                before_on_hand=before,
                after_on_hand=after,
                reason_code=ReasonCode.BRANCH_TRANSFER,
                reason=f"Transfer {transfer.transfer_number} received from {branch_map[src_id].code}",
                reference_type="TRANSFER",
                reference_id=transfer.id,
                reference_code=transfer.transfer_number,
                actor=actor,
            )

        transfer.status = TransferStatus.RECEIVED
        transfer.received_branch = dst_branch
        transfer.received_by = actor
        transfer.received_at = timezone.now()
        transfer.save(update_fields=["status", "received_branch", "received_by", "received_at", "updated_at"])

        items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=items)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_200_OK


def return_dispatched_transfer(shop_id, transfer_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required to return a dispatched transfer."})
    canonical_payload = {"reason": reason}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if not _is_shop_wide_inventory_manager(caller_org_mem, caller_shop_mem):
            raise PermissionDenied(
                "Only Shop Owners, Organization Admins, or Shop-Wide Managers may recover dispatched transfers."
            )

        src_id, dst_id, item_vids = _preread_transfer_scope(shop, transfer_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id])
        src_branch = branch_map[src_id]

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_RETURN, transfer_id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        variant_map = _lock_products_and_variants(shop, item_vids)
        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        items = list(BranchTransferItem.objects.select_for_update().filter(transfer=transfer).order_by("id"))

        if transfer.status != TransferStatus.DISPATCHED:
            raise ConflictError(f"Cannot return transfer in '{transfer.status}' status.")
        if src_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"source_branch": "Source branch must be ACTIVE to return stock to source."})

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(src_branch.id, it.variant_id) for it in items], create_missing=True
        )
        _arrive_transfer_serials_locked(
            shop,
            transfer,
            items,
            variant_map,
            src_branch,
            actor,
            f"Returned transfer {transfer.transfer_number} to source {src_branch.code}: {reason}",
        )
        op = InventoryOperation.objects.create(
            shop=shop,
            branch=src_branch,
            operation_type=OperationType.TRANSFER_RETURN,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="TRANSFER_RETURN",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            reason=reason,
            actor=actor,
        )
        for it in items:
            inv = inv_map[(src_branch.id, it.variant_id)]
            before = inv.on_hand
            after = before + it.quantity
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=src_branch,
                variant=variant_map[it.variant_id],
                movement_type=MovementType.TRANSFER_IN,
                quantity_delta=it.quantity,
                before_on_hand=before,
                after_on_hand=after,
                reason_code=ReasonCode.TRANSFER_RECOVERY,
                reason=f"Returned transfer {transfer.transfer_number} to source: {reason}",
                reference_type="TRANSFER_RETURN",
                reference_id=transfer.id,
                reference_code=transfer.transfer_number,
                actor=actor,
            )

        transfer.status = TransferStatus.RETURNED
        transfer.recovery_reason = reason
        transfer.returned_by = actor
        transfer.returned_at = timezone.now()
        transfer.save(update_fields=["status", "recovery_reason", "returned_by", "returned_at", "updated_at"])

        items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=items)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_200_OK


def redirect_dispatched_transfer(shop_id, transfer_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    target_branch_id = _canon_uuid(validated_data["target_branch_id"])
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required to redirect a dispatched transfer."})
    canonical_payload = {"target_branch_id": target_branch_id, "reason": reason}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if not _is_shop_wide_inventory_manager(caller_org_mem, caller_shop_mem):
            raise PermissionDenied(
                "Only Shop Owners, Organization Admins, or Shop-Wide Managers may redirect dispatched transfers."
            )

        src_id, dst_id, item_vids = _preread_transfer_scope(shop, transfer_id)
        target_uuid = uuid.UUID(target_branch_id)
        branch_map = _lock_branches_and_assignments(shop, [src_id, dst_id, target_uuid])
        target_branch = branch_map[target_uuid]

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.TRANSFER_REDIRECT, transfer_id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        variant_map = _lock_products_and_variants(shop, item_vids)
        transfer = BranchTransfer.objects.select_for_update().get(shop=shop, pk=transfer_id)
        items = list(BranchTransferItem.objects.select_for_update().filter(transfer=transfer).order_by("id"))

        if transfer.status != TransferStatus.DISPATCHED:
            raise ConflictError(f"Cannot redirect transfer in '{transfer.status}' status.")
        if target_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"target_branch_id": "Redirect target branch must be ACTIVE."})

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(target_branch.id, it.variant_id) for it in items], create_missing=True
        )
        _arrive_transfer_serials_locked(
            shop,
            transfer,
            items,
            variant_map,
            target_branch,
            actor,
            f"Redirected transfer {transfer.transfer_number} to {target_branch.code}: {reason}",
        )
        op = InventoryOperation.objects.create(
            shop=shop,
            branch=target_branch,
            operation_type=OperationType.TRANSFER_REDIRECT,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="TRANSFER_REDIRECT",
            reference_id=transfer.id,
            reference_code=transfer.transfer_number,
            reason=reason,
            actor=actor,
        )
        for it in items:
            inv = inv_map[(target_branch.id, it.variant_id)]
            before = inv.on_hand
            after = before + it.quantity
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=target_branch,
                variant=variant_map[it.variant_id],
                movement_type=MovementType.TRANSFER_IN,
                quantity_delta=it.quantity,
                before_on_hand=before,
                after_on_hand=after,
                reason_code=ReasonCode.TRANSFER_RECOVERY,
                reason=f"Redirected transfer {transfer.transfer_number} to {target_branch.code}: {reason}",
                reference_type="TRANSFER_REDIRECT",
                reference_id=transfer.id,
                reference_code=transfer.transfer_number,
                actor=actor,
            )

        transfer.status = TransferStatus.RECEIVED
        transfer.received_branch = target_branch
        transfer.recovery_reason = reason
        transfer.received_by = actor
        transfer.received_at = timezone.now()
        transfer.save(
            update_fields=[
                "status",
                "received_branch",
                "recovery_reason",
                "received_by",
                "received_at",
                "updated_at",
            ]
        )

        items = list(
            transfer.items.select_related("variant__product").prefetch_related("serial_links").order_by("variant__sku")
        )
        payload_out = serialize_transfer_dict(transfer, items=items)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_200_OK


# =============================================================================
# MOVEMENT REVERSAL SERVICE
# =============================================================================


def reverse_stock_movement(shop_id, movement_id, actor, validated_data, raw_header_key=None):
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required to reverse a stock movement."})
    canonical_payload = {"reason": reason}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        mov_row = (
            StockMovement.objects.filter(shop=shop, pk=movement_id)
            .values("id", "branch_id", "variant_id", "movement_type", "quantity_delta")
            .first()
        )
        if not mov_row:
            raise ValidationError({"movement_id": "Stock movement not found in this shop."})

        branch_map = _lock_branches_and_assignments(shop, [mov_row["branch_id"]])
        branch = branch_map[mov_row["branch_id"]]
        is_shop_wide = _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        if shop.status == ShopStatus.PENDING_SETUP:
            if not is_shop_wide or mov_row["movement_type"] != MovementType.OPENING_STOCK:
                raise PermissionDenied(
                    "Only Shop-Wide Managers may reverse OPENING_STOCK during PENDING_SETUP."
                )

        if not is_shop_wide:
            # BRANCH_MANAGER rules: ONLY branch-local ADJUSTMENT_IN/OUT on assigned ACTIVE branch
            if branch.status != BranchStatus.ACTIVE:
                raise PermissionDenied("Branch Managers cannot reverse movements on non-ACTIVE branches.")
            if mov_row["movement_type"] not in (MovementType.ADJUSTMENT_IN, MovementType.ADJUSTMENT_OUT):
                raise PermissionDenied("Branch Managers can only reverse branch-local stock adjustments.")

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.REVERSAL, movement_id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if mov_row["movement_type"] in (
            MovementType.TRANSFER_OUT,
            MovementType.TRANSFER_IN,
            MovementType.REVERSAL_IN,
            MovementType.REVERSAL_OUT,
            MovementType.SALE_DEDUCTION,
            MovementType.CUSTOMER_RETURN,
            MovementType.ONLINE_ORDER_OUT,
        ):
            raise ValidationError(
                {"movement_id": f"Movements of type '{mov_row['movement_type']}' cannot be reversed directly."}
            )

        variant_map = _lock_products_and_variants(shop, [mov_row["variant_id"]])
        variant = variant_map[mov_row["variant_id"]]

        # Check duplicate reversal under locks
        target_mv = StockMovement.objects.select_related("reversal_movement").get(shop=shop, pk=movement_id)
        try:
            _ = target_mv.reversal_movement
            raise ConflictError("This stock movement has already been reversed.")
        except StockMovement.DoesNotExist:
            pass

        inv_map = _lock_and_ensure_branch_inventories(shop, [(branch.id, variant.id)], create_missing=True)
        inv = inv_map[(branch.id, variant.id)]
        before = inv.on_hand
        rev_delta = -target_mv.quantity_delta
        after = before + rev_delta

        if after < inv.reserved:
            raise ValidationError(
                {
                    "movement_id": (
                        f"Cannot reverse movement (+{target_mv.quantity_delta}): "
                        f"only {inv.available} available units remain at branch {branch.code}."
                    )
                }
            )

        serials_to_retire = []
        if variant.product.track_serial_numbers:
            if target_mv.quantity_delta < 0:
                raise ValidationError(
                    {
                        "movement_id": (
                            "Outflow adjustments on serial-tracked SKUs retire specific serial numbers "
                            "and cannot be silently restored via movement reversal."
                        )
                    }
                )
            minted_ids = list(
                ItemSerialEvent.objects.filter(
                    shop=shop,
                    serial_item__variant=variant,
                    from_status="",
                    reference_id=target_mv.operation_id,
                ).values_list("serial_item_id", flat=True)
            )
            if minted_ids:
                serials_to_retire = list(
                    ItemSerialNumber.objects.select_for_update()
                    .filter(shop=shop, variant=variant, pk__in=minted_ids)
                    .order_by("id")
                )
            else:
                serials_to_retire = list(
                    ItemSerialNumber.objects.select_for_update()
                    .filter(shop=shop, variant=variant, reference_id=target_mv.operation_id)
                    .order_by("id")
                )
            eligible = [
                s
                for s in serials_to_retire
                if s.branch_id == branch.id and s.status == SerialStatus.IN_STOCK
            ]
            if len(eligible) < abs(rev_delta):
                raise ValidationError(
                    {
                        "movement_id": (
                            f"Cannot reverse receipt/adjustment for SKU '{variant.sku}': "
                            f"only {len(eligible)} of {abs(rev_delta)} linked serials remain IN_STOCK at branch {branch.code}."
                        )
                    }
                )
            serials_to_retire = eligible[: abs(rev_delta)]

        inv.on_hand = after
        inv.save(update_fields=["on_hand", "updated_at"])

        rev_type = MovementType.REVERSAL_IN if rev_delta > 0 else MovementType.REVERSAL_OUT
        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.REVERSAL,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type="MOVEMENT_REVERSAL",
            reference_id=target_mv.id,
            reference_code=target_mv.reference_code,
            reason=reason,
            actor=actor,
        )
        retired_serial_numbers = []
        for s in serials_to_retire:
            catalog_services.transition_serial_record_locked(
                s,
                target_status=SerialStatus.DAMAGED,
                actor=actor,
                reference_type="MOVEMENT_REVERSAL",
                reference_id=op.id,
                reference_code=target_mv.reference_code,
                reason=f"Movement reversal: {reason}",
            )
            retired_serial_numbers.append(s.serial_number)

        rev_mv = StockMovement.objects.create(
            shop=shop,
            operation=op,
            branch=branch,
            variant=variant,
            movement_type=rev_type,
            quantity_delta=rev_delta,
            before_on_hand=before,
            after_on_hand=after,
            reversed_movement=target_mv,
            reason_code=ReasonCode.MOVEMENT_REVERSAL,
            reason=reason,
            reference_type="MOVEMENT_REVERSAL",
            reference_id=target_mv.id,
            reference_code=target_mv.reference_code,
            actor=actor,
        )
        serials_map = {str(variant.id): retired_serial_numbers} if retired_serial_numbers else None
        payload_out = serialize_operation_batch_dict(op, [rev_mv], serials_by_variant=serials_map)
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_201_CREATED


def record_sale_deduction(
    shop_id,
    branch_id,
    actor,
    validated_data,
    raw_header_key=None,
    reference_type="POS_SALE",
    reference_id=None,
    serial_ids_by_variant=None,
    from_reserved_for_pos: bool = False,
):
    """
    Atomically deduct branch stock for a completed POS counter sale.
    Validates branch POS operator permission, branch & product active status,
    idempotency replay/conflict, and sufficient available/reserved inventory.
    """
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    items = _validate_distinct_items(validated_data.get("items"))
    reference_code = (validated_data.get("reference_code") or "").strip()
    reason = (validated_data.get("reason") or "").strip()
    norm_ref_type = (reference_type or "POS_SALE").strip().upper()
    if not norm_ref_type or len(norm_ref_type) > 32:
        raise ValidationError({"reference_type": "Invalid reference_type."})
    norm_ref_id = uuid.UUID(str(reference_id)) if reference_id is not None else None

    canonical_payload = {
        "movement_type": MovementType.SALE_DEDUCTION,
        "reference_code": reference_code,
        "reason": reason,
        "items": items,
        "reference_type": norm_ref_type,
        "reference_id": str(norm_ref_id) if norm_ref_id is not None else None,
    }
    if serial_ids_by_variant:
        canonical_payload["serial_ids_by_variant"] = {
            str(k): sorted(str(x) for x in v) for k, v in sorted(serial_ids_by_variant.items())
        }
    if from_reserved_for_pos:
        canonical_payload["from_reserved_for_pos"] = True

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS sale stock deductions require an ACTIVE shop."})

        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.SALE_DEDUCTION, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS sales require an ACTIVE branch."})

        variant_map = _lock_products_and_variants(shop, [i["variant_id"] for i in items])
        for i in items:
            v = variant_map[uuid.UUID(i["variant_id"])]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError(
                    {"items": f"SKU '{v.sku}' must belong to an ACTIVE product and active variant."}
                )

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, uuid.UUID(i["variant_id"])) for i in items], create_missing=False
        )
        serials_locked_by_vid = {}
        for i in items:
            vid_str = i["variant_id"]
            vid = uuid.UUID(vid_str)
            qty = i["quantity"]
            v = variant_map[vid]
            inv = inv_map.get((branch.id, vid))
            req_sids = (serial_ids_by_variant or {}).get(vid_str)
            if v.product.track_serial_numbers:
                if from_reserved_for_pos:
                    if inv is None or inv.reserved < qty or inv.on_hand < qty:
                        raise ValidationError(
                            {
                                "items": (
                                    f"Insufficient reserved stock for SKU '{v.sku}' at branch {branch.code}: "
                                    f"requested {qty}, reserved {inv.reserved if inv else 0}."
                                )
                            }
                        )
                else:
                    avail = inv.available if inv else 0
                    if avail < qty:
                        raise ValidationError(
                            {
                                "items": (
                                    f"Insufficient available stock for SKU '{v.sku}' at branch {branch.code}: "
                                    f"requested {qty}, available {avail}."
                                )
                            }
                        )
                if not req_sids or len(req_sids) != qty:
                    raise ValidationError(
                        {
                            "items": (
                                f"Serial-tracked SKU '{v.sku}' requires {qty} exact serial number(s)."
                            )
                        }
                    )
                allowed_st = (SerialStatus.RESERVED,) if from_reserved_for_pos else (SerialStatus.IN_STOCK,)
                resolved = _resolve_target_serials_locked(
                    shop,
                    branch=branch,
                    variant=v,
                    raw_serial_ids=req_sids,
                    allowed_statuses=allowed_st,
                    reference_type=("POS_SALE" if from_reserved_for_pos else None),
                    reference_id=(norm_ref_id if from_reserved_for_pos else None),
                )
                serials_locked_by_vid[vid_str] = resolved
            else:
                if req_sids:
                    raise ValidationError(
                        {"items": f"Non-serialized SKU '{v.sku}' cannot include serial numbers."}
                    )
                avail = inv.available if inv else 0
                if avail < qty:
                    raise ValidationError(
                        {
                            "items": (
                                f"Insufficient available stock for SKU '{v.sku}' at branch {branch.code}: "
                                f"requested {qty}, available {avail}."
                            )
                        }
                    )

        op = InventoryOperation(
            shop=shop,
            branch=branch,
            operation_type=OperationType.SALE_DEDUCTION,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type=norm_ref_type,
            reference_id=norm_ref_id,
            reference_code=reference_code,
            reason=reason,
            actor=actor,
        )
        op_id = op.id
        op.save()

        final_reason = reason or f"POS sale deduction {reference_code}".strip()
        created_movements = []
        serial_nums_out = {}
        for i in items:
            vid_str = i["variant_id"]
            vid = uuid.UUID(vid_str)
            qty = i["quantity"]
            inv = inv_map[(branch.id, vid)]
            before = inv.on_hand
            after = before - qty
            inv.on_hand = after
            update_flds = ["on_hand", "updated_at"]
            if variant_map[vid].product.track_serial_numbers and from_reserved_for_pos:
                inv.reserved -= qty
                update_flds.append("reserved")
            inv.save(update_fields=update_flds)

            if vid_str in serials_locked_by_vid:
                sn_list = []
                for ser in serials_locked_by_vid[vid_str]:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.SOLD,
                        actor=actor,
                        reference_type=norm_ref_type,
                        reference_id=norm_ref_id or op_id,
                        reference_code=reference_code,
                        reason=final_reason,
                    )
                    sn_list.append(ser.serial_number)
                serial_nums_out[vid_str] = sn_list

            mv = StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=branch,
                variant=variant_map[vid],
                movement_type=MovementType.SALE_DEDUCTION,
                quantity_delta=-qty,
                before_on_hand=before,
                after_on_hand=after,
                reason_code="",
                reason=final_reason,
                reference_type=norm_ref_type,
                reference_id=norm_ref_id or op_id,
                reference_code=reference_code,
                actor=actor,
            )
            created_movements.append(mv)

        payload_out = serialize_operation_batch_dict(
            op, created_movements, serials_by_variant=serial_nums_out or None
        )
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_201_CREATED


def record_customer_return(
    shop_id,
    branch_id,
    actor,
    validated_data,
    raw_header_key=None,
    reference_type="POS_RETURN",
    reference_id=None,
    serial_ids_by_variant=None,
):
    """
    Atomically restock sellable returned units for a completed POS or marketplace customer return.
    Requires Branch Manager+ permission, ACTIVE shop and branch, ACTIVE product/variant,
    and valid idempotency before modifying BranchInventory and StockMovement.
    """
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    items = _validate_distinct_items(validated_data.get("items"))
    reference_code = (validated_data.get("reference_code") or "").strip()
    reason = (validated_data.get("reason") or "").strip()
    norm_ref_type = (reference_type or "POS_RETURN").strip().upper()
    if not norm_ref_type or len(norm_ref_type) > 32:
        raise ValidationError({"reference_type": "Invalid reference_type."})
    norm_ref_id = uuid.UUID(str(reference_id)) if reference_id is not None else None

    canonical_payload = {
        "movement_type": MovementType.CUSTOMER_RETURN,
        "reference_code": reference_code,
        "reason": reason,
        "items": items,
        "reference_type": norm_ref_type,
        "reference_id": str(norm_ref_id) if norm_ref_id is not None else None,
    }
    if serial_ids_by_variant:
        canonical_payload["serial_ids_by_variant"] = {
            str(k): sorted(str(x) for x in v) for k, v in sorted(serial_ids_by_variant.items())
        }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Customer return restocks require an ACTIVE shop."})

        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.CUSTOMER_RETURN, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "Customer return restocks require an ACTIVE branch."})

        variant_map = _lock_products_and_variants(shop, [i["variant_id"] for i in items])
        for i in items:
            v = variant_map[uuid.UUID(i["variant_id"])]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError(
                    {
                        "items": (
                            f"SKU '{v.sku}' is inactive or belongs to an inactive/archived product "
                            "and cannot be restocked to sellable inventory."
                        )
                    }
                )

        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, uuid.UUID(i["variant_id"])) for i in items], create_missing=True
        )

        serials_locked_by_vid = {}
        for i in items:
            vid_str = i["variant_id"]
            vid = uuid.UUID(vid_str)
            qty = i["quantity"]
            v = variant_map[vid]
            req_sids = (serial_ids_by_variant or {}).get(vid_str)
            if v.product.track_serial_numbers:
                if not req_sids or len(req_sids) != qty:
                    raise ValidationError(
                        {"items": f"Serial-tracked SKU '{v.sku}' requires {qty} exact RETURNED serial ID(s) to restock."}
                    )
                resolved = _resolve_target_serials_locked(
                    shop,
                    branch=branch,
                    require_branch_match=False,
                    variant=v,
                    raw_serial_ids=req_sids,
                    allowed_statuses=(SerialStatus.RETURNED,),
                )
                for ser in resolved:
                    if ser.branch_id is not None and ser.branch_id != branch.id:
                        raise ValidationError(
                            {
                                "items": (
                                    f"Returned serial '{ser.serial_number}' belongs to branch '{ser.branch.code}', "
                                    f"not '{branch.code}'."
                                )
                            }
                        )
                serials_locked_by_vid[vid_str] = resolved
            elif req_sids:
                raise ValidationError(
                    {"items": f"Non-serialized SKU '{v.sku}' cannot include serial numbers."}
                )

        op = InventoryOperation(
            shop=shop,
            branch=branch,
            operation_type=OperationType.CUSTOMER_RETURN,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type=norm_ref_type,
            reference_id=norm_ref_id,
            reference_code=reference_code,
            reason=reason,
            actor=actor,
        )
        op_id = op.id
        op.save()

        final_reason = reason or f"Customer return restock {reference_code}".strip()
        created_movements = []
        serial_nums_out = {}
        for i in items:
            vid_str = i["variant_id"]
            vid = uuid.UUID(vid_str)
            qty = i["quantity"]
            inv = inv_map[(branch.id, vid)]
            before = inv.on_hand
            after = before + qty
            inv.on_hand = after
            inv.save(update_fields=["on_hand", "updated_at"])

            if vid_str in serials_locked_by_vid:
                sn_list = []
                for ser in serials_locked_by_vid[vid_str]:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.IN_STOCK,
                        actor=actor,
                        branch=branch,
                        update_branch=(ser.branch_id != branch.id),
                        reference_type=norm_ref_type,
                        reference_id=norm_ref_id or op_id,
                        reference_code=reference_code,
                        reason=final_reason,
                    )
                    sn_list.append(ser.serial_number)
                serial_nums_out[vid_str] = sn_list

            mv = StockMovement.objects.create(
                shop=shop,
                operation=op,
                branch=branch,
                variant=variant_map[vid],
                movement_type=MovementType.CUSTOMER_RETURN,
                quantity_delta=qty,
                before_on_hand=before,
                after_on_hand=after,
                reason_code="",
                reason=final_reason,
                reference_type=norm_ref_type,
                reference_id=norm_ref_id or op_id,
                reference_code=reference_code,
                actor=actor,
            )
            created_movements.append(mv)

        payload_out = serialize_operation_batch_dict(
            op, created_movements, serials_by_variant=serial_nums_out or None
        )
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status.HTTP_201_CREATED


# =============================================================================
# MARKETPLACE ORDER RESERVATION, RELEASE & FULFILLMENT (PHASE 9)
# =============================================================================


class InventoryIntegrityError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Inventory operation state inconsistency detected."
    default_code = "inventory_integrity_error"


def _normalize_marketplace_items(raw_items):
    """Validate and deterministically sort distinct (branch_id, variant_id, quantity) entries."""
    if not raw_items:
        raise ValidationError({"items": "At least one marketplace inventory item is required."})
    seen = set()
    cleaned = []
    for entry in raw_items:
        bid = uuid.UUID(str(entry["branch_id"]))
        vid = uuid.UUID(str(entry["variant_id"]))
        qty = int(entry["quantity"])
        if qty <= 0:
            raise ValidationError({"items": "Item quantity must be a positive integer."})
        pair = (bid, vid)
        if pair in seen:
            raise ValidationError({"items": f"Duplicate (branch_id, variant_id) pair '{bid}/{vid}'."})
        seen.add(pair)
        cleaned.append({"branch_id": bid, "variant_id": vid, "quantity": qty})
    cleaned.sort(key=lambda x: (str(x["branch_id"]), str(x["variant_id"])))
    return cleaned


def _canonical_marketplace_payload(items):
    return {
        "items": [
            {
                "branch_id": str(it["branch_id"]),
                "variant_id": str(it["variant_id"]),
                "quantity": it["quantity"],
            }
            for it in items
        ]
    }


def _verify_existing_marketplace_op_and_replay(
    shop,
    op_type,
    shop_order_uuid,
    key,
    req_hash,
    items,
    inv_map,
    expected_reserved_map=None,
):
    """
    Verify hash binding and live inventory/order consistency before replaying
    a persisted deterministic marketplace InventoryOperation.
    """
    existing = InventoryOperation.objects.select_for_update().filter(shop=shop, idempotency_key=key).first()
    if existing is None:
        return None

    if (
        existing.operation_type != op_type
        or existing.reference_type != "SHOP_ORDER"
        or existing.reference_id != shop_order_uuid
        or existing.request_hash != req_hash
    ):
        raise ConflictError(
            "Marketplace inventory operation key has already been used with a different operation, order, or payload."
        )

    payload = existing.response_payload
    if not isinstance(payload, dict) or payload.get("operation_id") != str(existing.id):
        raise InventoryIntegrityError(
            "Existing marketplace InventoryOperation lacks a finalized response payload."
        )

    movements = list(StockMovement.objects.filter(operation=existing).order_by("id"))

    if op_type == OperationType.MKT_ORDER_RESERVE:
        if movements or payload.get("movements"):
            raise InventoryIntegrityError("Reserve operation unexpectedly contains StockMovement rows.")
        released_or_fulfilled = InventoryOperation.objects.filter(
            shop=shop,
            idempotency_key__in=[
                f"mkt:release:{shop_order_uuid}",
                f"mkt:fulfill:{shop_order_uuid}",
            ],
        ).exists()
        if not released_or_fulfilled:
            for it in items:
                inv = inv_map.get((it["branch_id"], it["variant_id"]))
                if inv is None or inv.reserved < it["quantity"]:
                    raise InventoryIntegrityError(
                        "Reserve operation exists but BranchInventory.reserved is lower than expected."
                    )
                if expected_reserved_map is not None:
                    actual_res = expected_reserved_map.get((it["branch_id"], it["variant_id"]))
                    if actual_res != it["quantity"]:
                        raise InventoryIntegrityError(
                            "Reserve operation exists but ShopOrderItem.reserved_quantity does not match."
                        )

    elif op_type == OperationType.MKT_ORDER_RELEASE:
        if movements or payload.get("movements"):
            raise InventoryIntegrityError("Release operation unexpectedly contains StockMovement rows.")
        if InventoryOperation.objects.filter(shop=shop, idempotency_key=f"mkt:fulfill:{shop_order_uuid}").exists():
            raise InventoryIntegrityError("Release operation conflicts with an existing fulfill operation.")
        if expected_reserved_map is not None:
            for it in items:
                if expected_reserved_map.get((it["branch_id"], it["variant_id"]), 0) != 0:
                    raise InventoryIntegrityError(
                        "Release operation exists while order item still holds reserved_quantity."
                    )

    elif op_type == OperationType.MKT_ORDER_FULFILL:
        if InventoryOperation.objects.filter(shop=shop, idempotency_key=f"mkt:release:{shop_order_uuid}").exists():
            raise InventoryIntegrityError("Fulfill operation conflicts with an existing release operation.")
        if len(movements) != len(items) or len(payload.get("movements", [])) != len(items):
            raise InventoryIntegrityError(
                "Fulfill operation exists with missing or mismatched StockMovement records."
            )
        mov_by_pair = {(m.branch_id, m.variant_id): m for m in movements}
        for it in items:
            m = mov_by_pair.get((it["branch_id"], it["variant_id"]))
            if (
                m is None
                or m.movement_type != MovementType.ONLINE_ORDER_OUT
                or m.quantity_delta != -it["quantity"]
                or m.reference_type != "SHOP_ORDER"
                or m.reference_id != shop_order_uuid
            ):
                raise InventoryIntegrityError(
                    "Fulfill operation StockMovement entries do not match order item quantities."
                )
        if expected_reserved_map is not None:
            for it in items:
                if expected_reserved_map.get((it["branch_id"], it["variant_id"]), 0) != 0:
                    raise InventoryIntegrityError(
                        "Fulfill operation exists while order item still holds reserved_quantity."
                    )

    return payload, existing.response_status


def _execute_marketplace_inventory_op(
    *,
    shop_id,
    shop_order_id,
    op_type,
    items,
    actor,
    reference_code="",
    reason="",
    expected_reserved_map=None,
    serial_ids_by_pair=None,
):
    """
    Shared atomic helper for marketplace reserve, release, and fulfill operations.
    Expects deterministic inventory row locking without importing apps.orders.
    """
    cleaned_items = _normalize_marketplace_items(items)
    shop_order_uuid = uuid.UUID(str(shop_order_id))
    action_slug = {
        OperationType.MKT_ORDER_RESERVE: "reserve",
        OperationType.MKT_ORDER_RELEASE: "release",
        OperationType.MKT_ORDER_FULFILL: "fulfill",
    }[op_type]
    key = f"mkt:{action_slug}:{shop_order_uuid}"
    canonical_payload = _canonical_marketplace_payload(cleaned_items)

    with transaction.atomic():
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        pairs = [(it["branch_id"], it["variant_id"]) for it in cleaned_items]
        inv_map = _lock_and_ensure_branch_inventories(shop, pairs, create_missing=False)
        variant_ids = [it["variant_id"] for it in cleaned_items]
        variant_map = _lock_products_and_variants(shop, variant_ids)

        req_hash = compute_request_hash(op_type, shop.id, shop_order_uuid, canonical_payload)

        replay = _verify_existing_marketplace_op_and_replay(
            shop,
            op_type,
            shop_order_uuid,
            key,
            req_hash,
            cleaned_items,
            inv_map,
            expected_reserved_map=expected_reserved_map,
        )
        if replay is not None:
            return replay

        branch_ids_unique = {it["branch_id"] for it in cleaned_items}
        single_branch_id = next(iter(branch_ids_unique)) if len(branch_ids_unique) == 1 else None
        status_code = status.HTTP_201_CREATED if op_type == OperationType.MKT_ORDER_RESERVE else status.HTTP_200_OK

        try:
            with transaction.atomic():
                op = InventoryOperation.objects.create(
                    shop=shop,
                    branch_id=single_branch_id,
                    operation_type=op_type,
                    idempotency_key=key,
                    request_hash=req_hash,
                    response_status=status_code,
                    reference_type="SHOP_ORDER",
                    reference_id=shop_order_uuid,
                    reference_code=reference_code or "",
                    reason=reason or "",
                    actor=actor,
                )
        except IntegrityError:
            replay = _verify_existing_marketplace_op_and_replay(
                shop,
                op_type,
                shop_order_uuid,
                key,
                req_hash,
                cleaned_items,
                inv_map,
                expected_reserved_map=expected_reserved_map,
            )
            if replay is not None:
                return replay
            raise ConflictError("Concurrent marketplace inventory operation conflict.")

        created_movements = []
        final_reason = reason or f"Marketplace {action_slug} for order {reference_code or shop_order_uuid}"
        op_serials_by_pair = {}
        op_serial_nums_by_vid = {}

        for it in cleaned_items:
            bid = it["branch_id"]
            vid = it["variant_id"]
            qty = it["quantity"]
            inv = inv_map.get((bid, vid))
            variant_obj = variant_map[vid]
            explicit_sids = (serial_ids_by_pair or {}).get((bid, vid))

            if op_type == OperationType.MKT_ORDER_RESERVE:
                avail = inv.available if inv is not None else 0
                if avail < qty:
                    raise ConflictError(
                        f"Insufficient available stock for SKU '{variant_obj.sku}' "
                        f"(requested {qty}, available {avail})."
                    )
                selected_serials = []
                if variant_obj.product.track_serial_numbers:
                    if explicit_sids:
                        if len(explicit_sids) != qty:
                            raise ConflictError(
                                f"Serial reservation mismatch for SKU '{variant_obj.sku}'."
                            )
                        selected_serials = list(
                            ItemSerialNumber.objects.select_for_update()
                            .filter(
                                shop=shop,
                                branch_id=bid,
                                variant_id=vid,
                                status=SerialStatus.IN_STOCK,
                                pk__in=explicit_sids,
                            )
                            .order_by("id")
                        )
                    else:
                        selected_serials = list(
                            ItemSerialNumber.objects.select_for_update()
                            .filter(
                                shop=shop,
                                branch_id=bid,
                                variant_id=vid,
                                status=SerialStatus.IN_STOCK,
                            )
                            .order_by("id")[:qty]
                        )
                    if len(selected_serials) != qty:
                        raise ConflictError(
                            f"Insufficient available IN_STOCK serial numbers for SKU '{variant_obj.sku}' "
                            f"(requested {qty}, available {len(selected_serials)})."
                        )

                inv.reserved += qty
                inv.save(update_fields=["reserved", "updated_at"])
                for ser in selected_serials:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.RESERVED,
                        actor=actor,
                        reference_type="SHOP_ORDER",
                        reference_id=shop_order_uuid,
                        reference_code=reference_code or "",
                        reason=final_reason,
                    )
                if selected_serials:
                    op_serials_by_pair[f"{bid}:{vid}"] = [
                        {"id": str(s.id), "serial_number": s.serial_number} for s in selected_serials
                    ]

            elif op_type == OperationType.MKT_ORDER_RELEASE:
                if inv is None or inv.reserved < qty:
                    raise InventoryIntegrityError(
                        "Cannot release more stock than currently reserved in BranchInventory."
                    )
                selected_serials = []
                if variant_obj.product.track_serial_numbers:
                    qs = ItemSerialNumber.objects.select_for_update().filter(
                        shop=shop,
                        branch_id=bid,
                        variant_id=vid,
                        status=SerialStatus.RESERVED,
                        reference_type="SHOP_ORDER",
                        reference_id=shop_order_uuid,
                    )
                    if explicit_sids:
                        qs = qs.filter(pk__in=explicit_sids)
                    selected_serials = list(qs.order_by("id"))
                    if len(selected_serials) != qty:
                        raise InventoryIntegrityError(
                            f"Cannot release reserved serials for SKU '{variant_obj.sku}': "
                            f"expected {qty}, found {len(selected_serials)}."
                        )

                inv.reserved -= qty
                inv.save(update_fields=["reserved", "updated_at"])
                for ser in selected_serials:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.IN_STOCK,
                        actor=actor,
                        reference_type="",
                        reference_id=None,
                        reference_code="",
                        reason=final_reason,
                    )
                if selected_serials:
                    op_serials_by_pair[f"{bid}:{vid}"] = [
                        {"id": str(s.id), "serial_number": s.serial_number} for s in selected_serials
                    ]

            elif op_type == OperationType.MKT_ORDER_FULFILL:
                if inv is None or inv.reserved < qty or inv.on_hand < qty:
                    raise InventoryIntegrityError(
                        "Insufficient reserved or on-hand stock for marketplace order fulfillment."
                    )
                selected_serials = []
                if variant_obj.product.track_serial_numbers:
                    qs = ItemSerialNumber.objects.select_for_update().filter(
                        shop=shop,
                        branch_id=bid,
                        variant_id=vid,
                        status=SerialStatus.RESERVED,
                        reference_type="SHOP_ORDER",
                        reference_id=shop_order_uuid,
                    )
                    if explicit_sids:
                        qs = qs.filter(pk__in=explicit_sids)
                    selected_serials = list(qs.order_by("id"))
                    if len(selected_serials) != qty:
                        raise ConflictError(
                            f"Assigned serial count mismatch for SKU '{variant_obj.sku}' "
                            f"(expected {qty}, reserved/assigned {len(selected_serials)})."
                        )

                before_on_hand = inv.on_hand
                inv.reserved -= qty
                inv.on_hand = before_on_hand - qty
                inv.save(update_fields=["reserved", "on_hand", "updated_at"])

                for ser in selected_serials:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.SOLD,
                        actor=actor,
                        reference_type="SHOP_ORDER",
                        reference_id=shop_order_uuid,
                        reference_code=reference_code or "",
                        reason=final_reason,
                    )
                if selected_serials:
                    op_serials_by_pair[f"{bid}:{vid}"] = [
                        {"id": str(s.id), "serial_number": s.serial_number} for s in selected_serials
                    ]
                    op_serial_nums_by_vid[str(vid)] = [s.serial_number for s in selected_serials]

                mv = StockMovement.objects.create(
                    shop=shop,
                    operation=op,
                    branch_id=bid,
                    variant=variant_obj,
                    movement_type=MovementType.ONLINE_ORDER_OUT,
                    quantity_delta=-qty,
                    before_on_hand=before_on_hand,
                    after_on_hand=inv.on_hand,
                    reason_code="",
                    reason=final_reason,
                    reference_type="SHOP_ORDER",
                    reference_id=shop_order_uuid,
                    reference_code=reference_code or "",
                    actor=actor,
                )
                created_movements.append(mv)

        payload_out = serialize_operation_batch_dict(
            op, created_movements, serials_by_variant=op_serial_nums_by_vid or None
        )
        if op_serials_by_pair:
            payload_out["serials_by_pair"] = op_serials_by_pair
        InventoryOperation.objects.filter(pk=op.pk).update(response_payload=payload_out)
        return payload_out, status_code


def reserve_marketplace_order_stock(
    *,
    shop_id,
    shop_order_id,
    items,
    actor,
    reference_code="",
    reason="",
    expected_reserved_map=None,
    serial_ids_by_pair=None,
):
    """Reserve BranchInventory.reserved atomically at marketplace checkout."""
    return _execute_marketplace_inventory_op(
        shop_id=shop_id,
        shop_order_id=shop_order_id,
        op_type=OperationType.MKT_ORDER_RESERVE,
        items=items,
        actor=actor,
        reference_code=reference_code,
        reason=reason,
        expected_reserved_map=expected_reserved_map,
        serial_ids_by_pair=serial_ids_by_pair,
    )


def release_marketplace_order_stock(
    *,
    shop_id,
    shop_order_id,
    items,
    actor,
    reference_code="",
    reason="",
    expected_reserved_map=None,
    serial_ids_by_pair=None,
):
    """Release reserved stock atomically on buyer or seller cancellation."""
    return _execute_marketplace_inventory_op(
        shop_id=shop_id,
        shop_order_id=shop_order_id,
        op_type=OperationType.MKT_ORDER_RELEASE,
        items=items,
        actor=actor,
        reference_code=reference_code,
        reason=reason,
        expected_reserved_map=expected_reserved_map,
        serial_ids_by_pair=serial_ids_by_pair,
    )


def fulfill_marketplace_order_stock(
    *,
    shop_id,
    shop_order_id,
    items,
    actor,
    reference_code="",
    reason="",
    expected_reserved_map=None,
    serial_ids_by_pair=None,
):
    """Deduct reserved & on_hand and emit ONLINE_ORDER_OUT StockMovement on dispatch/handover."""
    return _execute_marketplace_inventory_op(
        shop_id=shop_id,
        shop_order_id=shop_order_id,
        op_type=OperationType.MKT_ORDER_FULFILL,
        items=items,
        actor=actor,
        reference_code=reference_code,
        reason=reason,
        expected_reserved_map=expected_reserved_map,
        serial_ids_by_pair=serial_ids_by_pair,
    )


# =============================================================================
# SERIALIZED BRANCH INVENTORY OPERATIONS & RECONCILIATION (PHASE 16C)
# =============================================================================


def _serialize_item_serial_brief(ser: ItemSerialNumber) -> dict:
    return {
        "id": str(ser.id),
        "serial_number": ser.serial_number,
        "status": ser.status,
        "product": str(ser.product_id),
        "variant": str(ser.variant_id) if ser.variant_id else None,
        "branch": str(ser.branch_id) if ser.branch_id else None,
        "reference_type": ser.reference_type,
        "reference_id": str(ser.reference_id) if ser.reference_id else None,
        "reference_code": ser.reference_code,
    }


def _reconcile_branch_variant_row(shop, branch, variant: ProductVariant, inv: BranchInventory | None) -> dict:
    on_hand = inv.on_hand if inv else 0
    reserved = inv.reserved if inv else 0
    available = inv.available if inv else 0
    serials_qs = ItemSerialNumber.objects.filter(shop=shop, variant=variant)
    in_stock_serials = serials_qs.filter(branch=branch, status=SerialStatus.IN_STOCK).count()
    reserved_serials = serials_qs.filter(branch=branch, status=SerialStatus.RESERVED).count()
    returned_serials = serials_qs.filter(branch=branch, status=SerialStatus.RETURNED).count()
    damaged_serials = serials_qs.filter(branch=branch, status=SerialStatus.DAMAGED).count()
    sold_serials = serials_qs.filter(branch=branch, status=SerialStatus.SOLD).count()
    tracked_on_hand = in_stock_serials + reserved_serials
    return {
        "branch_id": str(branch.id),
        "branch_code": branch.code,
        "variant_id": str(variant.id),
        "sku": variant.sku,
        "product_id": str(variant.product_id),
        "product_code": variant.product.product_code,
        "product_name": variant.product.name,
        "track_serial_numbers": variant.product.track_serial_numbers,
        "on_hand": on_hand,
        "reserved": reserved,
        "available": available,
        "in_stock_serials": in_stock_serials,
        "reserved_serials": reserved_serials,
        "returned_serials": returned_serials,
        "damaged_serials": damaged_serials,
        "sold_serials": sold_serials,
        "unserialized_on_hand_gap": max(0, on_hand - tracked_on_hand),
        "is_reconciled": bool(
            in_stock_serials == available
            and reserved_serials == reserved
            and tracked_on_hand == on_hand
        ),
    }


def get_branch_serial_reconciliation(shop, branch, variant_id=None) -> list[dict]:
    variants_qs = (
        ProductVariant.objects.filter(shop=shop, product__track_serial_numbers=True)
        .select_related("product")
        .order_by("product__name", "sku", "id")
    )
    if variant_id is not None:
        variants_qs = variants_qs.filter(pk=variant_id)
    variants = list(variants_qs)
    inv_map = {
        inv.variant_id: inv
        for inv in BranchInventory.objects.filter(shop=shop, branch=branch, variant_id__in=[v.id for v in variants])
    }
    return [_reconcile_branch_variant_row(shop, branch, v, inv_map.get(v.id)) for v in variants]


def register_branch_serials(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    """
    Mint manual or sequential serial numbers (`ITEM-000001`) at `branch` strictly
    reconciled against existing unserialized `BranchInventory.on_hand` capacity.
    """
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    vid_str = _canon_uuid(validated_data["variant_id"])
    raw_snums = validated_data.get("serial_numbers") or []
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None
    raw_qty = validated_data.get("quantity")

    if clean_snums is not None:
        if raw_qty is not None and int(raw_qty) != len(clean_snums):
            raise ValidationError(
                {"serial_numbers": f"Provided serial_numbers count ({len(clean_snums)}) must equal quantity ({raw_qty})."}
            )
        qty = len(clean_snums)
    else:
        if raw_qty is None:
            raise ValidationError({"quantity": "Provide either quantity or explicit serial_numbers."})
        qty = int(raw_qty)
    if qty <= 0:
        raise ValidationError({"quantity": "Quantity must be a positive integer."})

    notes = (validated_data.get("notes") or "").strip()
    reason = (validated_data.get("reason") or "Serial registration against branch stock").strip()
    canonical_payload = {
        "variant_id": vid_str,
        "quantity": qty,
        "notes": notes,
        "reason": reason,
    }
    if clean_snums is not None:
        canonical_payload["serial_numbers"] = clean_snums

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.SUSPENDED or shop.status == ShopStatus.INACTIVE:
            raise PermissionDenied("Shop cannot be modified.")
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.SERIAL_REGISTER, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "Registering branch serials requires an ACTIVE branch."})

        vid = uuid.UUID(vid_str)
        variant = _lock_products_and_variants(shop, [vid])[vid]
        if not variant.product.track_serial_numbers:
            raise ValidationError(
                {
                    "variant_id": (
                        f"Product '{variant.product.name}' does not have track_serial_numbers enabled."
                    )
                }
            )
        if not variant.is_active or variant.product.status != ProductStatus.ACTIVE:
            raise ValidationError(
                {"variant_id": f"SKU '{variant.sku}' must belong to an ACTIVE product and active variant."}
            )

        inv_map = _lock_and_ensure_branch_inventories(shop, [(branch.id, vid)], create_missing=False)
        inv = inv_map.get((branch.id, vid))
        on_hand = inv.on_hand if inv else 0
        active_serials_count = (
            ItemSerialNumber.objects.select_for_update()
            .filter(
                shop=shop,
                branch=branch,
                variant=variant,
                status__in=[SerialStatus.IN_STOCK, SerialStatus.RESERVED],
            )
            .count()
        )
        unserialized_capacity = on_hand - active_serials_count
        if qty > unserialized_capacity:
            raise ValidationError(
                {
                    "quantity": (
                        f"Only {max(0, unserialized_capacity)} unserialized on-hand unit(s) remain at branch "
                        f"'{branch.code}' for SKU '{variant.sku}'. Receive additional stock via inventory receipts first."
                    )
                }
            )

        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.SERIAL_REGISTER,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_201_CREATED,
            reference_type="SERIAL_REGISTER",
            reference_code=variant.sku,
            reason=reason,
            actor=actor,
        )
        minted = []
        for idx in range(qty):
            sn = clean_snums[idx] if clean_snums else None
            ser = catalog_services.mint_serial_record_locked(
                shop=shop,
                product=variant.product,
                variant=variant,
                branch=branch,
                actor=actor,
                serial_number=sn,
                status=SerialStatus.IN_STOCK,
                reference_type="SERIAL_REGISTER",
                reference_id=op.id,
                reference_code=variant.sku,
                notes=notes,
                reason=reason,
            )
            minted.append(_serialize_item_serial_brief(ser))

        payload_out = {
            "operation_id": str(op.id),
            "branch": str(branch.id),
            "variant": str(variant.id),
            "registered_count": len(minted),
            "serials": minted,
            "reconciliation": _reconcile_branch_variant_row(shop, branch, variant, inv),
        }
        InventoryOperation.objects.filter(pk=op.pk).update(
            reference_id=op.id, response_payload=payload_out
        )
        return payload_out, status.HTTP_201_CREATED


def _group_serials_by_variant(serials: list[ItemSerialNumber]) -> dict[uuid.UUID, list[ItemSerialNumber]]:
    grouped = {}
    for ser in serials:
        if ser.variant_id is None:
            raise ValidationError(
                {"serial_numbers": f"Serial '{ser.serial_number}' is not linked to a ProductVariant."}
            )
        grouped.setdefault(ser.variant_id, []).append(ser)
    return grouped


def reserve_branch_serials(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    """Atomically hold IN_STOCK serials (`IN_STOCK -> RESERVED`) and increment `BranchInventory.reserved`."""
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    raw_vid = validated_data.get("variant_id")
    raw_sids = validated_data.get("serial_ids") or []
    raw_snums = validated_data.get("serial_numbers") or []
    clean_sids = _normalize_serial_id_inputs(raw_sids) if raw_sids else None
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None
    ref_type = (validated_data.get("reference_type") or "MANUAL_HOLD").strip().upper()[:32]
    ref_code = (validated_data.get("reference_code") or "").strip()[:64]
    reason = (validated_data.get("reason") or "Inventory serial reservation").strip()

    canonical_payload = {
        "variant_id": _canon_uuid(raw_vid) if raw_vid else None,
        "reference_type": ref_type,
        "reference_code": ref_code,
        "reason": reason,
    }
    if clean_sids is not None:
        canonical_payload["serial_ids"] = sorted(clean_sids)
    if clean_snums is not None:
        canonical_payload["serial_numbers"] = sorted(clean_snums)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Reserving serials requires an ACTIVE shop."})
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.SERIAL_RESERVE, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "Reserving serials requires an ACTIVE branch."})

        pre_v = None
        if raw_vid:
            pre_v = _lock_products_and_variants(shop, [uuid.UUID(str(raw_vid))])[uuid.UUID(str(raw_vid))]
        serials = _resolve_target_serials_locked(
            shop,
            branch=branch,
            variant=pre_v,
            raw_serial_ids=clean_sids,
            raw_serial_numbers=clean_snums,
            allowed_statuses=(SerialStatus.IN_STOCK,),
        )
        grouped = _group_serials_by_variant(serials)
        variant_map = _lock_products_and_variants(shop, list(grouped.keys()))
        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, vid) for vid in grouped], create_missing=False
        )
        for vid, v_serials in grouped.items():
            v = variant_map[vid]
            inv = inv_map.get((branch.id, vid))
            avail = inv.available if inv else 0
            if avail < len(v_serials):
                raise ConflictError(
                    f"Insufficient available stock for SKU '{v.sku}' ({avail} < {len(v_serials)})."
                )

        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.SERIAL_RESERVE,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type=ref_type,
            reference_code=ref_code,
            reason=reason,
            actor=actor,
        )
        out_serials = []
        for vid, v_serials in grouped.items():
            inv = inv_map[(branch.id, vid)]
            inv.reserved += len(v_serials)
            inv.save(update_fields=["reserved", "updated_at"])
            for ser in v_serials:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.RESERVED,
                    actor=actor,
                    reference_type=ref_type,
                    reference_id=op.id,
                    reference_code=ref_code,
                    reason=reason,
                )
                out_serials.append(_serialize_item_serial_brief(ser))

        payload_out = {
            "operation_id": str(op.id),
            "branch": str(branch.id),
            "reserved_count": len(out_serials),
            "serials": out_serials,
        }
        InventoryOperation.objects.filter(pk=op.pk).update(
            reference_id=op.id, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def release_branch_serials(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    """Atomically release manually held RESERVED serials (`RESERVED -> IN_STOCK`) and decrement `BranchInventory.reserved`."""
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    raw_vid = validated_data.get("variant_id")
    raw_sids = validated_data.get("serial_ids") or []
    raw_snums = validated_data.get("serial_numbers") or []
    clean_sids = _normalize_serial_id_inputs(raw_sids) if raw_sids else None
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None
    reason = (validated_data.get("reason") or "Inventory serial reservation released").strip()

    canonical_payload = {
        "variant_id": _canon_uuid(raw_vid) if raw_vid else None,
        "reason": reason,
    }
    if clean_sids is not None:
        canonical_payload["serial_ids"] = sorted(clean_sids)
    if clean_snums is not None:
        canonical_payload["serial_numbers"] = sorted(clean_snums)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Releasing serials requires an ACTIVE shop."})
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.SERIAL_RELEASE, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "Releasing serials requires an ACTIVE branch."})

        pre_v = None
        if raw_vid:
            pre_v = _lock_products_and_variants(shop, [uuid.UUID(str(raw_vid))])[uuid.UUID(str(raw_vid))]
        serials = _resolve_target_serials_locked(
            shop,
            branch=branch,
            variant=pre_v,
            raw_serial_ids=clean_sids,
            raw_serial_numbers=clean_snums,
            allowed_statuses=(SerialStatus.RESERVED,),
        )
        for ser in serials:
            if ser.reference_type in ("SHOP_ORDER", "TRANSFER", "POS_SALE"):
                raise ConflictError(
                    f"Serial '{ser.serial_number}' is reserved by active {ser.reference_type} workflow and "
                    "must be released via that order, transfer, or POS draft."
                )

        grouped = _group_serials_by_variant(serials)
        variant_map = _lock_products_and_variants(shop, list(grouped.keys()))
        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, vid) for vid in grouped], create_missing=False
        )
        for vid, v_serials in grouped.items():
            inv = inv_map.get((branch.id, vid))
            if inv is None or inv.reserved < len(v_serials):
                raise InventoryIntegrityError(
                    f"BranchInventory.reserved for SKU '{variant_map[vid].sku}' is lower than release count."
                )

        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.SERIAL_RELEASE,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="MANUAL_RELEASE",
            reason=reason,
            actor=actor,
        )
        out_serials = []
        for vid, v_serials in grouped.items():
            inv = inv_map[(branch.id, vid)]
            inv.reserved -= len(v_serials)
            inv.save(update_fields=["reserved", "updated_at"])
            for ser in v_serials:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.IN_STOCK,
                    actor=actor,
                    reference_type="",
                    reference_id=None,
                    reference_code="",
                    reason=reason,
                )
                out_serials.append(_serialize_item_serial_brief(ser))

        payload_out = {
            "operation_id": str(op.id),
            "branch": str(branch.id),
            "released_count": len(out_serials),
            "serials": out_serials,
        }
        InventoryOperation.objects.filter(pk=op.pk).update(
            reference_id=op.id, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def mark_serials_damaged(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    """
    Authorized damage marking:
    - IN_STOCK serials: atomically deduct BranchInventory.on_hand via ADJUSTMENT_OUT/DAMAGE and set DAMAGED.
    - RETURNED serials: retire directly `RETURNED -> DAMAGED` without increasing on_hand.
    """
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required when marking serials damaged."})
    reference_code = (validated_data.get("reference_code") or "").strip()
    raw_sids = validated_data.get("serial_ids") or []
    raw_snums = validated_data.get("serial_numbers") or []
    clean_sids = _normalize_serial_id_inputs(raw_sids) if raw_sids else None
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None

    canonical_payload = {
        "reason": reason,
        "reference_code": reference_code,
    }
    if clean_sids is not None:
        canonical_payload["serial_ids"] = sorted(clean_sids)
    if clean_snums is not None:
        canonical_payload["serial_numbers"] = sorted(clean_snums)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status == ShopStatus.PENDING_SETUP:
            raise PermissionDenied("Damage retirement is not permitted while the shop is in PENDING_SETUP.")
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        is_shop_wide = _assert_branch_manager(caller_org_mem, caller_shop_mem, branch)
        if branch.status == BranchStatus.INACTIVE and not is_shop_wide:
            raise PermissionDenied("Only Shop-Wide Managers may mark damage on an INACTIVE branch.")

        req_hash, replay_status, replay_payload, is_replay = _check_idempotency(
            shop, OperationType.SERIAL_DAMAGE, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        serials = _resolve_target_serials_locked(
            shop,
            branch=branch,
            raw_serial_ids=clean_sids,
            raw_serial_numbers=clean_snums,
            allowed_statuses=(SerialStatus.IN_STOCK, SerialStatus.RETURNED),
        )
        statuses_found = {s.status for s in serials}
        if len(statuses_found) > 1:
            raise ValidationError(
                {"serial_numbers": "All serials in a single damage call must share the same status (IN_STOCK or RETURNED)."}
            )
        source_status = next(iter(statuses_found))
        grouped = _group_serials_by_variant(serials)
        variant_map = _lock_products_and_variants(shop, list(grouped.keys()))

        op = InventoryOperation.objects.create(
            shop=shop,
            branch=branch,
            operation_type=OperationType.SERIAL_DAMAGE,
            idempotency_key=key,
            request_hash=req_hash,
            response_status=status.HTTP_200_OK,
            reference_type="SERIAL_DAMAGE",
            reference_code=reference_code,
            reason=reason,
            actor=actor,
        )
        movements = []
        damaged_out = []
        if source_status == SerialStatus.IN_STOCK:
            inv_map = _lock_and_ensure_branch_inventories(
                shop, [(branch.id, vid) for vid in grouped], create_missing=False
            )
            for vid, v_serials in grouped.items():
                v = variant_map[vid]
                inv = inv_map.get((branch.id, vid))
                avail = inv.available if inv else 0
                if avail < len(v_serials):
                    raise ValidationError(
                        {"serial_numbers": f"Insufficient available stock for SKU '{v.sku}' ({avail} < {len(v_serials)})."}
                    )
                before = inv.on_hand
                inv.on_hand = before - len(v_serials)
                inv.save(update_fields=["on_hand", "updated_at"])
                for ser in v_serials:
                    catalog_services.transition_serial_record_locked(
                        ser,
                        target_status=SerialStatus.DAMAGED,
                        actor=actor,
                        reference_type="ADJUSTMENT",
                        reference_id=op.id,
                        reference_code=reference_code,
                        reason=f"DAMAGE: {reason}",
                    )
                    damaged_out.append(_serialize_item_serial_brief(ser))
                movements.append(
                    StockMovement.objects.create(
                        shop=shop,
                        operation=op,
                        branch=branch,
                        variant=v,
                        movement_type=MovementType.ADJUSTMENT_OUT,
                        quantity_delta=-len(v_serials),
                        before_on_hand=before,
                        after_on_hand=inv.on_hand,
                        reason_code=ReasonCode.DAMAGE,
                        reason=reason,
                        reference_type="SERIAL_DAMAGE",
                        reference_id=op.id,
                        reference_code=reference_code,
                        actor=actor,
                    )
                )
        else:
            for ser in serials:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.DAMAGED,
                    actor=actor,
                    reference_type="SERIAL_DAMAGE",
                    reference_id=op.id,
                    reference_code=reference_code,
                    reason=f"DAMAGE: {reason}",
                )
                damaged_out.append(_serialize_item_serial_brief(ser))

        payload_out = {
            **serialize_operation_batch_dict(op, movements),
            "damaged_count": len(damaged_out),
            "serials": damaged_out,
        }
        InventoryOperation.objects.filter(pk=op.pk).update(
            reference_id=op.id, response_payload=payload_out
        )
        return payload_out, status.HTTP_200_OK


def restock_returned_serials(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    """Restock inspected/cleared RETURNED serials back to IN_STOCK via established `record_customer_return`."""
    key = resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    raw_sids = validated_data.get("serial_ids") or []
    raw_snums = validated_data.get("serial_numbers") or []
    clean_sids = _normalize_serial_id_inputs(raw_sids) if raw_sids else None
    clean_snums = _normalize_serial_number_inputs(raw_snums) if raw_snums else None
    reason = (validated_data.get("reason") or "Inspected return restocked to branch inventory").strip()
    reference_code = (validated_data.get("reference_code") or "").strip()

    with transaction.atomic():
        _, _, shop, _ = _lock_shop_context(shop_id, actor)
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]

        if clean_sids is not None:
            resolved = _resolve_target_serials_locked(
                shop,
                branch=branch,
                raw_serial_ids=clean_sids,
                allowed_statuses=(SerialStatus.RETURNED,),
            )
        else:
            resolved = _resolve_target_serials_locked(
                shop,
                branch=branch,
                raw_serial_numbers=clean_snums,
                allowed_statuses=(SerialStatus.RETURNED,),
            )
        grouped = _group_serials_by_variant(resolved)
        items = [{"variant_id": str(vid), "quantity": len(slist)} for vid, slist in grouped.items()]
        sids_by_vid = {str(vid): [str(s.id) for s in slist] for vid, slist in grouped.items()}
        return record_customer_return(
            shop_id,
            branch_id,
            actor,
            {
                "items": items,
                "reference_code": reference_code,
                "reason": reason,
            },
            raw_header_key=key,
            reference_type="RETURN_RESTOCK",
            serial_ids_by_variant=sids_by_vid,
        )


def reserve_pos_draft_stock(
    *,
    shop_id,
    branch_id,
    sale_id,
    sale_number,
    actor,
    serial_ids_by_variant: dict[str, list[str]],
):
    """Atomically reserve serials (`IN_STOCK -> RESERVED`) and `BranchInventory.reserved` for a POS Draft sale."""
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS reservations require an ACTIVE shop."})
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        vids = sorted(uuid.UUID(str(vid)) for vid in serial_ids_by_variant)
        variant_map = _lock_products_and_variants(shop, vids)
        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, vid) for vid in vids], create_missing=False
        )
        reserved_serials = []
        for vid in vids:
            v = variant_map[vid]
            raw_sids = serial_ids_by_variant[str(vid)]
            sids = _normalize_serial_id_inputs(raw_sids)
            resolved = _resolve_target_serials_locked(
                shop,
                branch=branch,
                variant=v,
                raw_serial_ids=sids,
                allowed_statuses=(SerialStatus.IN_STOCK,),
            )
            inv = inv_map.get((branch.id, vid))
            avail = inv.available if inv else 0
            if avail < len(resolved):
                raise ValidationError(
                    {"items": f"Insufficient available stock for SKU '{v.sku}' ({avail} < {len(resolved)})."}
                )
            reserved_serials.append((inv, resolved))

        for inv, resolved in reserved_serials:
            inv.reserved += len(resolved)
            inv.save(update_fields=["reserved", "updated_at"])
            for ser in resolved:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.RESERVED,
                    actor=actor,
                    reference_type="POS_SALE",
                    reference_id=sale_id,
                    reference_code=sale_number,
                    reason=f"Reserved for POS draft {sale_number}",
                )


def release_pos_draft_stock(
    *,
    shop_id,
    branch_id,
    sale_id,
    sale_number,
    actor,
    serial_ids_by_variant: dict[str, list[str]],
    reason: str = "",
):
    """Atomically release POS Draft serial reservations (`RESERVED -> IN_STOCK`) and `BranchInventory.reserved`."""
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        branch_map = _lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        _assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        vids = sorted(uuid.UUID(str(vid)) for vid in serial_ids_by_variant)
        variant_map = _lock_products_and_variants(shop, vids)
        inv_map = _lock_and_ensure_branch_inventories(
            shop, [(branch.id, vid) for vid in vids], create_missing=False
        )
        for vid in vids:
            v = variant_map[vid]
            sids = _normalize_serial_id_inputs(serial_ids_by_variant[str(vid)])
            resolved = _resolve_target_serials_locked(
                shop,
                branch=branch,
                variant=v,
                raw_serial_ids=sids,
                allowed_statuses=(SerialStatus.RESERVED,),
                reference_type="POS_SALE",
                reference_id=sale_id,
            )
            inv = inv_map.get((branch.id, vid))
            if inv is None or inv.reserved < len(resolved):
                raise ConflictError(
                    f"BranchInventory.reserved for SKU '{v.sku}' cannot release {len(resolved)} units."
                )
            inv.reserved -= len(resolved)
            inv.save(update_fields=["reserved", "updated_at"])
            for ser in resolved:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.IN_STOCK,
                    actor=actor,
                    reference_type="",
                    reference_id=None,
                    reference_code="",
                    reason=reason or f"Released from POS draft {sale_number}",
                )

