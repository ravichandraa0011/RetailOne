import re
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.catalog.models import ProductStatus
from apps.inventory import services as inv_services
from apps.inventory.models import MovementType
from apps.shops.models import BranchStatus, ShopStatus
from .models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    PurchaseReceipt,
    PurchaseReceiptItem,
    PurchasingOperation,
    PurchasingOperationType,
    Supplier,
    SupplierProduct,
    SupplierStatus,
)

MONEY_QUANTUM = Decimal("0.01")
VALID_SUPPLIER_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,31}$")
TAX_DISCLAIMER_TEXT = (
    "Manual tax values recorded as configured. Automated statutory GST calculation is not enabled."
)


def _quantize_money(value, field_name) -> Decimal:
    if value is None or value == "":
        raise ValidationError({field_name: f"A valid monetary value is required for {field_name}."})
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError({field_name: f"Invalid decimal value for {field_name}."}) from exc
    if not dec.is_finite():
        raise ValidationError({field_name: f"Non-finite value is not allowed for {field_name}."})
    if dec < 0:
        raise ValidationError({field_name: f"{field_name} cannot be negative."})
    return dec.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _quantize_optional_money(value, field_name):
    if value is None or value == "":
        return None
    return _quantize_money(value, field_name)


def _resolve_optional_idempotency_key(raw_header_key=None, body_key=None, mandatory=False):
    if mandatory or raw_header_key is not None or body_key is not None:
        return inv_services.resolve_idempotency_key(raw_header_key, body_key)
    return None


def _check_purchasing_idempotency(shop, op_type, target_id, key, payload):
    req_hash = inv_services.compute_request_hash(op_type, shop.id, target_id, payload)
    if key is None:
        return None, req_hash, None, None, False
    existing = PurchasingOperation.objects.filter(shop=shop, idempotency_key=key).first()
    if existing:
        if existing.request_hash == req_hash:
            return key, req_hash, existing.response_status, existing.response_payload, True
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, target, or request payload."
        )
    return key, req_hash, None, None, False


def _record_purchasing_op(
    shop,
    op_type,
    key,
    req_hash,
    status_code,
    payload_out,
    actor,
    branch=None,
    reference_type="",
    reference_id=None,
    reference_code="",
):
    if key is None:
        return None
    return PurchasingOperation.objects.create(
        shop=shop,
        branch=branch,
        operation_type=op_type,
        idempotency_key=key,
        request_hash=req_hash,
        response_status=status_code,
        response_payload=payload_out,
        reference_type=reference_type,
        reference_id=reference_id,
        reference_code=reference_code,
        actor=actor,
    )


# =============================================================================
# RESPONSE SERIALIZATION (STORED FOR IDEMPOTENT REPLAY)
# =============================================================================


def serialize_supplier_dict(sup: Supplier, purchase_orders_count: int = 0) -> dict:
    return {
        "id": str(sup.id),
        "shop": str(sup.shop_id),
        "supplier_code": sup.supplier_code,
        "name": sup.name,
        "legal_name": sup.legal_name,
        "contact_person": sup.contact_person,
        "email": sup.email,
        "phone": sup.phone,
        "tax_identifier": sup.tax_identifier,
        "address_line1": sup.address_line1,
        "address_line2": sup.address_line2,
        "city": sup.city,
        "state": sup.state,
        "postal_code": sup.postal_code,
        "country": sup.country,
        "payment_terms": sup.payment_terms,
        "notes": sup.notes,
        "status": sup.status,
        "purchase_orders_count": purchase_orders_count,
        "created_by": str(sup.created_by_id),
        "created_at": sup.created_at.isoformat(),
        "updated_at": sup.updated_at.isoformat(),
    }


def serialize_supplier_product_dict(sp: SupplierProduct) -> dict:
    return {
        "id": str(sp.id),
        "shop": str(sp.shop_id),
        "supplier": str(sp.supplier_id),
        "variant": str(sp.variant_id),
        "sku": sp.variant.sku,
        "product_id": str(sp.variant.product_id),
        "product_name": sp.variant.product.name,
        "size": sp.variant.size,
        "color": sp.variant.color,
        "supplier_sku": sp.supplier_sku,
        "last_cost_price": str(sp.last_cost_price) if sp.last_cost_price is not None else None,
        "lead_time_days": sp.lead_time_days,
        "min_order_quantity": sp.min_order_quantity,
        "is_preferred": sp.is_preferred,
        "is_active": sp.is_active,
        "created_at": sp.created_at.isoformat(),
        "updated_at": sp.updated_at.isoformat(),
    }


def serialize_po_dict(po: PurchaseOrder, items=None) -> dict:
    item_list = list(items if items is not None else po.items.select_related("variant__product").order_by("variant__sku", "id"))
    return {
        "id": str(po.id),
        "shop": str(po.shop_id),
        "po_number": po.po_number,
        "supplier": str(po.supplier_id),
        "supplier_code": po.supplier.supplier_code,
        "supplier_name": po.supplier.name,
        "destination_branch": str(po.destination_branch_id),
        "destination_branch_code": po.destination_branch.code,
        "destination_branch_name": po.destination_branch.name,
        "status": po.status,
        "supplier_reference": po.supplier_reference,
        "expected_delivery_date": po.expected_delivery_date.isoformat() if po.expected_delivery_date else None,
        "currency": po.currency,
        "subtotal_amount": str(po.subtotal_amount),
        "tax_amount": str(po.tax_amount),
        "total_amount": str(po.total_amount),
        "tax_configured": po.tax_configured,
        "tax_disclaimer": TAX_DISCLAIMER_TEXT,
        "notes": po.notes,
        "cancellation_reason": po.cancellation_reason,
        "close_short_reason": po.close_short_reason,
        "items": [
            {
                "id": str(it.id),
                "variant": str(it.variant_id),
                "sku": it.variant.sku,
                "product_name": it.variant.product.name,
                "size": it.variant.size,
                "color": it.variant.color,
                "ordered_quantity": it.ordered_quantity,
                "unit_cost": str(it.unit_cost),
                "tax_amount": str(it.tax_amount),
                "line_total": str(it.line_total),
                "received_accepted_quantity": it.received_accepted_quantity,
                "received_damaged_quantity": it.received_damaged_quantity,
                "remaining_quantity": it.remaining_quantity,
            }
            for it in item_list
        ],
        "created_by": str(po.created_by_id),
        "submitted_by": str(po.submitted_by_id) if po.submitted_by_id else None,
        "approved_by": str(po.approved_by_id) if po.approved_by_id else None,
        "cancelled_by": str(po.cancelled_by_id) if po.cancelled_by_id else None,
        "closed_by": str(po.closed_by_id) if po.closed_by_id else None,
        "submitted_at": po.submitted_at.isoformat() if po.submitted_at else None,
        "approved_at": po.approved_at.isoformat() if po.approved_at else None,
        "cancelled_at": po.cancelled_at.isoformat() if po.cancelled_at else None,
        "closed_at": po.closed_at.isoformat() if po.closed_at else None,
        "created_at": po.created_at.isoformat(),
        "updated_at": po.updated_at.isoformat(),
    }


