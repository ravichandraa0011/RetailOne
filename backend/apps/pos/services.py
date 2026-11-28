import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from apps.catalog import services as catalog_services
from apps.catalog.codes import parse_catalog_qr_target
from apps.catalog.models import ItemSerialNumber, ProductStatus, ProductVariant, SerialStatus
from apps.customers import services as customer_services
from apps.inventory import services as inv_services
from apps.inventory.models import BranchInventory, InventoryOperation
from apps.inventory.permissions import get_permitted_branch_ids
from apps.shops.models import Branch, BranchStatus, ShopStatus
from apps.shops.permissions import get_effective_branch_role
from .models import (
    POSOperation,
    POSOperationType,
    POSPayment,
    POSPaymentMethod,
    POSPaymentStatus,
    POSReturn,
    POSReturnStatus,
    POSSale,
    POSSaleItem,
    POSSaleItemSerial,
    POSSaleStatus,
    SalePaymentStatus,
    ShopPOSCounter,
)

MONEY_QUANTUM = Decimal("0.01")
ZERO_MONEY = Decimal("0.00")
TAX_DISCLAIMER_TEXT = (
    "Non-taxable Sales Receipt (automated statutory GST/VAT invoice is not enabled)."
)


def _quantize_money(value, field_name, allow_zero=False) -> Decimal:
    if value is None or value == "":
        raise ValidationError({field_name: f"A valid monetary value is required for {field_name}."})
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValidationError({field_name: f"Invalid decimal value for {field_name}."}) from exc
    if not dec.is_finite():
        raise ValidationError({field_name: f"Non-finite value is not allowed for {field_name}."})
    if dec < ZERO_MONEY:
        raise ValidationError({field_name: f"{field_name} cannot be negative."})
    quantized = dec.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    if not allow_zero and quantized <= ZERO_MONEY:
        raise ValidationError({field_name: f"{field_name} must be greater than 0.00."})
    return quantized


def _resolve_optional_idempotency_key(raw_header_key=None, body_key=None, mandatory=False):
    if mandatory or raw_header_key is not None or body_key is not None:
        return inv_services.resolve_idempotency_key(raw_header_key, body_key)
    return None


def _check_pos_idempotency(shop, op_type, target_id, key, payload):
    req_hash = inv_services.compute_request_hash(op_type, shop.id, target_id, payload)
    if key is None:
        return None, req_hash, None, None, False
    existing = POSOperation.objects.filter(shop=shop, idempotency_key=key).first()
    if existing:
        if existing.request_hash == req_hash:
            return key, req_hash, existing.response_status, existing.response_payload, True
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, target, or request payload."
        )
    return key, req_hash, None, None, False