def serialize_receipt_dict(receipt: PurchaseReceipt, items=None) -> dict:
    item_list = list(
        items
        if items is not None
        else receipt.items.select_related("variant__product", "purchase_order_item").order_by("variant__sku", "id")
    )
    return {
        "id": str(receipt.id),
        "shop": str(receipt.shop_id),
        "purchase_order": str(receipt.purchase_order_id),
        "po_number": receipt.purchase_order.po_number,
        "po_status": receipt.purchase_order.status,
        "branch": str(receipt.branch_id),
        "branch_code": receipt.branch.code,
        "branch_name": receipt.branch.name,
        "inventory_operation": str(receipt.inventory_operation_id) if receipt.inventory_operation_id else None,
        "receipt_number": receipt.receipt_number,
        "supplier_invoice_number": receipt.supplier_invoice_number,
        "delivery_notes": receipt.delivery_notes,
        "received_by": str(receipt.received_by_id),
        "received_at": receipt.received_at.isoformat(),
        "created_at": receipt.created_at.isoformat(),
        "items": [
            {
                "id": str(it.id),
                "purchase_order_item": str(it.purchase_order_item_id),
                "variant": str(it.variant_id),
                "sku": it.variant.sku,
                "product_name": it.variant.product.name,
                "size": it.variant.size,
                "color": it.variant.color,
                "accepted_quantity": it.accepted_quantity,
                "damaged_quantity": it.damaged_quantity,
                "rejected_quantity": it.rejected_quantity,
                "discrepancy_reason": it.discrepancy_reason,
                "unit_cost_snapshot": str(it.unit_cost_snapshot),
            }
            for it in item_list
        ],
    }


# =============================================================================
# LOCK & SEQUENCE HELPERS
# =============================================================================


def _require_shop_wide_manager(caller_org_mem, caller_shop_mem):
    if not inv_services._is_shop_wide_inventory_manager(caller_org_mem, caller_shop_mem):
        raise PermissionDenied(
            "Only Shop Owners, Organization Admins, or Shop-Wide Managers can perform this purchasing action."
        )


def _generate_next_supplier_code(shop):
    existing = set(Supplier.objects.filter(shop=shop).values_list("supplier_code", flat=True))
    seq = len(existing) + 1
    while True:
        candidate = f"SUP-{seq:04d}"
        if candidate not in existing:
            return candidate
        seq += 1


def _generate_next_po_number(shop):
    existing = set(PurchaseOrder.objects.filter(shop=shop).values_list("po_number", flat=True))
    seq = len(existing) + 1
    while True:
        candidate = f"PO-{seq:05d}"
        if candidate not in existing:
            return candidate
        seq += 1


def _generate_next_receipt_number(shop):
    existing = set(PurchaseReceipt.objects.filter(shop=shop).values_list("receipt_number", flat=True))
    seq = len(existing) + 1
    while True:
        candidate = f"GRN-{seq:05d}"
        if candidate not in existing:
            return candidate
        seq += 1


# =============================================================================
# SUPPLIER SERVICES
# =============================================================================


def create_supplier(shop_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    name = (validated_data.get("name") or "").strip()
    if not name:
        raise ValidationError({"name": "Supplier name is required."})

    raw_code = (validated_data.get("supplier_code") or "").strip().upper()
    if raw_code and not VALID_SUPPLIER_CODE_RE.match(raw_code):
        raise ValidationError(
            {"supplier_code": "Supplier code must contain uppercase letters, digits, dots, underscores, or hyphens."}
        )

    canonical_payload = {
        "supplier_code": raw_code,
        "name": name.lower(),
        "legal_name": (validated_data.get("legal_name") or "").strip(),
        "contact_person": (validated_data.get("contact_person") or "").strip(),
        "email": (validated_data.get("email") or "").strip().lower(),
        "phone": (validated_data.get("phone") or "").strip(),
        "tax_identifier": (validated_data.get("tax_identifier") or "").strip(),
        "address_line1": (validated_data.get("address_line1") or "").strip(),
        "address_line2": (validated_data.get("address_line2") or "").strip(),
        "city": (validated_data.get("city") or "").strip(),
        "state": (validated_data.get("state") or "").strip(),
        "postal_code": (validated_data.get("postal_code") or "").strip(),
        "country": (validated_data.get("country") or "India").strip(),
        "payment_terms": (validated_data.get("payment_terms") or "").strip(),
        "notes": (validated_data.get("notes") or "").strip(),
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.SUPPLIER_CREATE, None, key, canonical_payload
        )
        if is_replay:
            return r_payload, r_status

        list(Supplier.objects.select_for_update().filter(shop=shop).order_by("id"))

        if Supplier.objects.filter(shop=shop, name__iexact=name).exists():
            raise ValidationError({"name": f"A supplier named '{name}' already exists in this shop."})

        sup_code = raw_code or _generate_next_supplier_code(shop)
        if Supplier.objects.filter(shop=shop, supplier_code=sup_code).exists():
            raise ValidationError({"supplier_code": f"Supplier code '{sup_code}' already exists in this shop."})

        try:
            with transaction.atomic():
                supplier = Supplier.objects.create(
                    shop=shop,
                    supplier_code=sup_code,
                    name=name,
                    legal_name=canonical_payload["legal_name"],
                    contact_person=canonical_payload["contact_person"],
                    email=canonical_payload["email"],
                    phone=canonical_payload["phone"],
                    tax_identifier=canonical_payload["tax_identifier"],
                    address_line1=canonical_payload["address_line1"],
                    address_line2=canonical_payload["address_line2"],
                    city=canonical_payload["city"],
                    state=canonical_payload["state"],
                    postal_code=canonical_payload["postal_code"],
                    country=canonical_payload["country"] or "India",
                    payment_terms=canonical_payload["payment_terms"],
                    notes=canonical_payload["notes"],
                    status=SupplierStatus.ACTIVE,
                    created_by=actor,
                )
        except IntegrityError as exc:
            msg = str(exc).lower()
            if "unique_supplier_name_ci_per_shop" in msg:
                raise ValidationError({"name": "A supplier with this name already exists in this shop."})
            if "unique_supplier_code_per_shop" in msg:
                raise ValidationError({"supplier_code": "A supplier with this code already exists in this shop."})
            raise ValidationError("Unable to create supplier due to database constraint.") from exc

        payload_out = serialize_supplier_dict(supplier)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.SUPPLIER_CREATE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            reference_type="SUPPLIER",
            reference_id=supplier.id,
            reference_code=supplier.supplier_code,
        )
        return payload_out, status.HTTP_201_CREATED