def _record_pos_op(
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
    return POSOperation.objects.create(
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


def _flatten_validation_error(exc: ValidationError) -> str:
    detail = exc.detail
    if isinstance(detail, dict):
        parts = []
        for k, v in detail.items():
            if isinstance(v, (list, tuple)):
                parts.append(f"{k}: {', '.join(str(x) for x in v)}")
            else:
                parts.append(f"{k}: {v}")
        return "; ".join(parts)
    if isinstance(detail, (list, tuple)):
        return "; ".join(str(x) for x in detail)
    return str(detail)


def _lock_shop_pos_counter(shop) -> ShopPOSCounter:
    counter = ShopPOSCounter.objects.select_for_update().filter(shop=shop).first()
    if counter is None:
        try:
            with transaction.atomic():
                ShopPOSCounter.objects.create(shop=shop)
        except IntegrityError:
            pass
        counter = ShopPOSCounter.objects.select_for_update().get(shop=shop)
    return counter


def _allocate_sale_number(shop) -> str:
    counter = _lock_shop_pos_counter(shop)
    seq = counter.next_sale_seq
    counter.next_sale_seq = seq + 1
    counter.save(update_fields=["next_sale_seq", "updated_at"])
    return f"POS-{seq:05d}"


def _allocate_receipt_number(shop) -> str:
    counter = _lock_shop_pos_counter(shop)
    seq = counter.next_receipt_seq
    counter.next_receipt_seq = seq + 1
    counter.save(update_fields=["next_receipt_seq", "updated_at"])
    return f"RCP-{seq:05d}"


def _get_variant_configured_price(variant: ProductVariant):
    raw_price = variant.price_override if variant.price_override is not None else variant.product.base_price
    if raw_price is None:
        return None
    return Decimal(str(raw_price)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _resolve_variant_unit_price(variant: ProductVariant) -> Decimal:
    unit_price = _get_variant_configured_price(variant)
    if unit_price is None:
        raise ValidationError(
            {"items": f"SKU '{variant.sku}' has no configured selling price and cannot be sold at POS."}
        )
    if unit_price <= ZERO_MONEY:
        raise ValidationError(
            {
                "items": (
                    f"SKU '{variant.sku}' has selling price {unit_price:.2f}; "
                    "zero-price sales are not supported in Phase 7B1."
                )
            }
        )
    return unit_price


def serialize_sale_item_dict(item: POSSaleItem) -> dict:
    serial_links = list(item.serial_links.all())
    return {
        "id": str(item.id),
        "variant_id": str(item.variant_id),
        "product_id": str(item.variant.product_id),
        "track_serial_numbers": item.variant.product.track_serial_numbers,
        "product_code_snapshot": item.product_code_snapshot,
        "product_name_snapshot": item.product_name_snapshot,
        "sku_snapshot": item.sku_snapshot,
        "barcode_snapshot": item.barcode_snapshot,
        "size_snapshot": item.size_snapshot,
        "color_snapshot": item.color_snapshot,
        "quantity": item.quantity,
        "unit_price": f"{item.unit_price:.2f}",
        "line_total": f"{item.line_total:.2f}",
        "serial_numbers": [link.serial_number_snapshot for link in serial_links],
        "serials": [
            {"id": str(link.serial_item_id), "serial_number": link.serial_number_snapshot}
            for link in serial_links
        ],
    }


def serialize_payment_dict(payment: POSPayment) -> dict:
    return {
        "id": str(payment.id),
        "shop_id": str(payment.shop_id),
        "sale_id": str(payment.sale_id),
        "payment_method": payment.payment_method,
        "status": payment.status,
        "amount": f"{payment.amount:.2f}",
        "tendered_amount": f"{payment.tendered_amount:.2f}",
        "change_given": f"{payment.change_given:.2f}",
        "external_reference": payment.external_reference,
        "confirmation_notes": payment.confirmation_notes,
        "failure_reason": payment.failure_reason,
        "recorded_by_id": str(payment.recorded_by_id),
        "recorded_by_email": payment.recorded_by.email,
        "confirmed_by_id": str(payment.confirmed_by_id) if payment.confirmed_by_id else None,
        "confirmed_by_email": payment.confirmed_by.email if payment.confirmed_by else None,
        "confirmed_at": payment.confirmed_at.isoformat() if payment.confirmed_at else None,
        "created_at": payment.created_at.isoformat() if payment.created_at else None,
        "updated_at": payment.updated_at.isoformat() if payment.updated_at else None,
    }


def serialize_sale_dict(sale: POSSale, items=None, payments=None) -> dict:
    item_list = (
        list(items)
        if items is not None
        else list(
            sale.items.select_related("variant", "variant__product")
            .prefetch_related("serial_links")
            .order_by("sku_snapshot", "id")
        )
    )
    payment_list = (
        list(payments)
        if payments is not None
        else list(sale.payments.select_related("recorded_by", "confirmed_by").order_by("created_at", "id"))
    )
    remaining_due = max(ZERO_MONEY, sale.total_amount - sale.confirmed_paid_amount).quantize(
        MONEY_QUANTUM, rounding=ROUND_HALF_UP
    )
    return {
        "id": str(sale.id),
        "shop_id": str(sale.shop_id),
        "branch_id": str(sale.branch_id),
        "branch_name": sale.branch.name,
        "branch_code": sale.branch.code,
        "inventory_operation_id": str(sale.inventory_operation_id) if sale.inventory_operation_id else None,
        "sale_number": sale.sale_number,
        "receipt_number": sale.receipt_number,
        "status": sale.status,
        "payment_status": sale.payment_status,
        "currency": sale.currency,
        "subtotal_amount": f"{sale.subtotal_amount:.2f}",
        "discount_amount": f"{sale.discount_amount:.2f}",
        "tax_amount": f"{sale.tax_amount:.2f}",
        "total_amount": f"{sale.total_amount:.2f}",
        "confirmed_paid_amount": f"{sale.confirmed_paid_amount:.2f}",
        "remaining_due_amount": f"{remaining_due:.2f}",
        "cash_change_given": f"{sale.cash_change_given:.2f}",
        "tax_configured": sale.tax_configured,
        "tax_disclaimer": TAX_DISCLAIMER_TEXT,
        "reconciliation_required": sale.reconciliation_required,
        "reconciliation_reason": sale.reconciliation_reason,
        "customer_id": str(sale.customer_id) if sale.customer_id else None,
        "customer_code": sale.customer.customer_code if sale.customer_id else "",
        "customer_name": sale.customer_name,
        "customer_phone": sale.customer_phone,
        "notes": sale.notes,
        "cancellation_reason": sale.cancellation_reason,
        "cashier_id": str(sale.cashier_id),
        "cashier_email": sale.cashier.email,
        "completed_by_id": str(sale.completed_by_id) if sale.completed_by_id else None,
        "completed_by_email": sale.completed_by.email if sale.completed_by else None,
        "cancelled_by_id": str(sale.cancelled_by_id) if sale.cancelled_by_id else None,
        "cancelled_by_email": sale.cancelled_by.email if sale.cancelled_by else None,
        "completed_at": sale.completed_at.isoformat() if sale.completed_at else None,
        "cancelled_at": sale.cancelled_at.isoformat() if sale.cancelled_at else None,
        "created_at": sale.created_at.isoformat() if sale.created_at else None,
        "updated_at": sale.updated_at.isoformat() if sale.updated_at else None,
        "items": [serialize_sale_item_dict(item) for item in item_list],
        "payments": [serialize_payment_dict(p) for p in payment_list],
    }


def serialize_receipt_dict(sale: POSSale) -> dict:
    item_list = list(
        sale.items.select_related("variant", "variant__product")
        .prefetch_related("serial_links")
        .order_by("sku_snapshot", "id")
    )
    payment_list = list(
        sale.payments.select_related("recorded_by", "confirmed_by")
        .filter(status=POSPaymentStatus.CONFIRMED)
        .order_by("created_at", "id")
    )
    shop = sale.shop
    branch = sale.branch
    return {
        "document_title": "Sales Receipt",
        "sale_id": str(sale.id),
        "sale_number": sale.sale_number,
        "receipt_number": sale.receipt_number,
        "status": sale.status,
        "payment_status": sale.payment_status,
        "issued_at": sale.completed_at.isoformat() if sale.completed_at else None,
        "currency": sale.currency,
        "tax_configured": False,
        "tax_disclaimer": TAX_DISCLAIMER_TEXT,
        "shop": {
            "id": str(shop.id),
            "name": shop.name,
            "code": shop.code,
            "contact_phone": shop.contact_phone,
            "contact_email": shop.contact_email,
            "tax_identifier": shop.tax_identifier,
        },
        "branch": {
            "id": str(branch.id),
            "name": branch.name,
            "code": branch.code,
            "phone_number": branch.phone_number,
            "address_line1": branch.address_line1,
            "address_line2": branch.address_line2,
            "city": branch.city,
            "state": branch.state,
            "postal_code": branch.postal_code,
        },
        "cashier_email": sale.cashier.email,
        "completed_by_email": sale.completed_by.email if sale.completed_by else None,
        "customer_id": str(sale.customer_id) if sale.customer_id else None,
        "customer_code": sale.customer.customer_code if sale.customer_id else "",
        "customer_name": sale.customer_name,
        "customer_phone": sale.customer_phone,
        "subtotal_amount": f"{sale.subtotal_amount:.2f}",
        "discount_amount": f"{sale.discount_amount:.2f}",
        "tax_amount": f"{sale.tax_amount:.2f}",
        "total_amount": f"{sale.total_amount:.2f}",
        "confirmed_paid_amount": f"{sale.confirmed_paid_amount:.2f}",
        "cash_change_given": f"{sale.cash_change_given:.2f}",
        "items": [serialize_sale_item_dict(item) for item in item_list],
        "payments": [serialize_payment_dict(p) for p in payment_list],
    }


def lookup_branch_catalog(shop, branch, search="", barcode="", qr="", in_stock_only=False):
    qs = (
        ProductVariant.objects.filter(
            product__shop=shop,
            product__status=ProductStatus.ACTIVE,
            is_active=True,
        )
        .select_related("product", "product__category")
        .order_by("product__name", "sku", "id")
    )

    clean_barcode = (barcode or "").strip()
    clean_search = (search or "").strip()
    clean_qr = (qr or "").strip()
    matched_serial = None

    qr_target = None
    if clean_qr:
        qr_target = parse_catalog_qr_target(clean_qr)
        if qr_target is None:
            raise ValidationError({"qr": "Unrecognized RetailOne QR payload."})
    else:
        for candidate in (clean_barcode, clean_search):
            parsed = parse_catalog_qr_target(candidate)
            if parsed is not None:
                qr_target = parsed
                break

    if qr_target is not None:
        qr_shop_id, qr_prod_id, qr_var_id, qr_serial_id = qr_target
        if qr_shop_id != shop.id:
            raise PermissionDenied("Scanned QR code belongs to a different shop.")
        if qr_serial_id is not None:
            ser_obj = (
                ItemSerialNumber.objects.filter(pk=qr_serial_id, shop=shop)
                .select_related("product", "variant", "branch")
                .first()
            )
            if ser_obj is None:
                raise ValidationError({"qr": "Scanned serial QR tag was not found in this shop."})
            if qr_prod_id is not None and ser_obj.product_id != qr_prod_id:
                raise ValidationError({"qr": "QR payload conflicts with serial product."})
            if qr_var_id is not None and ser_obj.variant_id != qr_var_id:
                raise ValidationError({"qr": "QR payload conflicts with serial variant."})
            if (
                ser_obj.product.status != ProductStatus.ACTIVE
                or ser_obj.variant_id is None
                or not ser_obj.variant.is_active
            ):
                raise ValidationError(
                    {"qr": f"Serial '{ser_obj.serial_number}' belongs to an inactive catalog item."}
                )
            if ser_obj.branch_id != branch.id:
                cur_b = ser_obj.branch.code if ser_obj.branch_id else "IN_TRANSIT"
                raise ValidationError(
                    {
                        "qr": (
                            f"Serial '{ser_obj.serial_number}' belongs to branch '{cur_b}', "
                            f"not '{branch.code}'."
                        )
                    }
                )
            if ser_obj.status != SerialStatus.IN_STOCK:
                raise ValidationError(
                    {
                        "qr": (
                            f"Serial '{ser_obj.serial_number}' has status '{ser_obj.status}' "
                            "and cannot be sold at POS."
                        )
                    }
                )
            matched_serial = ser_obj
            qs = qs.filter(pk=ser_obj.variant_id)
        elif qr_var_id is not None:
            qs = qs.filter(pk=qr_var_id)
            if qr_prod_id is not None:
                qs = qs.filter(product_id=qr_prod_id)
        elif qr_prod_id is not None:
            qs = qs.filter(product_id=qr_prod_id)
    elif clean_barcode:
        ser_obj = (
            ItemSerialNumber.objects.filter(shop=shop, serial_number__iexact=clean_barcode)
            .select_related("product", "variant", "branch")
            .first()
        )
        if ser_obj is not None:
            if (
                ser_obj.product.status != ProductStatus.ACTIVE
                or ser_obj.variant_id is None
                or not ser_obj.variant.is_active
            ):
                raise ValidationError(
                    {"barcode": f"Serial '{ser_obj.serial_number}' belongs to an inactive catalog item."}
                )
            if ser_obj.branch_id != branch.id:
                cur_b = ser_obj.branch.code if ser_obj.branch_id else "IN_TRANSIT"
                raise ValidationError(
                    {
                        "barcode": (
                            f"Serial '{ser_obj.serial_number}' is currently at branch '{cur_b}', "
                            f"not '{branch.code}'."
                        )
                    }
                )
            if ser_obj.status != SerialStatus.IN_STOCK:
                raise ValidationError(
                    {
                        "barcode": (
                            f"Serial '{ser_obj.serial_number}' has status '{ser_obj.status}' "
                            "and cannot be sold at POS."
                        )
                    }
                )
            matched_serial = ser_obj
            qs = qs.filter(pk=ser_obj.variant_id)
        else:
            qs = qs.filter(Q(internal_barcode__iexact=clean_barcode) | Q(sku__iexact=clean_barcode))
    elif clean_search:
        exact_ser = (
            ItemSerialNumber.objects.filter(
                shop=shop,
                branch=branch,
                status=SerialStatus.IN_STOCK,
                serial_number__iexact=clean_search,
                product__status=ProductStatus.ACTIVE,
                variant__isnull=False,
                variant__is_active=True,
            )
            .select_related("variant")
            .first()
        )
        if exact_ser is not None:
            matched_serial = exact_ser
        qs = qs.filter(
            Q(internal_barcode__icontains=clean_search)
            | Q(sku__icontains=clean_search)
            | Q(product__product_code__icontains=clean_search)
            | Q(product__name__icontains=clean_search)
            | Q(color__icontains=clean_search)
            | Q(size__icontains=clean_search)
            | Q(
                serial_numbers__shop=shop,
                serial_numbers__branch=branch,
                serial_numbers__status=SerialStatus.IN_STOCK,
                serial_numbers__serial_number__icontains=clean_search,
            )
        ).distinct()

    variants = list(qs)
    inv_map = {
        inv.variant_id: inv
        for inv in BranchInventory.objects.filter(
            shop=shop,
            branch=branch,
            variant_id__in=[v.id for v in variants],
        )
    }
    serial_vids = [v.id for v in variants if v.product.track_serial_numbers]
    in_stock_serials_map = {}
    if serial_vids:
        for ser in (
            ItemSerialNumber.objects.filter(
                shop=shop,
                branch=branch,
                variant_id__in=serial_vids,
                status=SerialStatus.IN_STOCK,
            )
            .order_by("serial_number", "id")
        ):
            in_stock_serials_map.setdefault(ser.variant_id, []).append(ser)

    exact_key = (clean_barcode or clean_search).lower()
    rows = []
    exact_unpriced_variants = []
    exact_zero_price_variants = []
    for v in variants:
        inv = inv_map.get(v.id)
        on_hand = inv.on_hand if inv else 0
        reserved = inv.reserved if inv else 0
        available = max(0, on_hand - reserved)
        exact_match = bool(
            qr_target is not None
            or (matched_serial is not None and matched_serial.variant_id == v.id)
            or (
                exact_key
                and (
                    (v.internal_barcode and v.internal_barcode.lower() == exact_key)
                    or v.sku.lower() == exact_key
                    or v.product.product_code.lower() == exact_key
                )
            )
        )
        unit_price = _get_variant_configured_price(v)
        if unit_price is None:
            if clean_barcode or qr_target is not None or exact_match:
                exact_unpriced_variants.append(v)
            continue
        if unit_price <= ZERO_MONEY:
            if clean_barcode or qr_target is not None or exact_match:
                exact_zero_price_variants.append(v)
            continue
        if in_stock_only and available <= 0:
            continue

        var_serials = in_stock_serials_map.get(v.id, [])
        row_matched_serial = (
            {
                "id": str(matched_serial.id),
                "serial_number": matched_serial.serial_number,
                "status": matched_serial.status,
                "branch_id": str(matched_serial.branch_id) if matched_serial.branch_id else None,
            }
            if matched_serial is not None and matched_serial.variant_id == v.id
            else None
        )
        preview_serials = [
            {"id": str(s.id), "serial_number": s.serial_number, "notes": s.notes}
            for s in var_serials[:50]
        ]
        if matched_serial is not None and matched_serial.variant_id == v.id:
            if all(p["id"] != str(matched_serial.id) for p in preview_serials):
                preview_serials.insert(
                    0,
                    {
                        "id": str(matched_serial.id),
                        "serial_number": matched_serial.serial_number,
                        "notes": matched_serial.notes,
                    },
                )

        rows.append(
            {
                "variant_id": str(v.id),
                "product_id": str(v.product_id),
                "product_code": v.product.product_code,
                "product_name": v.product.name,
                "category_name": v.product.category.name if v.product.category else "",
                "sku": v.sku,
                "internal_barcode": v.internal_barcode or "",
                "barcode_type": v.barcode_type,
                "size": v.size,
                "color": v.color,
                "track_serial_numbers": v.product.track_serial_numbers,
                "unit_price": f"{unit_price:.2f}",
                "on_hand": on_hand,
                "reserved": reserved,
                "available": available,
                "available_serials_count": len(var_serials),
                "available_serials": preview_serials,
                "matched_serial": row_matched_serial,
                "_exact_match": exact_match,
            }
        )

    if not rows and exact_unpriced_variants:
        v0 = exact_unpriced_variants[0]
        field_key = "qr" if clean_qr else ("barcode" if clean_barcode else "search")
        raise ValidationError(
            {field_key: f"SKU '{v0.sku}' has no configured selling price and cannot be sold at POS."}
        )
    if not rows and exact_zero_price_variants:
        v0 = exact_zero_price_variants[0]
        field_key = "qr" if clean_qr else ("barcode" if clean_barcode else "search")
        raise ValidationError(
            {field_key: f"SKU '{v0.sku}' has selling price 0.00; zero-price sales are not supported in Phase 7B1."}
        )

    if exact_key:
        rows.sort(key=lambda r: (0 if r["_exact_match"] else 1, r["product_name"].lower(), r["sku"].lower()))
    for r in rows:
        r.pop("_exact_match", None)
    return rows


def lookup_branch_serials(
    shop,
    branch,
    variant_id=None,
    status_filter="",
    search="",
    barcode="",
    qr="",
):
    qs = (
        ItemSerialNumber.objects.filter(
            shop=shop,
            branch=branch,
            product__status=ProductStatus.ACTIVE,
            variant__isnull=False,
            variant__is_active=True,
        )
        .select_related("product", "variant", "branch")
        .order_by("serial_number", "id")
    )
    if variant_id is not None:
        qs = qs.filter(variant_id=variant_id)

    clean_qr = (qr or "").strip()
    clean_barcode = (barcode or "").strip()
    clean_search = (search or "").strip()
    clean_status = (status_filter or "").strip().upper()

    if clean_qr:
        qr_target = parse_catalog_qr_target(clean_qr)
        if qr_target is None:
            raise ValidationError({"qr": "Unrecognized RetailOne QR payload."})
        qr_shop_id, qr_prod_id, qr_var_id, qr_serial_id = qr_target
        if qr_shop_id != shop.id:
            raise PermissionDenied("Scanned QR code belongs to a different shop.")
        if qr_serial_id is not None:
            ser_obj = ItemSerialNumber.objects.filter(pk=qr_serial_id, shop=shop).select_related("branch").first()
            if ser_obj is None:
                raise ValidationError({"qr": "Serial item not found in this shop."})
            if ser_obj.branch_id != branch.id:
                raise ValidationError(
                    {"qr": f"Serial '{ser_obj.serial_number}' does not belong to branch '{branch.code}'."}
                )
            qs = qs.filter(pk=ser_obj.id)
        elif qr_var_id is not None:
            qs = qs.filter(variant_id=qr_var_id)
        elif qr_prod_id is not None:
            qs = qs.filter(product_id=qr_prod_id)
    elif clean_barcode:
        ser_direct = (
            ItemSerialNumber.objects.filter(shop=shop, serial_number__iexact=clean_barcode)
            .select_related("branch")
            .first()
        )
        if ser_direct is not None:
            if ser_direct.branch_id != branch.id:
                raise ValidationError(
                    {"barcode": f"Serial '{ser_direct.serial_number}' belongs to another branch or is in transit."}
                )
            qs = qs.filter(pk=ser_direct.id)
        else:
            qs = qs.filter(
                Q(variant__internal_barcode__iexact=clean_barcode)
                | Q(variant__sku__iexact=clean_barcode)
            )
    elif clean_search:
        qs = qs.filter(
            Q(serial_number__icontains=clean_search)
            | Q(variant__sku__icontains=clean_search)
            | Q(product__product_code__icontains=clean_search)
            | Q(product__name__icontains=clean_search)
        )

    if clean_status and clean_status != "ALL":
        valid_statuses = {s for s, _ in SerialStatus.choices}
        if clean_status not in valid_statuses:
            raise ValidationError({"status": f"Invalid serial status '{clean_status}'."})
        qs = qs.filter(status=clean_status)
    elif not clean_qr and not clean_barcode and not clean_status:
        qs = qs.filter(status=SerialStatus.IN_STOCK)

    rows = []
    for ser in qs:
        unit_price = _get_variant_configured_price(ser.variant)
        rows.append(
            {
                "id": str(ser.id),
                "serial_number": ser.serial_number,
                "status": ser.status,
                "product_id": str(ser.product_id),
                "product_code": ser.product.product_code,
                "product_name": ser.product.name,
                "variant_id": str(ser.variant_id),
                "sku": ser.variant.sku,
                "size": ser.variant.size,
                "color": ser.variant.color,
                "unit_price": f"{unit_price:.2f}" if unit_price is not None else None,
                "branch_id": str(ser.branch_id) if ser.branch_id else None,
                "branch_code": ser.branch.code if ser.branch_id else None,
                "notes": ser.notes,
            }
        )
    return rows


def _canonicalize_pos_cart_items(raw_items) -> tuple[list[dict], list[dict]]:
    distinct_items = inv_services._validate_distinct_items_with_serials(raw_items)
    canon_items = []
    for i in distinct_items:
        entry = {"variant_id": i["variant_id"], "quantity": i["quantity"]}
        if i.get("serial_ids"):
            entry["serial_ids"] = sorted(i["serial_ids"])
        if i.get("serial_numbers"):
            entry["serial_numbers"] = sorted(i["serial_numbers"])
        canon_items.append(entry)
    canon_items.sort(key=lambda x: x["variant_id"])
    return distinct_items, canon_items


def _validate_and_resolve_items(shop, raw_items, *, branch=None):
    distinct_items = inv_services._validate_distinct_items_with_serials(raw_items)
    variant_ids = [uuid.UUID(i["variant_id"]) for i in distinct_items]
    variant_map = inv_services._lock_products_and_variants(shop, variant_ids)

    resolved = []
    subtotal = ZERO_MONEY
    canon_items = []
    serial_ids_by_variant = {}
    for i in distinct_items:
        vid_str = i["variant_id"]
        vid = uuid.UUID(vid_str)
        qty = i["quantity"]
        v = variant_map[vid]
        if not v.is_active or v.product.status != ProductStatus.ACTIVE:
            raise ValidationError(
                {"items": f"SKU '{v.sku}' must belong to an ACTIVE product and active variant."}
            )
        unit_price = _resolve_variant_unit_price(v)
        req_sids = i.get("serial_ids")
        req_snums = i.get("serial_numbers")
        resolved_serials = []
        if v.product.track_serial_numbers:
            provided = req_sids if req_sids is not None else req_snums
            if not provided or len(provided) != qty:
                raise ValidationError(
                    {
                        "items": (
                            f"Serial-tracked SKU '{v.sku}' requires {qty} exact IN_STOCK serial number(s)."
                        )
                    }
                )
            if branch is None:
                raise ValidationError({"branch_id": "Branch context is required to validate serial numbers."})
            resolved_serials = inv_services._resolve_target_serials_locked(
                shop,
                branch=branch,
                variant=v,
                raw_serial_ids=req_sids,
                raw_serial_numbers=req_snums,
                allowed_statuses=(SerialStatus.IN_STOCK,),
            )
            serial_ids_by_variant[vid_str] = [str(s.id) for s in resolved_serials]
        else:
            if req_sids or req_snums:
                raise ValidationError(
                    {"items": f"Product '{v.product.name}' does not have track_serial_numbers enabled."}
                )

        line_total = (unit_price * Decimal(qty)).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        subtotal = (subtotal + line_total).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        resolved.append(
            {
                "variant": v,
                "quantity": qty,
                "unit_price": unit_price,
                "line_total": line_total,
                "serials": resolved_serials,
            }
        )
        c_entry = {"variant_id": vid_str, "quantity": qty}
        if req_sids:
            c_entry["serial_ids"] = sorted(req_sids)
        if req_snums:
            c_entry["serial_numbers"] = sorted(req_snums)
        canon_items.append(c_entry)

    canon_items.sort(key=lambda x: x["variant_id"])
    return resolved, canon_items, subtotal, serial_ids_by_variant


def _recompute_sale_payment_totals(sale: POSSale):
    payments = list(sale.payments.all())
    confirmed_paid = sum(
        (p.amount for p in payments if p.status == POSPaymentStatus.CONFIRMED),
        ZERO_MONEY,
    ).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
    cash_change = sum(
        (p.change_given for p in payments if p.status == POSPaymentStatus.CONFIRMED),
        ZERO_MONEY,
    ).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)

    if confirmed_paid > sale.total_amount:
        raise ValidationError({"amount": "Confirmed payments cannot exceed total sale amount."})

    if confirmed_paid == sale.total_amount and sale.total_amount > ZERO_MONEY:
        pay_status = SalePaymentStatus.PAID
    elif confirmed_paid > ZERO_MONEY:
        pay_status = SalePaymentStatus.PARTIAL
    elif any(p.status == POSPaymentStatus.FAILED for p in payments):
        pay_status = SalePaymentStatus.FAILED
    else:
        pay_status = SalePaymentStatus.UNPAID

    sale.confirmed_paid_amount = confirmed_paid
    sale.cash_change_given = cash_change
    sale.payment_status = pay_status
    sale.save(update_fields=["confirmed_paid_amount", "cash_change_given", "payment_status", "updated_at"])
    return payments


def _preread_sale_branch_id(shop, sale_id):
    row = POSSale.objects.filter(shop=shop, pk=sale_id).values("id", "branch_id").first()
    if not row:
        raise NotFound("POS sale not found in this shop.")
    return row["branch_id"]


def _validate_and_prepare_payment_attrs(sale: POSSale, payment_method: str, amount_raw, tendered_raw, confirmed_received):
    if payment_method not in POSPaymentMethod.values:
        raise ValidationError({"payment_method": "Invalid POS payment method."})

    remaining_due = (sale.total_amount - sale.confirmed_paid_amount).quantize(
        MONEY_QUANTUM, rounding=ROUND_HALF_UP
    )
    if remaining_due <= ZERO_MONEY:
        raise inv_services.ConflictError("This sale is already fully paid.")

    amount = _quantize_money(amount_raw, "amount", allow_zero=False)
    if amount > remaining_due:
        raise ValidationError(
            {"amount": f"Payment amount ({amount:.2f}) exceeds remaining due ({remaining_due:.2f})."}
        )

    if tendered_raw is None or tendered_raw == "":
        tendered_amount = amount
    else:
        tendered_amount = _quantize_money(tendered_raw, "tendered_amount", allow_zero=False)

    if tendered_amount < amount:
        raise ValidationError(
            {"tendered_amount": f"Tendered amount ({tendered_amount:.2f}) cannot be less than amount ({amount:.2f})."}
        )

    if payment_method == POSPaymentMethod.CASH:
        change_given = (tendered_amount - amount).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        pay_status = POSPaymentStatus.CONFIRMED
    else:
        if tendered_amount != amount:
            raise ValidationError(
                {"tendered_amount": "External UPI/Card payments must have tendered_amount equal to amount (change must be 0.00)."}
            )
        change_given = ZERO_MONEY
        pay_status = POSPaymentStatus.CONFIRMED if confirmed_received else POSPaymentStatus.PENDING

    return amount, tendered_amount, change_given, pay_status


def create_draft_sale(shop_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    branch_id = uuid.UUID(str(validated_data["branch_id"]))
    raw_customer_id = validated_data.get("customer_id")
    customer_uuid = uuid.UUID(str(raw_customer_id)) if raw_customer_id else None
    customer_name = (validated_data.get("customer_name") or "").strip()
    customer_phone = (validated_data.get("customer_phone") or "").strip()
    notes = (validated_data.get("notes") or "").strip()
    _, canon_items = _canonicalize_pos_cart_items(validated_data.get("items"))
    canonical_payload = {
        "branch_id": str(branch_id),
        "customer_name": customer_name,
        "customer_phone": customer_phone,
        "notes": notes,
        "items": canon_items,
    }
    if customer_uuid is not None:
        canonical_payload["customer_id"] = str(customer_uuid)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS sales require an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch_id": "POS sales require an ACTIVE branch."})

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_DRAFT_CREATE, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        customer = (
            customer_services.resolve_shop_customer_for_pos(shop, customer_uuid, require_active=True)
            if customer_uuid is not None
            else None
        )
        final_customer_name = customer_name or (customer.full_name if customer else "")
        final_customer_phone = customer_phone or (customer.phone if customer else "")

        resolved_items, _, subtotal, serial_ids_by_variant = _validate_and_resolve_items(
            shop, validated_data.get("items"), branch=branch
        )
        if subtotal <= ZERO_MONEY:
            raise ValidationError({"items": "POS sale total must be greater than 0.00."})

        sale_number = _allocate_sale_number(shop)
        sale = POSSale.objects.create(
            shop=shop,
            branch=branch,
            sale_number=sale_number,
            status=POSSaleStatus.DRAFT,
            payment_status=SalePaymentStatus.UNPAID,
            currency=shop.currency,
            subtotal_amount=subtotal,
            discount_amount=ZERO_MONEY,
            tax_amount=ZERO_MONEY,
            total_amount=subtotal,
            confirmed_paid_amount=ZERO_MONEY,
            cash_change_given=ZERO_MONEY,
            tax_configured=False,
            customer=customer,
            customer_name=final_customer_name,
            customer_phone=final_customer_phone,
            notes=notes,
            cashier=actor,
        )

        created_items = []
        for item in resolved_items:
            si = POSSaleItem.objects.create(
                sale=sale,
                variant=item["variant"],
                product_code_snapshot=item["variant"].product.product_code,
                product_name_snapshot=item["variant"].product.name,
                sku_snapshot=item["variant"].sku,
                barcode_snapshot=item["variant"].internal_barcode or "",
                size_snapshot=item["variant"].size,
                color_snapshot=item["variant"].color,
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                line_total=item["line_total"],
            )
            for ser in item["serials"]:
                POSSaleItemSerial.objects.create(
                    shop=shop,
                    sale=sale,
                    sale_item=si,
                    serial_item=ser,
                    serial_number_snapshot=ser.serial_number,
                )
            created_items.append(si)

        if serial_ids_by_variant:
            inv_services.reserve_pos_draft_stock(
                shop_id=shop.id,
                branch_id=branch.id,
                sale_id=sale.id,
                sale_number=sale.sale_number,
                actor=actor,
                serial_ids_by_variant=serial_ids_by_variant,
            )

        created_items = list(
            sale.items.select_related("variant", "variant__product")
            .prefetch_related("serial_links")
            .order_by("sku_snapshot", "id")
        )

        payload_out = serialize_sale_dict(sale, items=created_items, payments=[])
        _record_pos_op(
            shop,
            POSOperationType.POS_DRAFT_CREATE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_SALE",
            reference_id=sale.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_201_CREATED


def update_draft_sale(shop_id, sale_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    has_items = "items" in validated_data and validated_data["items"] is not None

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)

        canonical_payload = {}
        if "customer_id" in validated_data:
            raw_cid = validated_data.get("customer_id")
            canonical_payload["customer_id"] = str(uuid.UUID(str(raw_cid))) if raw_cid else None
        if "customer_name" in validated_data:
            canonical_payload["customer_name"] = (validated_data["customer_name"] or "").strip()
        if "customer_phone" in validated_data:
            canonical_payload["customer_phone"] = (validated_data["customer_phone"] or "").strip()
        if "notes" in validated_data:
            canonical_payload["notes"] = (validated_data["notes"] or "").strip()

        resolved_items = None
        subtotal = None
        if has_items:
            _, canon_raw = _canonicalize_pos_cart_items(validated_data["items"])
            canonical_payload["items"] = canon_raw

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_DRAFT_UPDATE, sale.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"shop": "Draft sales can only be updated while the shop and branch are ACTIVE."})
        if sale.status != POSSaleStatus.DRAFT:
            raise inv_services.ConflictError(f"Cannot edit POS sale in '{sale.status}' status.")

        if has_items:
            if sale.payments.filter(status=POSPaymentStatus.CONFIRMED).exists():
                raise inv_services.ConflictError(
                    "Cannot modify cart items after a confirmed payment has been recorded on this sale."
                )
            existing_reserved = {}
            for link in (
                POSSaleItemSerial.objects.select_for_update()
                .filter(sale=sale)
                .select_related("sale_item")
                .order_by("id")
            ):
                existing_reserved.setdefault(str(link.sale_item.variant_id), []).append(
                    str(link.serial_item_id)
                )
            if existing_reserved:
                inv_services.release_pos_draft_stock(
                    shop_id=shop.id,
                    branch_id=branch.id,
                    sale_id=sale.id,
                    sale_number=sale.sale_number,
                    actor=actor,
                    serial_ids_by_variant=existing_reserved,
                    reason=f"Released prior serial allocation on draft edit {sale.sale_number}",
                )

            resolved_items, _, subtotal, serial_ids_by_variant = _validate_and_resolve_items(
                shop, validated_data["items"], branch=branch
            )
            POSSaleItem.objects.filter(sale=sale).delete()
            for item in resolved_items:
                si = POSSaleItem.objects.create(
                    sale=sale,
                    variant=item["variant"],
                    product_code_snapshot=item["variant"].product.product_code,
                    product_name_snapshot=item["variant"].product.name,
                    sku_snapshot=item["variant"].sku,
                    barcode_snapshot=item["variant"].internal_barcode or "",
                    size_snapshot=item["variant"].size,
                    color_snapshot=item["variant"].color,
                    quantity=item["quantity"],
                    unit_price=item["unit_price"],
                    line_total=item["line_total"],
                )
                for ser in item["serials"]:
                    POSSaleItemSerial.objects.create(
                        shop=shop,
                        sale=sale,
                        sale_item=si,
                        serial_item=ser,
                        serial_number_snapshot=ser.serial_number,
                    )
            if serial_ids_by_variant:
                inv_services.reserve_pos_draft_stock(
                    shop_id=shop.id,
                    branch_id=branch.id,
                    sale_id=sale.id,
                    sale_number=sale.sale_number,
                    actor=actor,
                    serial_ids_by_variant=serial_ids_by_variant,
                )
            sale.subtotal_amount = subtotal
            sale.discount_amount = ZERO_MONEY
            sale.tax_amount = ZERO_MONEY
            sale.total_amount = subtotal

        if "customer_id" in canonical_payload:
            cid = canonical_payload["customer_id"]
            if cid is None:
                sale.customer = None
            else:
                cust = customer_services.resolve_shop_customer_for_pos(shop, cid, require_active=True)
                sale.customer = cust
                if "customer_name" not in validated_data or not (validated_data.get("customer_name") or "").strip():
                    sale.customer_name = cust.full_name
                if "customer_phone" not in validated_data or not (validated_data.get("customer_phone") or "").strip():
                    sale.customer_phone = cust.phone

        if "customer_name" in validated_data and (
            (validated_data["customer_name"] or "").strip() or sale.customer_id is None
        ):
            sale.customer_name = (validated_data["customer_name"] or "").strip()
        if "customer_phone" in validated_data and (
            (validated_data["customer_phone"] or "").strip() or sale.customer_id is None
        ):
            sale.customer_phone = (validated_data["customer_phone"] or "").strip()
        if "notes" in validated_data:
            sale.notes = (validated_data["notes"] or "").strip()
        sale.save()
        _recompute_sale_payment_totals(sale)
        sale.refresh_from_db()

        payload_out = serialize_sale_dict(sale)
        _record_pos_op(
            shop,
            POSOperationType.POS_DRAFT_UPDATE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_SALE",
            reference_id=sale.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_200_OK


def cancel_draft_sale(shop_id, sale_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, data.get("idempotency_key"))
    reason = (data.get("reason") or "").strip()
    canonical_payload = {"reason": reason}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_DRAFT_CANCEL, sale.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS actions require an ACTIVE shop."})
        if sale.status == POSSaleStatus.COMPLETED:
            raise inv_services.ConflictError(
                "Completed POS sales cannot be cancelled; refunds/returns are out of scope for Phase 7B1."
            )
        if sale.status == POSSaleStatus.CANCELLED:
            raise inv_services.ConflictError("POS sale is already cancelled.")
        if sale.confirmed_paid_amount > ZERO_MONEY:
            raise inv_services.ConflictError(
                "Cannot cancel a draft sale with confirmed payments. Restore stock and complete the sale or reconcile externally."
            )

        existing_reserved = {}
        for link in (
            POSSaleItemSerial.objects.select_for_update()
            .filter(sale=sale)
            .select_related("sale_item")
            .order_by("id")
        ):
            existing_reserved.setdefault(str(link.sale_item.variant_id), []).append(
                str(link.serial_item_id)
            )
        if existing_reserved:
            inv_services.release_pos_draft_stock(
                shop_id=shop.id,
                branch_id=branch.id,
                sale_id=sale.id,
                sale_number=sale.sale_number,
                actor=actor,
                serial_ids_by_variant=existing_reserved,
                reason=reason or f"POS draft {sale.sale_number} cancelled",
            )

        POSPayment.objects.filter(sale=sale, status=POSPaymentStatus.PENDING).update(
            status=POSPaymentStatus.CANCELLED,
            updated_at=timezone.now(),
        )
        sale.status = POSSaleStatus.CANCELLED
        sale.cancellation_reason = reason
        sale.cancelled_by = actor
        sale.cancelled_at = timezone.now()
        sale.save(
            update_fields=[
                "status",
                "cancellation_reason",
                "cancelled_by",
                "cancelled_at",
                "updated_at",
            ]
        )
        payload_out = serialize_sale_dict(sale)
        _record_pos_op(
            shop,
            POSOperationType.POS_DRAFT_CANCEL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_SALE",
            reference_id=sale.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_200_OK


def record_payment(shop_id, sale_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    payment_method = (validated_data.get("payment_method") or "").strip().upper()
    confirmed_received = bool(validated_data.get("confirmed_received", False))
    external_reference = (validated_data.get("external_reference") or "").strip()
    confirmation_notes = (validated_data.get("confirmation_notes") or "").strip()

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)

        canonical_payload = {
            "payment_method": payment_method,
            "amount": inv_services.canonicalize_decimal(validated_data.get("amount")),
            "tendered_amount": inv_services.canonicalize_decimal(
                validated_data.get("tendered_amount")
                if validated_data.get("tendered_amount") is not None
                else validated_data.get("amount")
            ),
            "confirmed_received": confirmed_received,
            "external_reference": external_reference,
            "confirmation_notes": confirmation_notes,
        }
        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_PAYMENT_RECORD, sale.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"shop": "Recording POS payments requires an ACTIVE shop and branch."})
        if sale.status != POSSaleStatus.DRAFT:
            raise inv_services.ConflictError(f"Cannot record payment on POS sale in '{sale.status}' status.")

        amount, tendered_amount, change_given, pay_status = _validate_and_prepare_payment_attrs(
            sale,
            payment_method,
            validated_data.get("amount"),
            validated_data.get("tendered_amount"),
            confirmed_received,
        )

        now = timezone.now()
        payment = POSPayment.objects.create(
            shop=shop,
            sale=sale,
            payment_method=payment_method,
            status=pay_status,
            amount=amount,
            tendered_amount=tendered_amount,
            change_given=change_given,
            external_reference=external_reference,
            confirmation_notes=confirmation_notes,
            recorded_by=actor,
            confirmed_by=actor if pay_status == POSPaymentStatus.CONFIRMED else None,
            confirmed_at=now if pay_status == POSPaymentStatus.CONFIRMED else None,
        )

        _recompute_sale_payment_totals(sale)
        sale.refresh_from_db()
        sale_dict = serialize_sale_dict(sale)
        payload_out = {
            "payment": serialize_payment_dict(payment),
            "sale": sale_dict,
        }
        _record_pos_op(
            shop,
            POSOperationType.POS_PAYMENT_RECORD,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_PAYMENT",
            reference_id=payment.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_201_CREATED


def confirm_payment(shop_id, sale_id, payment_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, data.get("idempotency_key"))
    raw_ext_ref = (data.get("external_reference") or "").strip() if "external_reference" in data else ""
    raw_conf_notes = (data.get("confirmation_notes") or "").strip() if "confirmation_notes" in data else ""
    clear_ext_ref = bool(data.get("clear_external_reference", False))
    clear_conf_notes = bool(data.get("clear_confirmation_notes", False))
    if clear_ext_ref and raw_ext_ref:
        raise ValidationError({"external_reference": "Cannot provide external_reference together with clear_external_reference=true."})
    if clear_conf_notes and raw_conf_notes:
        raise ValidationError({"confirmation_notes": "Cannot provide confirmation_notes together with clear_confirmation_notes=true."})

    ext_ref_update = "" if clear_ext_ref else (raw_ext_ref or None)
    conf_notes_update = "" if clear_conf_notes else (raw_conf_notes or None)
    canonical_payload = {
        "payment_id": str(payment_id),
        "external_reference": ext_ref_update,
        "confirmation_notes": conf_notes_update,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)
        payment = POSPayment.objects.select_for_update().filter(
            shop=shop, sale=sale, pk=payment_id
        ).first()
        if not payment:
            raise NotFound("POS payment not found for this sale.")

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_PAYMENT_CONFIRM, payment.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"shop": "Confirming POS payments requires an ACTIVE shop and branch."})
        if sale.status != POSSaleStatus.DRAFT:
            raise inv_services.ConflictError(f"Cannot confirm payment when sale is in '{sale.status}' status.")
        if payment.status != POSPaymentStatus.PENDING:
            raise inv_services.ConflictError(f"Only PENDING payments can be confirmed (current: '{payment.status}').")

        if sale.confirmed_paid_amount + payment.amount > sale.total_amount:
            raise inv_services.ConflictError(
                "Confirming this payment would exceed the sale total amount."
            )

        payment.status = POSPaymentStatus.CONFIRMED
        payment.confirmed_by = actor
        payment.confirmed_at = timezone.now()
        if ext_ref_update is not None:
            payment.external_reference = ext_ref_update
        if conf_notes_update is not None:
            payment.confirmation_notes = conf_notes_update
        payment.save()

        _recompute_sale_payment_totals(sale)
        sale.refresh_from_db()
        payment.refresh_from_db()
        payload_out = {
            "payment": serialize_payment_dict(payment),
            "sale": serialize_sale_dict(sale),
        }
        _record_pos_op(
            shop,
            POSOperationType.POS_PAYMENT_CONFIRM,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_PAYMENT",
            reference_id=payment.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_200_OK


def fail_payment(shop_id, sale_id, payment_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, data.get("idempotency_key"))
    failure_reason = (data.get("failure_reason") or "").strip()
    canonical_payload = {
        "payment_id": str(payment_id),
        "failure_reason": failure_reason,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)
        payment = POSPayment.objects.select_for_update().filter(
            shop=shop, sale=sale, pk=payment_id
        ).first()
        if not payment:
            raise NotFound("POS payment not found for this sale.")

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_PAYMENT_FAIL, payment.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"shop": "Failing POS payments requires an ACTIVE shop and branch."})
        if sale.status != POSSaleStatus.DRAFT:
            raise inv_services.ConflictError(f"Cannot mark payment failed when sale is in '{sale.status}' status.")
        if payment.status != POSPaymentStatus.PENDING:
            raise inv_services.ConflictError(f"Only PENDING payments can be marked failed (current: '{payment.status}').")

        payment.status = POSPaymentStatus.FAILED
        payment.failure_reason = failure_reason
        payment.save(update_fields=["status", "failure_reason", "updated_at"])

        _recompute_sale_payment_totals(sale)
        sale.refresh_from_db()
        payment.refresh_from_db()
        payload_out = {
            "payment": serialize_payment_dict(payment),
            "sale": serialize_sale_dict(sale),
        }
        _record_pos_op(
            shop,
            POSOperationType.POS_PAYMENT_FAIL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_PAYMENT",
            reference_id=payment.id,
            reference_code=sale.sale_number,
        )
        return payload_out, status.HTTP_200_OK