def update_supplier(shop_id, supplier_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    allowed_fields = (
        "name",
        "legal_name",
        "contact_person",
        "email",
        "phone",
        "tax_identifier",
        "address_line1",
        "address_line2",
        "city",
        "state",
        "postal_code",
        "country",
        "payment_terms",
        "notes",
    )
    updates = {}
    for f in allowed_fields:
        if f in validated_data:
            val = (validated_data[f] or "").strip()
            if f == "email":
                val = val.lower()
            if f == "name" and not val:
                raise ValidationError({"name": "Supplier name cannot be blank."})
            if f == "country" and not val:
                raise ValidationError({"country": "Country cannot be blank."})
            updates[f] = val
    if not updates:
        raise ValidationError({"non_field_errors": "At least one updatable field is required."})

    canon_payload = {k: (v.lower() if k == "name" else v) for k, v in updates.items()}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        supplier = Supplier.objects.select_for_update().filter(shop=shop, pk=supplier_id).first()
        if not supplier:
            raise ValidationError({"supplier_id": "Supplier not found in this shop."})

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.SUPPLIER_UPDATE, supplier.id, key, canon_payload
        )
        if is_replay:
            return r_payload, r_status

        if "name" in updates:
            if Supplier.objects.filter(shop=shop, name__iexact=updates["name"]).exclude(pk=supplier.id).exists():
                raise ValidationError({"name": f"A supplier named '{updates['name']}' already exists in this shop."})

        for k, v in updates.items():
            setattr(supplier, k, v)
        supplier.save(update_fields=[*updates.keys(), "updated_at"])

        payload_out = serialize_supplier_dict(
            supplier,
            purchase_orders_count=PurchaseOrder.objects.filter(supplier=supplier).count(),
        )
        _record_purchasing_op(
            shop,
            PurchasingOperationType.SUPPLIER_UPDATE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            reference_type="SUPPLIER",
            reference_id=supplier.id,
            reference_code=supplier.supplier_code,
        )
        return payload_out, status.HTTP_200_OK


def set_supplier_status(shop_id, supplier_id, actor, target_status: str, raw_header_key=None, body_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, body_key, mandatory=False)
    op_type = (
        PurchasingOperationType.SUPPLIER_ACTIVATE
        if target_status == SupplierStatus.ACTIVE
        else PurchasingOperationType.SUPPLIER_DEACTIVATE
    )

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        supplier = Supplier.objects.select_for_update().filter(shop=shop, pk=supplier_id).first()
        if not supplier:
            raise ValidationError({"supplier_id": "Supplier not found in this shop."})

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, op_type, supplier.id, key, {"status": target_status}
        )
        if is_replay:
            return r_payload, r_status

        if supplier.status != target_status:
            supplier.status = target_status
            supplier.save(update_fields=["status", "updated_at"])

        payload_out = serialize_supplier_dict(
            supplier,
            purchase_orders_count=PurchaseOrder.objects.filter(supplier=supplier).count(),
        )
        _record_purchasing_op(
            shop,
            op_type,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            reference_type="SUPPLIER",
            reference_id=supplier.id,
            reference_code=supplier.supplier_code,
        )
        return payload_out, status.HTTP_200_OK