def complete_sale(shop_id, sale_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(raw_header_key, data.get("idempotency_key"))
    canonical_payload = {"sale_id": str(sale_id)}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_id = _preread_sale_branch_id(shop, sale_id)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[branch_id]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        sale = POSSale.objects.select_for_update(of=("self",)).select_related(
            "shop", "branch", "cashier", "completed_by", "cancelled_by"
        ).get(shop=shop, pk=sale_id)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_SALE_COMPLETE, sale.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"shop": "Completing POS sales requires an ACTIVE shop and branch."})
        if sale.status != POSSaleStatus.DRAFT:
            raise inv_services.ConflictError(f"Only DRAFT POS sales can be completed (current: '{sale.status}').")

        sale_items = list(sale.items.select_related("variant", "variant__product").order_by("sku_snapshot", "id"))
        if not sale_items:
            raise ValidationError({"items": "Cannot complete a POS sale without line items."})

        _recompute_sale_payment_totals(sale)
        sale.refresh_from_db()
        if sale.confirmed_paid_amount != sale.total_amount:
            remaining = (sale.total_amount - sale.confirmed_paid_amount).quantize(
                MONEY_QUANTUM, rounding=ROUND_HALF_UP
            )
            raise ValidationError(
                {
                    "payment_status": (
                        f"Sale requires confirmed payment equal to total ({sale.total_amount:.2f}). "
                        f"Confirmed paid: {sale.confirmed_paid_amount:.2f}, remaining: {remaining:.2f}."
                    )
                }
            )

        deduction_items = [
            {"variant_id": str(item.variant_id), "quantity": item.quantity}
            for item in sale_items
        ]
        serial_ids_by_variant = {}
        for link in (
            POSSaleItemSerial.objects.select_for_update()
            .filter(sale=sale)
            .select_related("sale_item")
            .order_by("id")
        ):
            serial_ids_by_variant.setdefault(str(link.sale_item.variant_id), []).append(
                str(link.serial_item_id)
            )
        inv_key = f"pos-sale-complete:{sale.id}"
        try:
            with transaction.atomic():
                inv_payload, _ = inv_services.record_sale_deduction(
                    shop_id=shop.id,
                    branch_id=branch.id,
                    actor=actor,
                    validated_data={
                        "items": deduction_items,
                        "reference_code": sale.sale_number,
                        "reason": f"POS sale completion {sale.sale_number}",
                    },
                    raw_header_key=inv_key,
                    reference_type="POS_SALE",
                    reference_id=sale.id,
                    serial_ids_by_variant=serial_ids_by_variant or None,
                    from_reserved_for_pos=bool(serial_ids_by_variant),
                )
        except ValidationError as exc:
            # Savepoint rolled back all inventory writes; confirmed payments stay preserved & auditable.
            err_msg = _flatten_validation_error(exc)
            sale.reconciliation_required = True
            sale.reconciliation_reason = err_msg
            sale.save(update_fields=["reconciliation_required", "reconciliation_reason", "updated_at"])
            sale.refresh_from_db()
            recovery_payload = {
                "detail": err_msg,
                "code": "insufficient_stock_payment_preserved",
                "reconciliation_required": True,
                "sale": serialize_sale_dict(sale),
            }
            return recovery_payload, status.HTTP_409_CONFLICT

        POSPayment.objects.filter(sale=sale, status=POSPaymentStatus.PENDING).update(
            status=POSPaymentStatus.CANCELLED,
            updated_at=timezone.now(),
        )
        receipt_number = _allocate_receipt_number(shop)
        inv_op = InventoryOperation.objects.get(pk=inv_payload["operation_id"])
        now = timezone.now()
        sale.status = POSSaleStatus.COMPLETED
        sale.receipt_number = receipt_number
        sale.inventory_operation = inv_op
        sale.reconciliation_required = False
        sale.reconciliation_reason = ""
        sale.completed_by = actor
        sale.completed_at = now
        sale.save(
            update_fields=[
                "status",
                "receipt_number",
                "inventory_operation",
                "reconciliation_required",
                "reconciliation_reason",
                "completed_by",
                "completed_at",
                "updated_at",
            ]
        )
        sale.refresh_from_db()

        payload_out = {
            "sale": serialize_sale_dict(sale),
            "receipt": serialize_receipt_dict(sale),
        }
        _record_pos_op(
            shop,
            POSOperationType.POS_SALE_COMPLETE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_SALE",
            reference_id=sale.id,
            reference_code=sale.receipt_number,
        )
        return payload_out, status.HTTP_200_OK


def atomic_checkout(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))
    branch_uuid = uuid.UUID(str(branch_id))
    raw_customer_id = validated_data.get("customer_id")
    customer_uuid = uuid.UUID(str(raw_customer_id)) if raw_customer_id else None
    customer_name = (validated_data.get("customer_name") or "").strip()
    customer_phone = (validated_data.get("customer_phone") or "").strip()
    notes = (validated_data.get("notes") or "").strip()
    pay_input = validated_data.get("payment") or {}
    payment_method = (pay_input.get("payment_method") or "").strip().upper()
    confirmed_received = bool(pay_input.get("confirmed_received", False))
    external_reference = (pay_input.get("external_reference") or "").strip()
    confirmation_notes = (pay_input.get("confirmation_notes") or "").strip()

    raw_items_in = validated_data.get("items")
    _, canon_items = _canonicalize_pos_cart_items(raw_items_in)
    canon_client_amount = (
        inv_services.canonicalize_decimal(pay_input["amount"])
        if pay_input.get("amount") is not None
        else None
    )
    canon_client_tendered = (
        inv_services.canonicalize_decimal(pay_input["tendered_amount"])
        if pay_input.get("tendered_amount") is not None
        else None
    )
    canonical_payload = {
        "branch_id": str(branch_uuid),
        "customer_name": customer_name,
        "customer_phone": customer_phone,
        "notes": notes,
        "items": canon_items,
        "payment": {
            "payment_method": payment_method,
            "amount": canon_client_amount,
            "tendered_amount": canon_client_tendered,
            "confirmed_received": confirmed_received,
            "external_reference": external_reference,
            "confirmation_notes": confirmation_notes,
        },
    }
    if customer_uuid is not None:
        canonical_payload["customer_id"] = str(customer_uuid)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_uuid])
        branch = branch_map[branch_uuid]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS checkout requires an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch_id": "POS checkout requires an ACTIVE branch."})

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_CHECKOUT, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        customer = (
            customer_services.resolve_shop_customer_for_pos(shop, customer_uuid, require_active=True)
            if customer_uuid is not None
            else None
        )
        final_customer_name = customer_name or (customer.full_name if customer else "")
        final_customer_phone = customer_phone or (customer.phone if customer else "")

        resolved_items, _, subtotal, serial_ids_by_variant = _validate_and_resolve_items(
            shop, raw_items_in, branch=branch
        )
        if subtotal <= ZERO_MONEY:
            raise ValidationError({"items": "POS sale total must be greater than 0.00."})

        if payment_method in (POSPaymentMethod.EXTERNAL_UPI, POSPaymentMethod.EXTERNAL_CARD) and not confirmed_received:
            raise ValidationError(
                {
                    "payment": (
                        "Fast checkout requires explicit cashier confirmation (confirmed_received=true) for external UPI/Card payments. "
                        "Use draft sale + payment confirmation for pending external payments."
                    )
                }
            )

        amount_raw = pay_input.get("amount") if pay_input.get("amount") is not None else subtotal
        amount = _quantize_money(amount_raw, "payment.amount", allow_zero=False)
        if amount != subtotal:
            raise ValidationError(
                {"payment": f"Fast checkout payment amount ({amount:.2f}) must equal sale total ({subtotal:.2f})."}
            )

        tendered_raw = pay_input.get("tendered_amount") if pay_input.get("tendered_amount") is not None else amount
        tendered_amount = _quantize_money(tendered_raw, "payment.tendered_amount", allow_zero=False)
        if tendered_amount < amount:
            raise ValidationError(
                {"payment": f"Tendered amount ({tendered_amount:.2f}) cannot be less than total ({amount:.2f})."}
            )

        if payment_method == POSPaymentMethod.CASH:
            change_given = (tendered_amount - amount).quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)
        elif payment_method in (POSPaymentMethod.EXTERNAL_UPI, POSPaymentMethod.EXTERNAL_CARD):
            if tendered_amount != amount:
                raise ValidationError(
                    {"payment": "External UPI/Card payments must have tendered_amount equal to total_amount."}
                )
            change_given = ZERO_MONEY
        else:
            raise ValidationError({"payment": "Invalid POS payment method."})

        sale_number = _allocate_sale_number(shop)
        receipt_number = _allocate_receipt_number(shop)
        sale_uuid = uuid.uuid4()
        deduction_items = [
            {"variant_id": str(item["variant"].id), "quantity": item["quantity"]}
            for item in resolved_items
        ]
        inv_payload, _ = inv_services.record_sale_deduction(
            shop_id=shop.id,
            branch_id=branch.id,
            actor=actor,
            validated_data={
                "items": deduction_items,
                "reference_code": sale_number,
                "reason": f"POS fast checkout {sale_number}",
            },
            raw_header_key=f"pos-checkout:{sale_uuid}",
            reference_type="POS_SALE",
            reference_id=sale_uuid,
            serial_ids_by_variant=serial_ids_by_variant or None,
            from_reserved_for_pos=False,
        )
        inv_op = InventoryOperation.objects.get(pk=inv_payload["operation_id"])
        now = timezone.now()

        sale = POSSale.objects.create(
            id=sale_uuid,
            shop=shop,
            branch=branch,
            inventory_operation=inv_op,
            sale_number=sale_number,
            receipt_number=receipt_number,
            status=POSSaleStatus.COMPLETED,
            payment_status=SalePaymentStatus.PAID,
            currency=shop.currency,
            subtotal_amount=subtotal,
            discount_amount=ZERO_MONEY,
            tax_amount=ZERO_MONEY,
            total_amount=subtotal,
            confirmed_paid_amount=subtotal,
            cash_change_given=change_given,
            tax_configured=False,
            reconciliation_required=False,
            customer=customer,
            customer_name=final_customer_name,
            customer_phone=final_customer_phone,
            notes=notes,
            cashier=actor,
            completed_by=actor,
            completed_at=now,
        )

        for item in resolved_items:
            si = POSSaleItem.objects.create(
                sale=sale,
                variant=item["variant"],
                product_code_snapshot=item["variant"].product.product_code,
                product_name_snapshot=item["variant"].product.name,
                sku_snapshot=item["variant"].sku,
                barcode_snapshot=item["variant"].internal_barcode or "",
                size_snapshot=item["variant"].size,
                color_snapshot=item["variant"].color,
                quantity=item["quantity"],
                unit_price=item["unit_price"],
                line_total=item["line_total"],
            )
            for ser in item["serials"]:
                POSSaleItemSerial.objects.create(
                    shop=shop,
                    sale=sale,
                    sale_item=si,
                    serial_item=ser,
                    serial_number_snapshot=ser.serial_number,
                )
        created_items = list(
            sale.items.select_related("variant", "variant__product")
            .prefetch_related("serial_links")
            .order_by("sku_snapshot", "id")
        )

        payment = POSPayment.objects.create(
            shop=shop,
            sale=sale,
            payment_method=payment_method,
            status=POSPaymentStatus.CONFIRMED,
            amount=amount,
            tendered_amount=tendered_amount,
            change_given=change_given,
            external_reference=external_reference,
            confirmation_notes=confirmation_notes,
            recorded_by=actor,
            confirmed_by=actor,
            confirmed_at=now,
        )

        payload_out = {
            "sale": serialize_sale_dict(sale, items=created_items, payments=[payment]),
            "receipt": serialize_receipt_dict(sale),
        }
        _record_pos_op(
            shop,
            POSOperationType.POS_CHECKOUT,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_SALE",
            reference_id=sale.id,
            reference_code=sale.receipt_number,
        )
        return payload_out, status.HTTP_201_CREATED