def upsert_supplier_product(shop_id, supplier_id, actor, validated_data, link_id=None, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    is_create = link_id is None

    last_cost = _quantize_optional_money(validated_data.get("last_cost_price"), "last_cost_price")
    lead_time = validated_data.get("lead_time_days")
    if lead_time is not None and int(lead_time) < 0:
        raise ValidationError({"lead_time_days": "lead_time_days cannot be negative."})
    moq = validated_data.get("min_order_quantity")
    if moq is not None and int(moq) < 1:
        raise ValidationError({"min_order_quantity": "min_order_quantity must be at least 1."})

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        supplier = Supplier.objects.select_for_update().filter(shop=shop, pk=supplier_id).first()
        if not supplier:
            raise ValidationError({"supplier_id": "Supplier not found in this shop."})

        if is_create:
            vid_str = str(uuid.UUID(str(validated_data["variant_id"])))
            variant_map = inv_services._lock_products_and_variants(shop, [vid_str])
            variant = variant_map[uuid.UUID(vid_str)]
            if SupplierProduct.objects.filter(supplier=supplier, variant=variant).exists():
                raise ValidationError({"variant_id": "This variant is already mapped to this supplier."})

            canon = {
                "variant_id": vid_str,
                "supplier_sku": (validated_data.get("supplier_sku") or "").strip(),
                "last_cost_price": inv_services.canonicalize_decimal(last_cost) if last_cost is not None else None,
                "lead_time_days": int(lead_time) if lead_time is not None else None,
                "min_order_quantity": int(moq) if moq is not None else 1,
                "is_preferred": bool(validated_data.get("is_preferred", False)),
                "is_active": bool(validated_data.get("is_active", True)),
            }
            key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
                shop, PurchasingOperationType.SUPPLIER_PRODUCT_CREATE, supplier.id, key, canon
            )
            if is_replay:
                return r_payload, r_status

            sp = SupplierProduct.objects.create(
                shop=shop,
                supplier=supplier,
                variant=variant,
                supplier_sku=canon["supplier_sku"],
                last_cost_price=last_cost,
                lead_time_days=canon["lead_time_days"],
                min_order_quantity=canon["min_order_quantity"],
                is_preferred=canon["is_preferred"],
                is_active=canon["is_active"],
            )
            payload_out = serialize_supplier_product_dict(sp)
            _record_purchasing_op(
                shop,
                PurchasingOperationType.SUPPLIER_PRODUCT_CREATE,
                key,
                req_hash,
                status.HTTP_201_CREATED,
                payload_out,
                actor,
                reference_type="SUPPLIER_PRODUCT",
                reference_id=sp.id,
                reference_code=variant.sku,
            )
            return payload_out, status.HTTP_201_CREATED

        sp = (
            SupplierProduct.objects.select_for_update()
            .select_related("variant__product")
            .filter(shop=shop, supplier=supplier, pk=link_id)
            .first()
        )
        if not sp:
            raise ValidationError({"link_id": "Supplier product mapping not found in this shop."})

        updates = {}
        canon = {}
        if "supplier_sku" in validated_data:
            updates["supplier_sku"] = (validated_data["supplier_sku"] or "").strip()
            canon["supplier_sku"] = updates["supplier_sku"]
        if "last_cost_price" in validated_data:
            updates["last_cost_price"] = last_cost
            canon["last_cost_price"] = inv_services.canonicalize_decimal(last_cost) if last_cost is not None else None
        if "lead_time_days" in validated_data:
            updates["lead_time_days"] = int(lead_time) if lead_time is not None else None
            canon["lead_time_days"] = updates["lead_time_days"]
        if "min_order_quantity" in validated_data:
            updates["min_order_quantity"] = int(moq)
            canon["min_order_quantity"] = updates["min_order_quantity"]
        if "is_preferred" in validated_data:
            updates["is_preferred"] = bool(validated_data["is_preferred"])
            canon["is_preferred"] = updates["is_preferred"]
        if "is_active" in validated_data:
            updates["is_active"] = bool(validated_data["is_active"])
            canon["is_active"] = updates["is_active"]
        if not updates:
            raise ValidationError({"non_field_errors": "At least one updatable field is required."})

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.SUPPLIER_PRODUCT_UPDATE, sp.id, key, canon
        )
        if is_replay:
            return r_payload, r_status

        for k, v in updates.items():
            setattr(sp, k, v)
        sp.save(update_fields=[*updates.keys(), "updated_at"])

        payload_out = serialize_supplier_product_dict(sp)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.SUPPLIER_PRODUCT_UPDATE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            reference_type="SUPPLIER_PRODUCT",
            reference_id=sp.id,
            reference_code=sp.variant.sku,
        )
        return payload_out, status.HTTP_200_OK


def remove_supplier_product(shop_id, supplier_id, link_id, actor, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, None, mandatory=False)
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        supplier = Supplier.objects.select_for_update().filter(shop=shop, pk=supplier_id).first()
        if not supplier:
            raise ValidationError({"supplier_id": "Supplier not found in this shop."})

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.SUPPLIER_PRODUCT_DELETE, link_id, key, {"deleted": True}
        )
        if is_replay:
            return r_payload, r_status

        sp = SupplierProduct.objects.select_for_update().filter(shop=shop, supplier=supplier, pk=link_id).first()
        if not sp:
            raise ValidationError({"link_id": "Supplier product mapping not found in this shop."})
        sp.delete()
        _record_purchasing_op(
            shop,
            PurchasingOperationType.SUPPLIER_PRODUCT_DELETE,
            key,
            req_hash,
            status.HTTP_204_NO_CONTENT,
            {},
            actor,
            reference_type="SUPPLIER_PRODUCT",
            reference_id=link_id,
        )
        return None, status.HTTP_204_NO_CONTENT


# =============================================================================
# PURCHASE ORDER SERVICES
# =============================================================================


def _validate_and_normalize_po_items(raw_items):
    if not raw_items:
        raise ValidationError({"items": "At least one purchase order item is required."})
    seen = set()
    cleaned = []
    for entry in raw_items:
        vid = str(uuid.UUID(str(entry["variant_id"])))
        if vid in seen:
            raise ValidationError({"items": f"Duplicate variant_id '{vid}' in purchase order items."})
        seen.add(vid)

        qty = int(entry["ordered_quantity"])
        if qty <= 0:
            raise ValidationError({"items": "ordered_quantity must be a positive integer."})

        unit_cost = _quantize_money(entry.get("unit_cost"), "unit_cost")
        line_tax = _quantize_money(entry.get("tax_amount", "0.00"), "tax_amount")
        line_subtotal = (Decimal(qty) * unit_cost).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        line_total = line_subtotal + line_tax

        cleaned.append(
            {
                "variant_id": vid,
                "ordered_quantity": qty,
                "unit_cost": unit_cost,
                "tax_amount": line_tax,
                "line_subtotal": line_subtotal,
                "line_total": line_total,
                "canon": {
                    "variant_id": vid,
                    "ordered_quantity": qty,
                    "unit_cost": inv_services.canonicalize_decimal(unit_cost),
                    "tax_amount": inv_services.canonicalize_decimal(line_tax),
                },
            }
        )
    cleaned.sort(key=lambda x: x["variant_id"])
    return cleaned