def get_customer_pos_history(shop, customer, org_mem, shop_mem, branch_id=None) -> dict:
    """
    Return shop-scoped POS sales and returns history for a customer,
    strictly filtered to branches the caller is permitted to view.
    """
    permitted = get_permitted_branch_ids(shop, org_mem, shop_mem)
    sales_qs = POSSale.objects.filter(shop=shop, customer=customer).select_related("branch").order_by("-created_at", "-id")
    returns_qs = (
        POSReturn.objects.filter(shop=shop)
        .filter(Q(customer=customer) | Q(original_sale__customer=customer))
        .select_related("return_branch", "original_sale")
        .order_by("-created_at", "-id")
    )

    if permitted is not None:
        sales_qs = sales_qs.filter(branch_id__in=permitted)
        returns_qs = returns_qs.filter(return_branch_id__in=permitted)

    if branch_id is not None:
        branch = Branch.objects.filter(pk=branch_id, shop=shop).first()
        if branch is None:
            raise ValidationError({"branch_id": "Branch was not found in this shop."})
        effective_role, _ = get_effective_branch_role(org_mem, shop_mem, branch)
        if not effective_role:
            raise PermissionDenied("You do not have access to this branch's customer history.")
        sales_qs = sales_qs.filter(branch_id=branch.id)
        returns_qs = returns_qs.filter(return_branch_id=branch.id)

    sales_list = list(sales_qs)
    returns_list = list(returns_qs)

    completed_sales = [s for s in sales_list if s.status == POSSaleStatus.COMPLETED]
    completed_returns = [r for r in returns_list if r.status == POSReturnStatus.COMPLETED]
    total_spent = sum((s.total_amount for s in completed_sales), ZERO_MONEY).quantize(
        MONEY_QUANTUM, rounding=ROUND_HALF_UP
    )
    total_refunded = sum((r.settled_refund_amount for r in returns_list), ZERO_MONEY).quantize(
        MONEY_QUANTUM, rounding=ROUND_HALF_UP
    )

    return {
        "customer_id": str(customer.id),
        "customer_code": customer.customer_code,
        "full_name": customer.full_name,
        "status": customer.status,
        "currency": shop.currency,
        "summary": {
            "sales_count": len(sales_list),
            "completed_sales_count": len(completed_sales),
            "total_spent": f"{total_spent:.2f}",
            "returns_count": len(returns_list),
            "completed_returns_count": len(completed_returns),
            "settled_refund_total": f"{total_refunded:.2f}",
        },
        "sales": [
            {
                "id": str(s.id),
                "sale_number": s.sale_number,
                "receipt_number": s.receipt_number,
                "branch_id": str(s.branch_id),
                "branch_name": s.branch.name,
                "branch_code": s.branch.code,
                "status": s.status,
                "payment_status": s.payment_status,
                "currency": s.currency,
                "total_amount": f"{s.total_amount:.2f}",
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in sales_list
        ],
        "returns": [
            {
                "id": str(r.id),
                "return_number": r.return_number,
                "return_receipt_number": r.return_receipt_number,
                "original_sale_id": str(r.original_sale_id),
                "original_sale_number": r.original_sale.sale_number,
                "return_branch_id": str(r.return_branch_id),
                "return_branch_name": r.return_branch.name,
                "return_branch_code": r.return_branch.code,
                "status": r.status,
                "refund_status": r.refund_status,
                "currency": r.currency,
                "return_subtotal_amount": f"{r.return_subtotal_amount:.2f}",
                "settled_refund_amount": f"{r.settled_refund_amount:.2f}",
                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in returns_list
        ],
    }