def _compute_po_totals(cleaned_items):
    subtotal = sum((it["line_subtotal"] for it in cleaned_items), Decimal("0.00"))
    tax_total = sum((it["tax_amount"] for it in cleaned_items), Decimal("0.00"))
    total = subtotal + tax_total
    return subtotal, tax_total, total, tax_total > Decimal("0.00")


def create_purchase_order(shop_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    supplier_id_str = str(uuid.UUID(str(validated_data["supplier_id"])))
    branch_id_str = str(uuid.UUID(str(validated_data["destination_branch_id"])))
    cleaned_items = _validate_and_normalize_po_items(validated_data.get("items"))
    supplier_reference = (validated_data.get("supplier_reference") or "").strip()
    expected_date = validated_data.get("expected_delivery_date")
    notes = (validated_data.get("notes") or "").strip()

    canon_payload = {
        "supplier_id": supplier_id_str,
        "destination_branch_id": branch_id_str,
        "supplier_reference": supplier_reference,
        "expected_delivery_date": expected_date.isoformat() if expected_date else None,
        "notes": notes,
        "items": [it["canon"] for it in cleaned_items],
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders can only be created when the shop is ACTIVE.")

        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id_str])
        dest_branch = branch_map[uuid.UUID(branch_id_str)]
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, dest_branch)

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_CREATE, None, key, canon_payload
        )
        if is_replay:
            return r_payload, r_status

        if dest_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"destination_branch_id": "Destination branch must be ACTIVE."})

        variant_map = inv_services._lock_products_and_variants(shop, [it["variant_id"] for it in cleaned_items])
        for it in cleaned_items:
            v = variant_map[uuid.UUID(it["variant_id"])]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError({"items": f"SKU '{v.sku}' must be active on an ACTIVE product."})

        supplier = Supplier.objects.select_for_update().filter(shop=shop, pk=supplier_id_str).first()
        if not supplier:
            raise ValidationError({"supplier_id": "Supplier does not belong to this shop."})
        if supplier.status != SupplierStatus.ACTIVE:
            raise ValidationError({"supplier_id": "Cannot create a purchase order for an INACTIVE supplier."})

        list(PurchaseOrder.objects.select_for_update().filter(shop=shop).order_by("id"))
        subtotal, tax_total, total, tax_configured = _compute_po_totals(cleaned_items)

        po = PurchaseOrder.objects.create(
            shop=shop,
            supplier=supplier,
            destination_branch=dest_branch,
            po_number=_generate_next_po_number(shop),
            status=PurchaseOrderStatus.DRAFT,
            supplier_reference=supplier_reference,
            expected_delivery_date=expected_date,
            currency=shop.currency,
            subtotal_amount=subtotal,
            tax_amount=tax_total,
            total_amount=total,
            tax_configured=tax_configured,
            notes=notes,
            created_by=actor,
        )
        po_items = [
            PurchaseOrderItem.objects.create(
                purchase_order=po,
                variant=variant_map[uuid.UUID(it["variant_id"])],
                ordered_quantity=it["ordered_quantity"],
                unit_cost=it["unit_cost"],
                tax_amount=it["tax_amount"],
                line_total=it["line_total"],
            )
            for it in cleaned_items
        ]
        payload_out = serialize_po_dict(po, items=po_items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_CREATE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_201_CREATED


def _preread_po_scope(shop, po_id):
    row = (
        PurchaseOrder.objects.filter(shop=shop, pk=po_id)
        .values("id", "destination_branch_id", "supplier_id")
        .first()
    )
    if not row:
        raise ValidationError({"po_id": "Purchase order not found in this shop."})
    item_vids = list(
        PurchaseOrderItem.objects.filter(purchase_order_id=row["id"]).values_list("variant_id", flat=True)
    )
    return row["destination_branch_id"], row["supplier_id"], item_vids


def edit_purchase_order(shop_id, po_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    cleaned_items = _validate_and_normalize_po_items(validated_data["items"]) if "items" in validated_data else None

    canon_payload = {}
    if "supplier_id" in validated_data:
        canon_payload["supplier_id"] = str(uuid.UUID(str(validated_data["supplier_id"])))
    if "destination_branch_id" in validated_data:
        canon_payload["destination_branch_id"] = str(uuid.UUID(str(validated_data["destination_branch_id"])))
    if "supplier_reference" in validated_data:
        canon_payload["supplier_reference"] = (validated_data["supplier_reference"] or "").strip()
    if "expected_delivery_date" in validated_data:
        ed = validated_data["expected_delivery_date"]
        canon_payload["expected_delivery_date"] = ed.isoformat() if ed else None
    if "notes" in validated_data:
        canon_payload["notes"] = (validated_data["notes"] or "").strip()
    if cleaned_items is not None:
        canon_payload["items"] = [it["canon"] for it in cleaned_items]

    if not canon_payload:
        raise ValidationError({"non_field_errors": "At least one updatable field is required to edit a purchase order."})

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders cannot be edited unless the shop is ACTIVE.")

        curr_branch_id, curr_sup_id, existing_vids = _preread_po_scope(shop, po_id)
        branch_ids_to_lock = [curr_branch_id]
        if "destination_branch_id" in canon_payload:
            branch_ids_to_lock.append(uuid.UUID(canon_payload["destination_branch_id"]))

        branch_map = inv_services._lock_branches_and_assignments(shop, branch_ids_to_lock)
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch_map[curr_branch_id])
        if "destination_branch_id" in canon_payload:
            target_branch = branch_map[uuid.UUID(canon_payload["destination_branch_id"])]
            inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, target_branch)
        else:
            target_branch = branch_map[curr_branch_id]

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_EDIT, po_id, key, canon_payload
        )
        if is_replay:
            return r_payload, r_status

        all_vids = set(existing_vids)
        if cleaned_items is not None:
            all_vids.update(uuid.UUID(it["variant_id"]) for it in cleaned_items)
        variant_map = inv_services._lock_products_and_variants(shop, list(all_vids))

        sup_ids = sorted({curr_sup_id, *( [uuid.UUID(canon_payload["supplier_id"])] if "supplier_id" in canon_payload else [] )})
        sup_map = {
            s.id: s
            for s in Supplier.objects.select_for_update().filter(shop=shop, id__in=sup_ids).order_by("id")
        }
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        list(PurchaseOrderItem.objects.select_for_update().filter(purchase_order=po).order_by("id"))

        if po.status != PurchaseOrderStatus.DRAFT:
            raise ValidationError("Only DRAFT purchase orders can be edited.")

        if "supplier_id" in canon_payload:
            new_sup = sup_map.get(uuid.UUID(canon_payload["supplier_id"]))
            if not new_sup:
                raise ValidationError({"supplier_id": "Supplier does not belong to this shop."})
            if new_sup.status != SupplierStatus.ACTIVE:
                raise ValidationError({"supplier_id": "Target supplier must be ACTIVE."})
            po.supplier = new_sup

        if "destination_branch_id" in canon_payload:
            if target_branch.status != BranchStatus.ACTIVE:
                raise ValidationError({"destination_branch_id": "Destination branch must be ACTIVE."})
            po.destination_branch = target_branch

        if "supplier_reference" in canon_payload:
            po.supplier_reference = canon_payload["supplier_reference"]
        if "expected_delivery_date" in validated_data:
            po.expected_delivery_date = validated_data["expected_delivery_date"]
        if "notes" in canon_payload:
            po.notes = canon_payload["notes"]

        update_fields = [
            "supplier",
            "destination_branch",
            "supplier_reference",
            "expected_delivery_date",
            "notes",
            "updated_at",
        ]
        if cleaned_items is not None:
            for it in cleaned_items:
                v = variant_map[uuid.UUID(it["variant_id"])]
                if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                    raise ValidationError({"items": f"SKU '{v.sku}' must be active on an ACTIVE product."})
            PurchaseOrderItem.objects.filter(purchase_order=po).delete()
            new_items = [
                PurchaseOrderItem.objects.create(
                    purchase_order=po,
                    variant=variant_map[uuid.UUID(it["variant_id"])],
                    ordered_quantity=it["ordered_quantity"],
                    unit_cost=it["unit_cost"],
                    tax_amount=it["tax_amount"],
                    line_total=it["line_total"],
                )
                for it in cleaned_items
            ]
            subtotal, tax_total, total, tax_configured = _compute_po_totals(cleaned_items)
            po.subtotal_amount = subtotal
            po.tax_amount = tax_total
            po.total_amount = total
            po.tax_configured = tax_configured
            update_fields.extend(["subtotal_amount", "tax_amount", "total_amount", "tax_configured"])
        else:
            new_items = list(po.items.select_related("variant__product").order_by("variant__sku", "id"))

        po.save(update_fields=update_fields)
        payload_out = serialize_po_dict(po, items=new_items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_EDIT,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=po.destination_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_200_OK


def submit_purchase_order(shop_id, po_id, actor, validated_data=None, raw_header_key=None):
    validated_data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders cannot be submitted unless the shop is ACTIVE.")

        branch_id, sup_id, item_vids = _preread_po_scope(shop, po_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        dest_branch = branch_map[branch_id]
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, dest_branch)

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_SUBMIT, po_id, key, {}
        )
        if is_replay:
            return r_payload, r_status

        variant_map = inv_services._lock_products_and_variants(shop, item_vids)
        supplier = Supplier.objects.select_for_update().get(shop=shop, pk=sup_id)
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        items = list(
            PurchaseOrderItem.objects.select_for_update()
            .filter(purchase_order=po)
            .select_related("variant__product")
            .order_by("variant__sku", "id")
        )
        if po.status != PurchaseOrderStatus.DRAFT:
            raise inv_services.ConflictError(f"Cannot submit purchase order in '{po.status}' status.")
        if not items:
            raise ValidationError("Cannot submit an empty purchase order.")
        if supplier.status != SupplierStatus.ACTIVE:
            raise ValidationError({"supplier": "Supplier must be ACTIVE to submit a purchase order."})
        if dest_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"destination_branch": "Destination branch must be ACTIVE to submit a purchase order."})
        for it in items:
            v = variant_map[it.variant_id]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError({"items": f"SKU '{v.sku}' must remain active on an ACTIVE product."})

        po.status = PurchaseOrderStatus.SUBMITTED
        po.submitted_by = actor
        po.submitted_at = timezone.now()
        po.save(update_fields=["status", "submitted_by", "submitted_at", "updated_at"])

        payload_out = serialize_po_dict(po, items=items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_SUBMIT,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_200_OK


def approve_purchase_order(shop_id, po_id, actor, validated_data=None, raw_header_key=None):
    validated_data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders cannot be approved unless the shop is ACTIVE.")
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        branch_id, sup_id, item_vids = _preread_po_scope(shop, po_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        dest_branch = branch_map[branch_id]

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_APPROVE, po_id, key, {}
        )
        if is_replay:
            return r_payload, r_status

        variant_map = inv_services._lock_products_and_variants(shop, item_vids)
        supplier = Supplier.objects.select_for_update().get(shop=shop, pk=sup_id)
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        items = list(
            PurchaseOrderItem.objects.select_for_update()
            .filter(purchase_order=po)
            .select_related("variant__product")
            .order_by("variant__sku", "id")
        )
        if po.status not in (PurchaseOrderStatus.DRAFT, PurchaseOrderStatus.SUBMITTED):
            raise inv_services.ConflictError(f"Cannot approve purchase order in '{po.status}' status.")
        if not items:
            raise ValidationError("Cannot approve an empty purchase order.")
        if supplier.status != SupplierStatus.ACTIVE:
            raise ValidationError({"supplier": "Supplier must be ACTIVE to approve a purchase order."})
        if dest_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"destination_branch": "Destination branch must be ACTIVE to approve a purchase order."})
        for it in items:
            v = variant_map[it.variant_id]
            if not v.is_active or v.product.status != ProductStatus.ACTIVE:
                raise ValidationError({"items": f"SKU '{v.sku}' must remain active on an ACTIVE product."})

        now = timezone.now()
        if po.submitted_at is None:
            po.submitted_by = actor
            po.submitted_at = now
        po.status = PurchaseOrderStatus.APPROVED
        po.approved_by = actor
        po.approved_at = now
        po.save(update_fields=["status", "submitted_by", "submitted_at", "approved_by", "approved_at", "updated_at"])

        payload_out = serialize_po_dict(po, items=items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_APPROVE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_200_OK


def cancel_purchase_order(shop_id, po_id, actor, validated_data=None, raw_header_key=None):
    validated_data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    reason = (validated_data.get("reason") or "").strip()

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders cannot be cancelled unless the shop is ACTIVE.")

        branch_id, sup_id, item_vids = _preread_po_scope(shop, po_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        dest_branch = branch_map[branch_id]
        is_shop_wide = inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, dest_branch)

        if item_vids:
            inv_services._lock_products_and_variants(shop, item_vids)
        Supplier.objects.select_for_update().get(shop=shop, pk=sup_id)
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        items = list(
            PurchaseOrderItem.objects.select_for_update()
            .filter(purchase_order=po)
            .select_related("variant__product")
            .order_by("variant__sku", "id")
        )

        # Enforce shop-wide authorization for approved POs (including post-cancel replays) BEFORE idempotency check
        if (po.status == PurchaseOrderStatus.APPROVED or po.approved_at is not None) and not is_shop_wide:
            raise PermissionDenied("Only Shop-Wide Managers can cancel an approved purchase order.")

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_CANCEL, po_id, key, {"reason": reason}
        )
        if is_replay:
            return r_payload, r_status

        if po.status not in (
            PurchaseOrderStatus.DRAFT,
            PurchaseOrderStatus.SUBMITTED,
            PurchaseOrderStatus.APPROVED,
        ):
            raise inv_services.ConflictError(
                f"Cannot cancel purchase order in '{po.status}' status."
            )
        if PurchaseReceipt.objects.filter(purchase_order=po).exists():
            raise inv_services.ConflictError(
                "Cannot cancel a purchase order that already has recorded receipts; use close-short instead."
            )

        po.status = PurchaseOrderStatus.CANCELLED
        po.cancellation_reason = reason
        po.cancelled_by = actor
        po.cancelled_at = timezone.now()
        po.save(update_fields=["status", "cancellation_reason", "cancelled_by", "cancelled_at", "updated_at"])

        payload_out = serialize_po_dict(po, items=items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_CANCEL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_200_OK


def close_short_purchase_order(shop_id, po_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    reason = (validated_data.get("reason") or "").strip()
    if not reason:
        raise ValidationError({"reason": "A non-empty reason is required to close short a purchase order."})

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase orders cannot be closed short unless the shop is ACTIVE.")
        _require_shop_wide_manager(caller_org_mem, caller_shop_mem)

        branch_id, sup_id, item_vids = _preread_po_scope(shop, po_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        dest_branch = branch_map[branch_id]

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_CLOSE_SHORT, po_id, key, {"reason": reason}
        )
        if is_replay:
            return r_payload, r_status

        if item_vids:
            inv_services._lock_products_and_variants(shop, item_vids)
        Supplier.objects.select_for_update().get(shop=shop, pk=sup_id)
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        items = list(
            PurchaseOrderItem.objects.select_for_update()
            .filter(purchase_order=po)
            .select_related("variant__product")
            .order_by("variant__sku", "id")
        )
        if po.status != PurchaseOrderStatus.PARTIALLY_RECEIVED:
            raise inv_services.ConflictError(
                f"Only PARTIALLY_RECEIVED purchase orders can be closed short (current: '{po.status}')."
            )

        po.status = PurchaseOrderStatus.CLOSED_SHORT
        po.close_short_reason = reason
        po.closed_by = actor
        po.closed_at = timezone.now()
        po.save(update_fields=["status", "close_short_reason", "closed_by", "closed_at", "updated_at"])

        payload_out = serialize_po_dict(po, items=items)
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_CLOSE_SHORT,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_ORDER",
            reference_id=po.id,
            reference_code=po.po_number,
        )
        return payload_out, status.HTTP_200_OK


# =============================================================================
# PURCHASE RECEIVING SERVICE (PHASE 6 INVENTORY INTEGRATION)
# =============================================================================


def _validate_and_normalize_receive_items(raw_items):
    if not raw_items:
        raise ValidationError({"items": "At least one receipt line item is required."})
    seen = set()
    cleaned = []
    for entry in raw_items:
        po_item_id = str(uuid.UUID(str(entry["purchase_order_item_id"])))
        if po_item_id in seen:
            raise ValidationError({"items": f"Duplicate purchase_order_item_id '{po_item_id}' in receipt."})
        seen.add(po_item_id)

        accepted = int(entry.get("accepted_quantity", 0))
        damaged = int(entry.get("damaged_quantity", 0))
        rejected = int(entry.get("rejected_quantity", 0))
        reason = (entry.get("discrepancy_reason") or "").strip()

        if accepted < 0 or damaged < 0 or rejected < 0:
            raise ValidationError({"items": "Receipt quantities cannot be negative."})
        if accepted + damaged + rejected <= 0:
            raise ValidationError(
                {"items": "Each receipt item must have at least one accepted, damaged, or rejected unit."}
            )
        if (damaged > 0 or rejected > 0) and not reason:
            raise ValidationError(
                {"discrepancy_reason": "A non-empty discrepancy_reason is required when damaged or rejected units are recorded."}
            )

        cleaned.append(
            {
                "purchase_order_item_id": po_item_id,
                "accepted_quantity": accepted,
                "damaged_quantity": damaged,
                "rejected_quantity": rejected,
                "discrepancy_reason": reason,
            }
        )
    cleaned.sort(key=lambda x: x["purchase_order_item_id"])
    return cleaned


def receive_purchase_order(shop_id, po_id, actor, validated_data, raw_header_key=None):
    # Mandatory Idempotency-Key for stock-affecting receiving operations
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    cleaned_items = _validate_and_normalize_receive_items(validated_data.get("items"))
    supplier_invoice_number = (validated_data.get("supplier_invoice_number") or "").strip()
    delivery_notes = (validated_data.get("delivery_notes") or "").strip()

    canon_payload = {
        "supplier_invoice_number": supplier_invoice_number,
        "delivery_notes": delivery_notes,
        "items": cleaned_items,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Purchase order receiving is only permitted while the shop is ACTIVE.")

        branch_id, sup_id, item_vids = _preread_po_scope(shop, po_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        dest_branch = branch_map[branch_id]
        # Authorization BEFORE idempotency replay (Finding 1 safeguard)
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, dest_branch)

        key, req_hash, r_status, r_payload, is_replay = _check_purchasing_idempotency(
            shop, PurchasingOperationType.PO_RECEIVE, po_id, key, canon_payload
        )
        if is_replay:
            return r_payload, r_status

        if dest_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"destination_branch": "Destination branch must be ACTIVE to receive stock."})

        if item_vids:
            inv_services._lock_products_and_variants(shop, item_vids)
        Supplier.objects.select_for_update().get(shop=shop, pk=sup_id)
        po = PurchaseOrder.objects.select_for_update().get(shop=shop, pk=po_id)
        po_items = list(
            PurchaseOrderItem.objects.select_for_update()
            .filter(purchase_order=po)
            .select_related("variant__product")
            .order_by("id")
        )
        po_item_map = {str(it.id): it for it in po_items}

        if po.status not in (PurchaseOrderStatus.APPROVED, PurchaseOrderStatus.PARTIALLY_RECEIVED):
            raise inv_services.ConflictError(
                f"Only APPROVED or PARTIALLY_RECEIVED purchase orders can be received (current: '{po.status}')."
            )

        for entry in cleaned_items:
            po_item = po_item_map.get(entry["purchase_order_item_id"])
            if not po_item:
                raise ValidationError(
                    {"items": f"Purchase order item '{entry['purchase_order_item_id']}' does not belong to this PO."}
                )
            committed = entry["accepted_quantity"] + entry["damaged_quantity"]
            remaining = po_item.remaining_quantity
            if committed > remaining:
                raise ValidationError(
                    {
                        "items": (
                            f"Over-receiving prevented for SKU '{po_item.variant.sku}': "
                            f"accepted + damaged ({committed}) exceeds remaining quantity ({remaining})."
                        )
                    }
                )

        # Lock existing shop receipts to allocate a concurrency-safe receipt_number
        list(PurchaseReceipt.objects.select_for_update().filter(shop=shop).order_by("id"))
        receipt_num = _generate_next_receipt_number(shop)
        now = timezone.now()

        receipt = PurchaseReceipt(
            shop=shop,
            purchase_order=po,
            branch=dest_branch,
            receipt_number=receipt_num,
            supplier_invoice_number=supplier_invoice_number,
            delivery_notes=delivery_notes,
            received_by=actor,
            received_at=now,
        )
        receipt_id = receipt.id

        accepted_inv_items = []
        created_receipt_items = []
        for entry in cleaned_items:
            po_item = po_item_map[entry["purchase_order_item_id"]]
            accepted = entry["accepted_quantity"]
            damaged = entry["damaged_quantity"]
            rejected = entry["rejected_quantity"]

            if accepted > 0 or damaged > 0:
                po_item.received_accepted_quantity += accepted
                po_item.received_damaged_quantity += damaged
                po_item.save(update_fields=["received_accepted_quantity", "received_damaged_quantity"])

            if accepted > 0:
                accepted_inv_items.append({"variant_id": str(po_item.variant_id), "quantity": accepted})

            created_receipt_items.append(
                PurchaseReceiptItem(
                    receipt=receipt,
                    purchase_order_item=po_item,
                    variant=po_item.variant,
                    accepted_quantity=accepted,
                    damaged_quantity=damaged,
                    rejected_quantity=rejected,
                    discrepancy_reason=entry["discrepancy_reason"],
                    unit_cost_snapshot=po_item.unit_cost,
                )
            )

        # Delegate accepted units strictly to Phase 6 inventory service
        inv_payload = None
        if accepted_inv_items:
            ref_code = f"{po.po_number}/{receipt_num}"
            reason = delivery_notes or f"Purchase order {po.po_number} receipt ({receipt_num})"
            if supplier_invoice_number:
                reason = f"{reason} [Supplier Inv: {supplier_invoice_number}]"
            inv_payload, _ = inv_services.record_stock_receipt(
                shop.id,
                dest_branch.id,
                actor,
                {
                    "receipt_type": MovementType.PURCHASE_RECEIPT,
                    "reference_code": ref_code,
                    "reason": reason,
                    "items": accepted_inv_items,
                },
                raw_header_key=f"po-rec:{receipt_id}",
                reference_type="PURCHASE_RECEIPT",
                reference_id=receipt_id,
            )
            receipt.inventory_operation_id = uuid.UUID(inv_payload["operation_id"])

        receipt.save()
        for r_item in created_receipt_items:
            r_item.save()

        if all(it.remaining_quantity == 0 for it in po_items):
            po.status = PurchaseOrderStatus.RECEIVED
        else:
            po.status = PurchaseOrderStatus.PARTIALLY_RECEIVED
        po.save(update_fields=["status", "updated_at"])

        payload_out = serialize_receipt_dict(receipt, items=created_receipt_items)
        payload_out["inventory_movements"] = inv_payload["movements"] if inv_payload else []
        _record_purchasing_op(
            shop,
            PurchasingOperationType.PO_RECEIVE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=dest_branch,
            reference_type="PURCHASE_RECEIPT",
            reference_id=receipt.id,
            reference_code=receipt.receipt_number,
        )
        return payload_out, status.HTTP_201_CREATED
