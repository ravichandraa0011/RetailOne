from datetime import timedelta
from decimal import Decimal
import uuid

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.catalog import services as catalog_services
from apps.catalog.models import ItemSerialNumber, ProductStatus, SerialStatus
from apps.customers import services as customer_services
from apps.inventory import services as inv_services
from apps.shops.models import BranchStatus, ShopStatus

from .models import (
    POSOperation,
    POSOperationType,
    POSPayment,
    POSPaymentMethod,
    POSPaymentStatus,
    POSRefund,
    POSRefundStatus,
    POSReturn,
    POSReturnCondition,
    POSReturnDetailCondition,
    POSReturnDisposition,
    POSReturnInspectionLog,
    POSReturnItem,
    POSReturnItemInspectionDetail,
    POSReturnItemSerial,
    POSReturnRefundStatus,
    POSReturnStatus,
    POSSale,
    POSSaleItem,
    POSSaleItemSerial,
    POSSaleStatus,
    SalePaymentStatus,
)
from .services import (
    MONEY_QUANTUM,
    TAX_DISCLAIMER_TEXT,
    ZERO_MONEY,
    _check_pos_idempotency,
    _flatten_validation_error,
    _lock_shop_pos_counter,
    _quantize_money,
    _record_pos_op,
    _resolve_optional_idempotency_key,
)


RETURN_WINDOW_DAYS = 10

VALID_CONDITION_DISPOSITIONS = {
    POSReturnDetailCondition.NEW_UNWORN_TAGGED: {
        POSReturnDisposition.RESTOCK_SELLABLE,
        POSReturnDisposition.QUARANTINE_REVIEW,
    },
    POSReturnDetailCondition.OPENED_SELLABLE: {
        POSReturnDisposition.RESTOCK_SELLABLE,
        POSReturnDisposition.QUARANTINE_REVIEW,
    },
    POSReturnDetailCondition.DEFECTIVE: {
        POSReturnDisposition.QUARANTINE_REVIEW,
        POSReturnDisposition.DAMAGED_UNSELLABLE,
        POSReturnDisposition.RETURN_TO_SUPPLIER,
        POSReturnDisposition.DISPOSE_WRITEOFF,
    },
    POSReturnDetailCondition.CUSTOMER_DAMAGED: {
        POSReturnDisposition.QUARANTINE_REVIEW,
        POSReturnDisposition.DAMAGED_UNSELLABLE,
        POSReturnDisposition.DISPOSE_WRITEOFF,
    },
    POSReturnDetailCondition.USED_UNTAGGED: {
        POSReturnDisposition.QUARANTINE_REVIEW,
        POSReturnDisposition.DAMAGED_UNSELLABLE,
        POSReturnDisposition.DISPOSE_WRITEOFF,
    },
}

MANAGER_ONLY_CONDITIONS = {
    POSReturnDetailCondition.CUSTOMER_DAMAGED,
    POSReturnDetailCondition.USED_UNTAGGED,
}

MANAGER_ONLY_DISPOSITIONS = {
    POSReturnDisposition.DAMAGED_UNSELLABLE,
    POSReturnDisposition.RETURN_TO_SUPPLIER,
    POSReturnDisposition.DISPOSE_WRITEOFF,
}

DISPOSITION_REASON_REQUIRED = {
    POSReturnDisposition.QUARANTINE_REVIEW,
    POSReturnDisposition.DAMAGED_UNSELLABLE,
    POSReturnDisposition.RETURN_TO_SUPPLIER,
    POSReturnDisposition.DISPOSE_WRITEOFF,
}

ACTIVE_REFUND_STATUSES = {
    POSRefundStatus.REQUESTED,
    POSRefundStatus.APPROVED,
    POSRefundStatus.RECORDED_MANUAL,
    POSRefundStatus.CONFIRMED_EXTERNAL,
}


def _allocate_return_number(shop) -> str:
    counter = _lock_shop_pos_counter(shop)
    seq = counter.next_return_seq
    counter.next_return_seq = seq + 1
    counter.save(update_fields=["next_return_seq", "updated_at"])
    return f"RET-{seq:05d}"


def _allocate_return_receipt_number(shop) -> str:
    counter = _lock_shop_pos_counter(shop)
    seq = counter.next_return_receipt_seq
    counter.next_return_receipt_seq = seq + 1
    counter.save(update_fields=["next_return_receipt_seq", "updated_at"])
    return f"RRC-{seq:05d}"


def _get_sale_reserved_qty_map(sale_id, exclude_return_id=None) -> dict:
    qs = POSReturnItem.objects.filter(
        pos_return__original_sale_id=sale_id,
    ).exclude(pos_return__status=POSReturnStatus.CANCELLED)
    if exclude_return_id is not None:
        qs = qs.exclude(pos_return_id=exclude_return_id)
    reserved = {}
    for row in qs.values("sale_item_id", "returned_quantity"):
        sid = row["sale_item_id"]
        reserved[sid] = reserved.get(sid, 0) + row["returned_quantity"]
    return reserved


def _get_sale_reserved_serial_ids(sale_id, exclude_return_id=None) -> set:
    qs = POSReturnItemSerial.objects.filter(
        pos_return__original_sale_id=sale_id,
    ).exclude(pos_return__status=POSReturnStatus.CANCELLED)
    if exclude_return_id is not None:
        qs = qs.exclude(pos_return_id=exclude_return_id)
    return set(qs.values_list("sale_item_serial_id", flat=True))


def _get_payment_refund_exposure_map(sale_id, exclude_refund_id=None) -> dict:
    qs = POSRefund.objects.filter(
        original_payment__sale_id=sale_id,
        status__in=ACTIVE_REFUND_STATUSES,
    )
    if exclude_refund_id is not None:
        qs = qs.exclude(pk=exclude_refund_id)
    exposure = {}
    for row in qs.values("original_payment_id", "amount"):
        pid = row["original_payment_id"]
        exposure[pid] = exposure.get(pid, ZERO_MONEY) + row["amount"]
    return exposure


def _recompute_return_refund_state(pos_return: POSReturn):
    refunds = list(pos_return.refunds.order_by("created_at", "id"))
    recorded_amount = ZERO_MONEY
    settled_amount = ZERO_MONEY
    awaiting_external = False
    has_active_request_or_approved = False
    has_failed = False

    for refund in refunds:
        if refund.status in (POSRefundStatus.RECORDED_MANUAL, POSRefundStatus.CONFIRMED_EXTERNAL):
            recorded_amount += refund.amount
            if (
                refund.status == POSRefundStatus.CONFIRMED_EXTERNAL
                or refund.refund_method == POSPaymentMethod.CASH
            ):
                settled_amount += refund.amount
            else:
                awaiting_external = True
        elif refund.status in (POSRefundStatus.REQUESTED, POSRefundStatus.APPROVED):
            has_active_request_or_approved = True
        elif refund.status == POSRefundStatus.FAILED:
            has_failed = True

    approved = pos_return.approved_refund_amount
    if (
        approved > ZERO_MONEY
        and settled_amount == approved
        and not awaiting_external
        and not has_active_request_or_approved
    ):
        refund_status = POSReturnRefundStatus.SETTLED
    elif recorded_amount == approved and approved > ZERO_MONEY and awaiting_external and not has_active_request_or_approved:
        refund_status = POSReturnRefundStatus.AWAITING_EXTERNAL_CONFIRMATION
    elif settled_amount > ZERO_MONEY:
        refund_status = POSReturnRefundStatus.PARTIALLY_SETTLED
    elif recorded_amount > ZERO_MONEY:
        refund_status = POSReturnRefundStatus.PARTIALLY_RECORDED
    elif has_active_request_or_approved:
        refund_status = POSReturnRefundStatus.PENDING
    elif has_failed:
        refund_status = POSReturnRefundStatus.FAILED
    else:
        refund_status = POSReturnRefundStatus.UNREFUNDED

    pos_return.recorded_refund_amount = recorded_amount.quantize(MONEY_QUANTUM)
    pos_return.settled_refund_amount = settled_amount.quantize(MONEY_QUANTUM)
    pos_return.refund_status = refund_status
    pos_return.save(
        update_fields=["recorded_refund_amount", "settled_refund_amount", "refund_status", "updated_at"]
    )


def serialize_inspection_detail_dict(detail: POSReturnItemInspectionDetail) -> dict:
    return {
        "id": str(detail.id),
        "condition": detail.condition,
        "disposition": detail.disposition,
        "quantity": detail.quantity,
        "reason_code": detail.reason_code,
        "notes": detail.notes,
    }


def serialize_inspection_log_dict(log: POSReturnInspectionLog) -> dict:
    return {
        "id": str(log.id),
        "return_item_id": str(log.return_item_id),
        "sku_snapshot": log.return_item.sku_snapshot,
        "inspection_round": log.inspection_round,
        "summary_condition": log.summary_condition,
        "qty_restock_sellable": log.qty_restock_sellable,
        "qty_quarantine": log.qty_quarantine,
        "qty_damaged": log.qty_damaged,
        "qty_return_to_supplier": log.qty_return_to_supplier,
        "qty_dispose": log.qty_dispose,
        "details_snapshot": log.details_snapshot,
        "inspected_by_id": str(log.inspected_by_id),
        "inspected_by_email": log.inspected_by.email,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }


def serialize_return_item_dict(item: POSReturnItem) -> dict:
    details = list(item.inspection_details.order_by("condition", "disposition", "id"))
    serial_links = list(item.serial_links.all())
    return {
        "id": str(item.id),
        "sale_item_id": str(item.sale_item_id),
        "variant_id": str(item.variant_id),
        "product_id": str(item.variant.product_id),
        "track_serial_numbers": item.variant.product.track_serial_numbers,
        "product_code_snapshot": item.product_code_snapshot,
        "product_name_snapshot": item.product_name_snapshot,
        "sku_snapshot": item.sku_snapshot,
        "barcode_snapshot": item.barcode_snapshot,
        "size_snapshot": item.size_snapshot,
        "color_snapshot": item.color_snapshot,
        "original_unit_price": f"{item.original_unit_price:.2f}",
        "returned_quantity": item.returned_quantity,
        "is_inspected": item.is_inspected,
        "inspection_condition": item.inspection_condition,
        "qty_restock_sellable": item.qty_restock_sellable,
        "qty_quarantine": item.qty_quarantine,
        "qty_damaged": item.qty_damaged,
        "qty_return_to_supplier": item.qty_return_to_supplier,
        "qty_dispose": item.qty_dispose,
        "refund_line_amount": f"{item.refund_line_amount:.2f}",
        "inspection_details": [serialize_inspection_detail_dict(d) for d in details],
        "serial_numbers": [link.serial_number_snapshot for link in serial_links],
        "serials": [
            {
                "id": str(link.id),
                "serial_id": str(link.serial_item_id),
                "sale_item_serial_id": str(link.sale_item_serial_id),
                "serial_number": link.serial_number_snapshot,
                "condition": link.condition,
                "disposition": link.disposition,
            }
            for link in serial_links
        ],
    }


def serialize_refund_dict(refund: POSRefund) -> dict:
    return {
        "id": str(refund.id),
        "shop_id": str(refund.shop_id),
        "pos_return_id": str(refund.pos_return_id),
        "original_payment_id": str(refund.original_payment_id),
        "original_payment_method": refund.original_payment.payment_method,
        "refund_method": refund.refund_method,
        "status": refund.status,
        "amount": f"{refund.amount:.2f}",
        "method_override_reason": refund.method_override_reason,
        "external_reference": refund.external_reference,
        "payout_notes": refund.payout_notes,
        "failure_reason": refund.failure_reason,
        "requested_by_id": str(refund.requested_by_id),
        "requested_by_email": refund.requested_by.email,
        "approved_by_id": str(refund.approved_by_id) if refund.approved_by_id else None,
        "approved_by_email": refund.approved_by.email if refund.approved_by else None,
        "recorded_by_id": str(refund.recorded_by_id) if refund.recorded_by_id else None,
        "recorded_by_email": refund.recorded_by.email if refund.recorded_by else None,
        "confirmed_by_id": str(refund.confirmed_by_id) if refund.confirmed_by_id else None,
        "confirmed_by_email": refund.confirmed_by.email if refund.confirmed_by else None,
        "approved_at": refund.approved_at.isoformat() if refund.approved_at else None,
        "recorded_at": refund.recorded_at.isoformat() if refund.recorded_at else None,
        "confirmed_at": refund.confirmed_at.isoformat() if refund.confirmed_at else None,
        "created_at": refund.created_at.isoformat() if refund.created_at else None,
        "updated_at": refund.updated_at.isoformat() if refund.updated_at else None,
    }


def serialize_return_dict(pos_return: POSReturn, include_logs=True) -> dict:
    items = list(
        pos_return.items.select_related("variant", "variant__product")
        .prefetch_related("inspection_details", "serial_links")
        .order_by("sku_snapshot", "id")
    )
    refunds = list(
        pos_return.refunds.select_related(
            "original_payment",
            "requested_by",
            "approved_by",
            "recorded_by",
            "confirmed_by",
        ).order_by("created_at", "id")
    )
    logs = (
        list(
            pos_return.inspection_logs.select_related("return_item", "inspected_by").order_by(
                "created_at", "id"
            )
        )
        if include_logs
        else []
    )
    return {
        "id": str(pos_return.id),
        "shop_id": str(pos_return.shop_id),
        "original_sale_id": str(pos_return.original_sale_id),
        "original_sale_number": pos_return.original_sale.sale_number,
        "original_receipt_number": pos_return.original_sale.receipt_number,
        "sale_branch_id": str(pos_return.sale_branch_id),
        "sale_branch_name": pos_return.sale_branch.name,
        "sale_branch_code": pos_return.sale_branch.code,
        "return_branch_id": str(pos_return.return_branch_id),
        "return_branch_name": pos_return.return_branch.name,
        "return_branch_code": pos_return.return_branch.code,
        "inventory_operation_id": str(pos_return.inventory_operation_id)
        if pos_return.inventory_operation_id
        else None,
        "return_number": pos_return.return_number,
        "return_receipt_number": pos_return.return_receipt_number,
        "status": pos_return.status,
        "refund_status": pos_return.refund_status,
        "currency": pos_return.currency,
        "return_subtotal_amount": f"{pos_return.return_subtotal_amount:.2f}",
        "approved_refund_amount": f"{pos_return.approved_refund_amount:.2f}",
        "recorded_refund_amount": f"{pos_return.recorded_refund_amount:.2f}",
        "settled_refund_amount": f"{pos_return.settled_refund_amount:.2f}",
        "tax_amount": f"{pos_return.tax_amount:.2f}",
        "tax_configured": pos_return.tax_configured,
        "tax_disclaimer": TAX_DISCLAIMER_TEXT,
        "restock_total_quantity": pos_return.restock_total_quantity,
        "window_override_used": pos_return.window_override_used,
        "window_override_reason": pos_return.window_override_reason,
        "reconciliation_required": pos_return.reconciliation_required,
        "reconciliation_reason": pos_return.reconciliation_reason,
        "customer_id": str(pos_return.customer_id) if pos_return.customer_id else None,
        "customer_code": pos_return.customer.customer_code if pos_return.customer_id else "",
        "customer_name": pos_return.customer_name,
        "customer_phone": pos_return.customer_phone,
        "return_reason": pos_return.return_reason,
        "notes": pos_return.notes,
        "cancellation_reason": pos_return.cancellation_reason,
        "created_by_id": str(pos_return.created_by_id),
        "created_by_email": pos_return.created_by.email,
        "inspected_by_id": str(pos_return.inspected_by_id) if pos_return.inspected_by_id else None,
        "inspected_by_email": pos_return.inspected_by.email if pos_return.inspected_by else None,
        "approved_by_id": str(pos_return.approved_by_id) if pos_return.approved_by_id else None,
        "approved_by_email": pos_return.approved_by.email if pos_return.approved_by else None,
        "completed_by_id": str(pos_return.completed_by_id) if pos_return.completed_by_id else None,
        "completed_by_email": pos_return.completed_by.email if pos_return.completed_by else None,
        "cancelled_by_id": str(pos_return.cancelled_by_id) if pos_return.cancelled_by_id else None,
        "cancelled_by_email": pos_return.cancelled_by.email if pos_return.cancelled_by else None,
        "inspected_at": pos_return.inspected_at.isoformat() if pos_return.inspected_at else None,
        "approved_at": pos_return.approved_at.isoformat() if pos_return.approved_at else None,
        "completed_at": pos_return.completed_at.isoformat() if pos_return.completed_at else None,
        "cancelled_at": pos_return.cancelled_at.isoformat() if pos_return.cancelled_at else None,
        "created_at": pos_return.created_at.isoformat() if pos_return.created_at else None,
        "updated_at": pos_return.updated_at.isoformat() if pos_return.updated_at else None,
        "items": [serialize_return_item_dict(item) for item in items],
        "refunds": [serialize_refund_dict(refund) for refund in refunds],
        "inspection_logs": [serialize_inspection_log_dict(log) for log in logs],
    }


def serialize_return_receipt_dict(pos_return: POSReturn) -> dict:
    item_list = list(
        pos_return.items.select_related("variant", "variant__product")
        .prefetch_related("inspection_details", "serial_links")
        .order_by("sku_snapshot", "id")
    )
    refund_list = list(
        pos_return.refunds.select_related(
            "original_payment",
            "requested_by",
            "approved_by",
            "recorded_by",
            "confirmed_by",
        )
        .filter(status__in=[POSRefundStatus.RECORDED_MANUAL, POSRefundStatus.CONFIRMED_EXTERNAL])
        .order_by("created_at", "id")
    )
    shop = pos_return.shop
    branch = pos_return.return_branch
    return {
        "document_title": "Sales Return Receipt",
        "return_id": str(pos_return.id),
        "return_number": pos_return.return_number,
        "return_receipt_number": pos_return.return_receipt_number,
        "original_sale_id": str(pos_return.original_sale_id),
        "original_sale_number": pos_return.original_sale.sale_number,
        "original_receipt_number": pos_return.original_sale.receipt_number,
        "status": pos_return.status,
        "refund_status": pos_return.refund_status,
        "issued_at": pos_return.completed_at.isoformat() if pos_return.completed_at else None,
        "currency": pos_return.currency,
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
        "created_by_email": pos_return.created_by.email,
        "approved_by_email": pos_return.approved_by.email if pos_return.approved_by else None,
        "completed_by_email": pos_return.completed_by.email if pos_return.completed_by else None,
        "customer_id": str(pos_return.customer_id) if pos_return.customer_id else None,
        "customer_code": pos_return.customer.customer_code if pos_return.customer_id else "",
        "customer_name": pos_return.customer_name,
        "customer_phone": pos_return.customer_phone,
        "return_reason": pos_return.return_reason,
        "window_override_used": pos_return.window_override_used,
        "window_override_reason": pos_return.window_override_reason,
        "return_subtotal_amount": f"{pos_return.return_subtotal_amount:.2f}",
        "approved_refund_amount": f"{pos_return.approved_refund_amount:.2f}",
        "recorded_refund_amount": f"{pos_return.recorded_refund_amount:.2f}",
        "settled_refund_amount": f"{pos_return.settled_refund_amount:.2f}",
        "tax_amount": f"{pos_return.tax_amount:.2f}",
        "restock_total_quantity": pos_return.restock_total_quantity,
        "items": [serialize_return_item_dict(item) for item in item_list],
        "refunds": [serialize_refund_dict(refund) for refund in refund_list],
    }


def _validate_and_normalize_return_items(raw_items):
    if not raw_items or not isinstance(raw_items, list):
        raise ValidationError({"items": "At least one return item is required."})
    seen = set()
    seen_sids_global = set()
    seen_snums_global = set()
    normalized = []
    for row in raw_items:
        sid = str(row["sale_item_id"])
        qty = row["quantity"]
        if sid in seen:
            raise ValidationError({"items": "Duplicate sale_item_id values are not allowed in a single return."})
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            raise ValidationError({"items": "Each returned quantity must be a positive integer."})
        raw_sids = row.get("serial_ids")
        raw_snums = row.get("serial_numbers")
        if raw_sids and raw_snums:
            raise ValidationError({"items": "Provide either serial_ids or serial_numbers per item, not both."})
        clean_sids = (
            inv_services._normalize_serial_id_inputs(
                raw_sids, seen_global=seen_sids_global, field_name="serial_ids"
            )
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
        seen.add(sid)
        entry = {"sale_item_id": sid, "quantity": qty}
        if clean_sids is not None:
            entry["serial_ids"] = sorted(clean_sids)
        if clean_snums is not None:
            entry["serial_numbers"] = sorted(clean_snums)
        normalized.append(entry)
    normalized.sort(key=lambda r: r["sale_item_id"])
    return normalized


def _validate_and_normalize_inspection_items(raw_items):
    if not raw_items or not isinstance(raw_items, list):
        raise ValidationError({"items": "Inspection details must be provided for all return items."})
    seen_items = set()
    normalized = []
    requires_manager = False
    for row in raw_items:
        rid = str(row["return_item_id"])
        if rid in seen_items:
            raise ValidationError({"items": "Duplicate return_item_id values are not allowed."})
        seen_items.add(rid)

        raw_details = row.get("details")
        raw_serial_disps = row.get("serial_dispositions")
        if not raw_details and not raw_serial_disps:
            raise ValidationError(
                {"items": "Each inspected item must include inspection details or per-serial dispositions."}
            )

        norm_serial_disps = None
        synthesized_counts = {}
        synthesized_meta = {}
        if raw_serial_disps:
            norm_serial_disps = []
            seen_ser_keys = set()
            for sd in raw_serial_disps:
                sd_sid = str(uuid.UUID(str(sd["serial_id"]))) if sd.get("serial_id") else None
                sd_snum = (
                    catalog_services.normalize_and_validate_serial_code(sd["serial_number"])
                    if sd.get("serial_number")
                    else None
                )
                if not sd_sid and not sd_snum:
                    raise ValidationError(
                        {"items": "Each serial_dispositions entry must specify serial_id or serial_number."}
                    )
                if sd_sid and sd_snum:
                    raise ValidationError(
                        {"items": "Specify either serial_id or serial_number per serial_dispositions entry."}
                    )
                ser_key = f"id:{sd_sid}" if sd_sid else f"sn:{sd_snum}"
                if ser_key in seen_ser_keys:
                    raise ValidationError({"items": "Duplicate serial reference in serial_dispositions."})
                seen_ser_keys.add(ser_key)

                condition = sd["condition"]
                disposition = sd["disposition"]
                reason_code = (sd.get("reason_code") or "").strip()
                notes = (sd.get("notes") or "").strip()
                if condition not in VALID_CONDITION_DISPOSITIONS:
                    raise ValidationError({"items": f"Unsupported inspection condition '{condition}'."})
                if disposition not in VALID_CONDITION_DISPOSITIONS[condition]:
                    raise ValidationError(
                        {"items": f"Disposition '{disposition}' is not permitted for item condition '{condition}'."}
                    )
                if disposition in DISPOSITION_REASON_REQUIRED and not reason_code:
                    raise ValidationError(
                        {
                            "items": (
                                f"A reason_code is required for disposition '{disposition}' on condition '{condition}'."
                            )
                        }
                    )
                if condition in MANAGER_ONLY_CONDITIONS or disposition in MANAGER_ONLY_DISPOSITIONS:
                    requires_manager = True

                pair = (condition, disposition)
                synthesized_counts[pair] = synthesized_counts.get(pair, 0) + 1
                if pair not in synthesized_meta:
                    synthesized_meta[pair] = (reason_code, notes)
                entry_sd = {
                    "condition": condition,
                    "disposition": disposition,
                    "reason_code": reason_code,
                    "notes": notes,
                }
                if sd_sid:
                    entry_sd["serial_id"] = sd_sid
                if sd_snum:
                    entry_sd["serial_number"] = sd_snum
                norm_serial_disps.append(entry_sd)
            norm_serial_disps.sort(key=lambda x: x.get("serial_id") or x.get("serial_number") or "")

        norm_details = []
        if raw_details:
            seen_pairs = set()
            for d in raw_details:
                condition = d["condition"]
                disposition = d["disposition"]
                qty = d["quantity"]
                reason_code = (d.get("reason_code") or "").strip()
                notes = (d.get("notes") or "").strip()

                if condition not in VALID_CONDITION_DISPOSITIONS:
                    raise ValidationError({"items": f"Unsupported inspection condition '{condition}'."})
                if disposition not in VALID_CONDITION_DISPOSITIONS[condition]:
                    raise ValidationError(
                        {
                            "items": (
                                f"Disposition '{disposition}' is not permitted for item condition '{condition}'."
                            )
                        }
                    )
                if (condition, disposition) in seen_pairs:
                    raise ValidationError(
                        {"items": "Duplicate (condition, disposition) pairs on the same return item are not allowed."}
                    )
                if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
                    raise ValidationError({"items": "Detail quantity must be a positive integer."})
                if disposition in DISPOSITION_REASON_REQUIRED and not reason_code:
                    raise ValidationError(
                        {
                            "items": (
                                f"A reason_code is required for disposition '{disposition}' on condition '{condition}'."
                            )
                        }
                    )
                if condition in MANAGER_ONLY_CONDITIONS or disposition in MANAGER_ONLY_DISPOSITIONS:
                    requires_manager = True

                seen_pairs.add((condition, disposition))
                norm_details.append(
                    {
                        "condition": condition,
                        "disposition": disposition,
                        "quantity": qty,
                        "reason_code": reason_code,
                        "notes": notes,
                    }
                )
            if norm_serial_disps is not None:
                detail_counts = {(d["condition"], d["disposition"]): d["quantity"] for d in norm_details}
                if detail_counts != synthesized_counts:
                    raise ValidationError(
                        {"items": "serial_dispositions counts by (condition, disposition) must match details."}
                    )
        else:
            for (cond, disp), qty in synthesized_counts.items():
                rc, nt = synthesized_meta[(cond, disp)]
                norm_details.append(
                    {
                        "condition": cond,
                        "disposition": disp,
                        "quantity": qty,
                        "reason_code": rc,
                        "notes": nt,
                    }
                )

        norm_details.sort(key=lambda d: (d["condition"], d["disposition"]))
        item_norm = {"return_item_id": rid, "details": norm_details}
        if norm_serial_disps is not None:
            item_norm["serial_dispositions"] = norm_serial_disps
        normalized.append(item_norm)
    normalized.sort(key=lambda r: r["return_item_id"])
    return normalized, requires_manager


def _resolve_pos_return_line_serials_locked(
    *,
    sale: POSSale,
    sale_item: POSSaleItem,
    quantity: int,
    raw_serial_ids,
    raw_serial_numbers,
    reserved_sale_item_serial_ids: set,
    seen_global_sale_item_serial_ids: set,
) -> list[POSSaleItemSerial]:
    is_serial_tracked = bool(
        sale_item.variant.product.track_serial_numbers
        or sale_item.serial_links.exists()
    )
    if not is_serial_tracked:
        if raw_serial_ids or raw_serial_numbers:
            raise ValidationError(
                {"items": f"Product '{sale_item.product_name_snapshot}' does not track serial numbers."}
            )
        return []

    provided = raw_serial_ids if raw_serial_ids is not None else raw_serial_numbers
    if not provided or len(provided) != quantity:
        raise ValidationError(
            {
                "items": (
                    f"Serial-tracked SKU '{sale_item.sku_snapshot}' requires {quantity} exact sold serial(s) for return."
                )
            }
        )

    sale_serial_links = list(
        POSSaleItemSerial.objects.select_for_update(of=("self",))
        .filter(sale=sale, sale_item=sale_item)
        .order_by("serial_number_snapshot", "id")
    )
    serial_objs = {
        s.id: s
        for s in ItemSerialNumber.objects.select_for_update()
        .filter(pk__in=[lnk.serial_item_id for lnk in sale_serial_links])
        .order_by("id")
    }
    by_sid = {str(lnk.serial_item_id): lnk for lnk in sale_serial_links}
    by_snum = {lnk.serial_number_snapshot.upper(): lnk for lnk in sale_serial_links}

    matched = []
    if raw_serial_ids is not None:
        for req_id in raw_serial_ids:
            lnk = by_sid.get(str(req_id))
            if lnk is None:
                raise ValidationError(
                    {"items": f"Serial ID '{req_id}' was not sold on line '{sale_item.sku_snapshot}'."}
                )
            matched.append(lnk)
    else:
        for req_sn in raw_serial_numbers:
            norm_sn = catalog_services.normalize_and_validate_serial_code(req_sn)
            lnk = by_snum.get(norm_sn.upper())
            if lnk is None:
                raise ValidationError(
                    {"items": f"Serial '{norm_sn}' was not sold on line '{sale_item.sku_snapshot}'."}
                )
            matched.append(lnk)

    for lnk in matched:
        if lnk.id in reserved_sale_item_serial_ids or lnk.id in seen_global_sale_item_serial_ids:
            raise ValidationError(
                {"items": f"Serial '{lnk.serial_number_snapshot}' is already included in an active return."}
            )
        ser = serial_objs.get(lnk.serial_item_id)
        if ser is None or ser.status != SerialStatus.SOLD:
            raise ValidationError(
                {
                    "items": (
                        f"Serial '{lnk.serial_number_snapshot}' has status '{ser.status if ser else 'UNKNOWN'}' "
                        "and cannot be returned."
                    )
                }
            )
        seen_global_sale_item_serial_ids.add(lnk.id)
    return matched


def get_sale_return_eligibility(shop, branch, sale: POSSale) -> dict:
    if sale.shop_id != shop.id:
        raise ValidationError({"sale": "Sale does not belong to this shop."})
    if sale.status != POSSaleStatus.COMPLETED or sale.payment_status != SalePaymentStatus.PAID:
        raise ValidationError({"sale": "Only COMPLETED and PAID sales are eligible for returns."})

    now = timezone.now()
    eligible_until = sale.completed_at + timedelta(days=RETURN_WINDOW_DAYS) if sale.completed_at else None
    is_within_window = bool(sale.completed_at and now <= eligible_until)
    same_branch_eligible = sale.branch_id == branch.id

    reserved_qty_map = _get_sale_reserved_qty_map(sale.id)
    reserved_serial_ids = _get_sale_reserved_serial_ids(sale.id)
    payment_exposure_map = _get_payment_refund_exposure_map(sale.id)

    item_rows = []
    total_remaining_qty = 0
    for si in (
        sale.items.select_related("variant", "variant__product")
        .prefetch_related("serial_links__serial_item")
        .order_by("sku_snapshot", "id")
    ):
        reserved = reserved_qty_map.get(si.id, 0)
        remaining = max(0, si.quantity - reserved)
        total_remaining_qty += remaining
        sku_restock_eligible = bool(si.variant.is_active and si.variant.product.status == ProductStatus.ACTIVE)
        sold_serials = [
            {
                "sale_item_serial_id": str(lnk.id),
                "serial_id": str(lnk.serial_item_id),
                "serial_number": lnk.serial_number_snapshot,
                "status": lnk.serial_item.status,
                "is_returned_or_in_return": bool(
                    lnk.id in reserved_serial_ids or lnk.serial_item.status != SerialStatus.SOLD
                ),
            }
            for lnk in si.serial_links.all()
        ]
        item_rows.append(
            {
                "sale_item_id": str(si.id),
                "variant_id": str(si.variant_id),
                "track_serial_numbers": bool(
                    si.variant.product.track_serial_numbers or bool(sold_serials)
                ),
                "product_code_snapshot": si.product_code_snapshot,
                "product_name_snapshot": si.product_name_snapshot,
                "sku_snapshot": si.sku_snapshot,
                "barcode_snapshot": si.barcode_snapshot,
                "size_snapshot": si.size_snapshot,
                "color_snapshot": si.color_snapshot,
                "unit_price": f"{si.unit_price:.2f}",
                "sold_quantity": si.quantity,
                "reserved_or_returned_quantity": reserved,
                "remaining_returnable_quantity": remaining,
                "sku_restock_eligible": sku_restock_eligible,
                "sold_serials": sold_serials,
            }
        )

    payment_rows = []
    for p in sale.payments.filter(status=POSPaymentStatus.CONFIRMED).order_by("created_at", "id"):
        committed = payment_exposure_map.get(p.id, ZERO_MONEY)
        remaining_amt = max(ZERO_MONEY, p.amount - committed)
        payment_rows.append(
            {
                "payment_id": str(p.id),
                "payment_method": p.payment_method,
                "confirmed_amount": f"{p.amount:.2f}",
                "tendered_amount": f"{p.tendered_amount:.2f}",
                "committed_refund_amount": f"{committed:.2f}",
                "remaining_refundable_amount": f"{remaining_amt:.2f}",
                "external_reference": p.external_reference,
            }
        )

    return {
        "sale_id": str(sale.id),
        "sale_number": sale.sale_number,
        "receipt_number": sale.receipt_number,
        "sale_branch_id": str(sale.branch_id),
        "sale_branch_name": sale.branch.name,
        "requested_branch_id": str(branch.id),
        "same_branch_eligible": same_branch_eligible,
        "completed_at": sale.completed_at.isoformat() if sale.completed_at else None,
        "return_window_days": RETURN_WINDOW_DAYS,
        "eligible_until": eligible_until.isoformat() if eligible_until else None,
        "is_within_return_window": is_within_window,
        "requires_manager_window_override": not is_within_window,
        "customer_id": str(sale.customer_id) if sale.customer_id else None,
        "customer_code": sale.customer.customer_code if sale.customer_id else "",
        "customer_name": sale.customer_name,
        "customer_phone": sale.customer_phone,
        "total_remaining_returnable_quantity": total_remaining_qty,
        "items": item_rows,
        "payments": payment_rows,
    }


def create_draft_return(shop_id, branch_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=validated_data.get("idempotency_key"),
        mandatory=True,
    )
    items = _validate_and_normalize_return_items(validated_data.get("items"))
    sale_id = uuid.UUID(str(validated_data["original_sale_id"]))
    override_window = bool(validated_data.get("override_return_window", False))
    override_reason = (validated_data.get("window_override_reason") or "").strip()
    return_reason = (validated_data.get("return_reason") or "").strip()
    notes = (validated_data.get("notes") or "").strip()
    raw_customer_id = validated_data.get("customer_id")
    explicit_customer_uuid = uuid.UUID(str(raw_customer_id)) if raw_customer_id else None
    raw_customer_name = (validated_data.get("customer_name") or "").strip()
    raw_customer_phone = (validated_data.get("customer_phone") or "").strip()

    canonical_payload = {
        "original_sale_id": str(sale_id),
        "override_return_window": override_window,
        "window_override_reason": override_reason,
        "customer_name": raw_customer_name,
        "customer_phone": raw_customer_phone,
        "return_reason": return_reason,
        "notes": notes,
        "items": items,
    }
    if explicit_customer_uuid is not None:
        canonical_payload["customer_id"] = str(explicit_customer_uuid)

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        if override_window:
            inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_CREATE, branch.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS returns require an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS returns require an ACTIVE branch."})

        sale = POSSale.objects.select_for_update(of=("self",)).filter(pk=sale_id, shop=shop).first()
        if sale is None:
            raise ValidationError({"original_sale_id": "Original POS sale was not found in this shop."})
        if sale.status != POSSaleStatus.COMPLETED or sale.payment_status != SalePaymentStatus.PAID:
            raise ValidationError({"original_sale_id": "Only COMPLETED and PAID sales can be returned."})
        if sale.branch_id != branch.id:
            raise ValidationError(
                {"branch": "Cross-branch returns are disabled; return must be processed at the original sale branch."}
            )

        now = timezone.now()
        eligible_until = sale.completed_at + timedelta(days=RETURN_WINDOW_DAYS) if sale.completed_at else None
        within_window = bool(sale.completed_at and now <= eligible_until)
        if not within_window:
            if not override_window:
                raise ValidationError(
                    {
                        "override_return_window": (
                            f"This sale passed the {RETURN_WINDOW_DAYS}-day return window; "
                            "a Branch Manager+ override with reason is required."
                        )
                    }
                )
            if not override_reason:
                raise ValidationError(
                    {"window_override_reason": "A reason is required when overriding the 10-day return window."}
                )
        elif override_window and not override_reason:
            raise ValidationError(
                {"window_override_reason": "A reason is required when override_return_window is enabled."}
            )

        # Lock active non-cancelled returns and sale items to prevent quantity race
        list(
            POSReturn.objects.select_for_update(of=("self",))
            .filter(original_sale=sale)
            .exclude(status=POSReturnStatus.CANCELLED)
            .order_by("id")
        )
        sale_items_map = {
            str(si.id): si
            for si in POSSaleItem.objects.select_for_update(of=("self",))
            .filter(sale=sale)
            .select_related("variant", "variant__product")
            .order_by("id")
        }
        reserved_map = _get_sale_reserved_qty_map(sale.id)
        reserved_serial_ids = _get_sale_reserved_serial_ids(sale.id)
        seen_global_serials = set()

        subtotal = ZERO_MONEY
        resolved_lines = []
        for row in items:
            si = sale_items_map.get(row["sale_item_id"])
            if si is None:
                raise ValidationError({"items": f"Sale item '{row['sale_item_id']}' does not belong to this sale."})
            already = reserved_map.get(si.id, 0)
            remaining = si.quantity - already
            if row["quantity"] > remaining:
                raise ValidationError(
                    {
                        "items": (
                            f"SKU '{si.sku_snapshot}' only has {remaining} returnable unit(s) remaining "
                            f"(sold {si.quantity}, already in returns {already})."
                        )
                    }
                )
            matched_serials = _resolve_pos_return_line_serials_locked(
                sale=sale,
                sale_item=si,
                quantity=row["quantity"],
                raw_serial_ids=row.get("serial_ids"),
                raw_serial_numbers=row.get("serial_numbers"),
                reserved_sale_item_serial_ids=reserved_serial_ids,
                seen_global_sale_item_serial_ids=seen_global_serials,
            )
            line_refund = (Decimal(row["quantity"]) * si.unit_price).quantize(MONEY_QUANTUM)
            subtotal += line_refund
            resolved_lines.append((si, row["quantity"], line_refund, matched_serials))

        linked_customer = None
        if explicit_customer_uuid is not None:
            linked_customer = customer_services.resolve_shop_customer_for_pos(
                shop, explicit_customer_uuid, require_active=True
            )
        elif sale.customer_id is not None:
            linked_customer = sale.customer

        return_number = _allocate_return_number(shop)
        pos_return = POSReturn.objects.create(
            shop=shop,
            original_sale=sale,
            sale_branch=branch,
            return_branch=branch,
            return_number=return_number,
            status=POSReturnStatus.DRAFT,
            refund_status=POSReturnRefundStatus.UNREFUNDED,
            currency=sale.currency,
            return_subtotal_amount=subtotal,
            approved_refund_amount=ZERO_MONEY,
            recorded_refund_amount=ZERO_MONEY,
            settled_refund_amount=ZERO_MONEY,
            tax_amount=ZERO_MONEY,
            tax_configured=False,
            restock_total_quantity=0,
            window_override_used=override_window,
            window_override_reason=override_reason if override_window else "",
            customer=linked_customer,
            customer_name=raw_customer_name or sale.customer_name or (linked_customer.full_name if linked_customer else ""),
            customer_phone=raw_customer_phone or sale.customer_phone or (linked_customer.phone if linked_customer else ""),
            return_reason=return_reason,
            notes=notes,
            created_by=actor,
        )

        for si, qty, line_refund, matched_serials in resolved_lines:
            ri = POSReturnItem.objects.create(
                pos_return=pos_return,
                sale_item=si,
                variant=si.variant,
                product_code_snapshot=si.product_code_snapshot,
                product_name_snapshot=si.product_name_snapshot,
                sku_snapshot=si.sku_snapshot,
                barcode_snapshot=si.barcode_snapshot,
                size_snapshot=si.size_snapshot,
                color_snapshot=si.color_snapshot,
                original_unit_price=si.unit_price,
                returned_quantity=qty,
                is_inspected=False,
                inspection_condition=POSReturnCondition.UNINSPECTED,
                refund_line_amount=line_refund,
            )
            for s_lnk in matched_serials:
                POSReturnItemSerial.objects.create(
                    shop=shop,
                    pos_return=pos_return,
                    return_item=ri,
                    sale_item_serial=s_lnk,
                    serial_item_id=s_lnk.serial_item_id,
                    serial_number_snapshot=s_lnk.serial_number_snapshot,
                )

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_CREATE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_201_CREATED


def update_draft_return(shop_id, branch_id, return_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=validated_data.get("idempotency_key"),
        mandatory=True,
    )
    raw_items = validated_data.get("items")
    has_items = raw_items is not None
    items = _validate_and_normalize_return_items(raw_items) if has_items else None
    ret_uuid = uuid.UUID(str(return_id))
    has_customer_id = "customer_id" in validated_data
    has_customer_name = "customer_name" in validated_data
    has_customer_phone = "customer_phone" in validated_data
    has_return_reason = "return_reason" in validated_data
    has_notes = "notes" in validated_data

    canonical_payload = {
        "return_id": str(ret_uuid),
        "customer_name": (validated_data.get("customer_name") or "").strip() if has_customer_name else None,
        "customer_phone": (validated_data.get("customer_phone") or "").strip() if has_customer_phone else None,
        "return_reason": (validated_data.get("return_reason") or "").strip() if has_return_reason else None,
        "notes": (validated_data.get("notes") or "").strip() if has_notes else None,
        "items": items,
    }
    if has_customer_id:
        raw_cid = validated_data.get("customer_id")
        canonical_payload["customer_id"] = str(uuid.UUID(str(raw_cid))) if raw_cid else None

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})

        canonical_payload["branch_id"] = str(branch.id)
        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_UPDATE, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS return updates require an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS return updates require an ACTIVE branch."})
        if pos_return.status != POSReturnStatus.DRAFT:
            raise ValidationError({"status": "Only DRAFT returns can be edited before inspection."})

        sale = POSSale.objects.select_for_update(of=("self",)).get(pk=pos_return.original_sale_id)
        if has_items:
            list(
                POSReturn.objects.select_for_update(of=("self",))
                .filter(original_sale=sale)
                .exclude(status=POSReturnStatus.CANCELLED)
                .order_by("id")
            )
            sale_items_map = {
                str(si.id): si
                for si in POSSaleItem.objects.select_for_update(of=("self",))
                .filter(sale=sale)
                .select_related("variant", "variant__product")
                .order_by("id")
            }
            reserved_map = _get_sale_reserved_qty_map(sale.id, exclude_return_id=pos_return.id)
            reserved_serial_ids = _get_sale_reserved_serial_ids(sale.id, exclude_return_id=pos_return.id)
            seen_global_serials = set()

            subtotal = ZERO_MONEY
            resolved_lines = []
            for row in items:
                si = sale_items_map.get(row["sale_item_id"])
                if si is None:
                    raise ValidationError({"items": f"Sale item '{row['sale_item_id']}' does not belong to this sale."})
                already = reserved_map.get(si.id, 0)
                remaining = si.quantity - already
                if row["quantity"] > remaining:
                    raise ValidationError(
                        {
                            "items": (
                                f"SKU '{si.sku_snapshot}' only has {remaining} returnable unit(s) remaining "
                                f"(sold {si.quantity}, already in other returns {already})."
                            )
                        }
                    )
                matched_serials = _resolve_pos_return_line_serials_locked(
                    sale=sale,
                    sale_item=si,
                    quantity=row["quantity"],
                    raw_serial_ids=row.get("serial_ids"),
                    raw_serial_numbers=row.get("serial_numbers"),
                    reserved_sale_item_serial_ids=reserved_serial_ids,
                    seen_global_sale_item_serial_ids=seen_global_serials,
                )
                line_refund = (Decimal(row["quantity"]) * si.unit_price).quantize(MONEY_QUANTUM)
                subtotal += line_refund
                resolved_lines.append((si, row["quantity"], line_refund, matched_serials))

            pos_return.items.all().delete()
            for si, qty, line_refund, matched_serials in resolved_lines:
                ri = POSReturnItem.objects.create(
                    pos_return=pos_return,
                    sale_item=si,
                    variant=si.variant,
                    product_code_snapshot=si.product_code_snapshot,
                    product_name_snapshot=si.product_name_snapshot,
                    sku_snapshot=si.sku_snapshot,
                    barcode_snapshot=si.barcode_snapshot,
                    size_snapshot=si.size_snapshot,
                    color_snapshot=si.color_snapshot,
                    original_unit_price=si.unit_price,
                    returned_quantity=qty,
                    is_inspected=False,
                    inspection_condition=POSReturnCondition.UNINSPECTED,
                    refund_line_amount=line_refund,
                )
                for s_lnk in matched_serials:
                    POSReturnItemSerial.objects.create(
                        shop=shop,
                        pos_return=pos_return,
                        return_item=ri,
                        sale_item_serial=s_lnk,
                        serial_item_id=s_lnk.serial_item_id,
                        serial_number_snapshot=s_lnk.serial_number_snapshot,
                    )

            pos_return.return_subtotal_amount = subtotal
        if has_customer_id:
            cid = canonical_payload["customer_id"]
            if cid is None:
                pos_return.customer = None
            else:
                cust = customer_services.resolve_shop_customer_for_pos(shop, cid, require_active=True)
                pos_return.customer = cust
                if not has_customer_name or not (validated_data.get("customer_name") or "").strip():
                    pos_return.customer_name = cust.full_name
                if not has_customer_phone or not (validated_data.get("customer_phone") or "").strip():
                    pos_return.customer_phone = cust.phone

        if has_customer_name and (
            (validated_data.get("customer_name") or "").strip() or pos_return.customer_id is None
        ):
            pos_return.customer_name = (validated_data.get("customer_name") or "").strip() or sale.customer_name
        if has_customer_phone and (
            (validated_data.get("customer_phone") or "").strip() or pos_return.customer_id is None
        ):
            pos_return.customer_phone = (validated_data.get("customer_phone") or "").strip() or sale.customer_phone
        if has_return_reason:
            pos_return.return_reason = (validated_data.get("return_reason") or "").strip()
        if has_notes:
            pos_return.notes = (validated_data.get("notes") or "").strip()
        pos_return.save()

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_UPDATE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def cancel_return(shop_id, branch_id, return_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    ret_uuid = uuid.UUID(str(return_id))
    reason = (data.get("cancellation_reason") or "").strip()
    if not reason:
        raise ValidationError({"cancellation_reason": "Cancellation reason is required."})

    canonical_payload = {
        "return_id": str(ret_uuid),
        "cancellation_reason": reason,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})

        if pos_return.status in (POSReturnStatus.INSPECTED, POSReturnStatus.APPROVED) or (
            pos_return.status == POSReturnStatus.CANCELLED and pos_return.inspected_at is not None
        ):
            inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_CANCEL, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS return cancellation requires an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS return cancellation requires an ACTIVE branch."})
        if pos_return.status not in (
            POSReturnStatus.DRAFT,
            POSReturnStatus.INSPECTED,
            POSReturnStatus.APPROVED,
        ):
            raise ValidationError(
                {"status": f"Cannot cancel a return in status '{pos_return.status}'."}
            )

        refunds = list(POSRefund.objects.select_for_update(of=("self",)).filter(pos_return=pos_return).order_by("id"))
        if any(r.status in (POSRefundStatus.RECORDED_MANUAL, POSRefundStatus.CONFIRMED_EXTERNAL) for r in refunds):
            raise ValidationError(
                {"refunds": "Cannot cancel a return that already has recorded or confirmed refund payouts."}
            )
        if any(r.status in (POSRefundStatus.REQUESTED, POSRefundStatus.APPROVED) for r in refunds):
            raise ValidationError(
                {"refunds": "Cancel active refund requests on this return before cancelling the return."}
            )
        ret_serial_links = list(POSReturnItemSerial.objects.select_for_update().filter(pos_return=pos_return))
        if ret_serial_links:
            ser_statuses = set(
                ItemSerialNumber.objects.select_for_update()
                .filter(pk__in=[s.serial_item_id for s in ret_serial_links])
                .values_list("status", flat=True)
            )
            if any(st != SerialStatus.SOLD for st in ser_statuses):
                raise inv_services.ConflictError(
                    "Cannot cancel an inspected return whose serialized items have already entered RETURNED status; "
                    "complete the return or handle via inventory reconciliation."
                )

        pos_return.status = POSReturnStatus.CANCELLED
        pos_return.cancellation_reason = reason
        pos_return.cancelled_by = actor
        pos_return.cancelled_at = timezone.now()
        pos_return.reconciliation_required = False
        pos_return.save(
            update_fields=[
                "status",
                "cancellation_reason",
                "cancelled_by",
                "cancelled_at",
                "reconciliation_required",
                "updated_at",
            ]
        )

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_CANCEL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def inspect_return(shop_id, branch_id, return_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=validated_data.get("idempotency_key"),
        mandatory=True,
    )
    ret_uuid = uuid.UUID(str(return_id))
    norm_items, requires_manager = _validate_and_normalize_inspection_items(validated_data.get("items"))

    canonical_payload = {
        "return_id": str(ret_uuid),
        "items": norm_items,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})

        if requires_manager or (pos_return.status == POSReturnStatus.APPROVED and pos_return.reconciliation_required):
            inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_INSPECT, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS return inspection requires an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS return inspection requires an ACTIVE branch."})

        can_re_inspect_reconcile = pos_return.status == POSReturnStatus.APPROVED and pos_return.reconciliation_required
        if pos_return.status not in (POSReturnStatus.DRAFT, POSReturnStatus.INSPECTED) and not can_re_inspect_reconcile:
            raise ValidationError(
                {"status": f"Cannot inspect a return in status '{pos_return.status}'."}
            )

        return_items = list(
            POSReturnItem.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .order_by("id")
        )
        item_map = {str(item.id): item for item in return_items}
        if set(item_map.keys()) != {r["return_item_id"] for r in norm_items}:
            raise ValidationError({"items": "Inspection payload must cover every item on this return exactly once."})

        variant_map = inv_services._lock_products_and_variants(shop, [item.variant_id for item in return_items])
        all_ret_serials = list(
            POSReturnItemSerial.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .order_by("id")
        )
        serial_objs_map = (
            {
                s.id: s
                for s in ItemSerialNumber.objects.select_for_update()
                .filter(pk__in=[rs.serial_item_id for rs in all_ret_serials])
                .order_by("id")
            }
            if all_ret_serials
            else {}
        )
        ret_serials_by_item = {}
        for rs in all_ret_serials:
            ret_serials_by_item.setdefault(str(rs.return_item_id), []).append(rs)

        now = timezone.now()
        restock_total = 0
        for row in norm_items:
            item = item_map[row["return_item_id"]]
            details = row["details"]
            detail_sum = sum(d["quantity"] for d in details)
            if detail_sum != item.returned_quantity:
                raise ValidationError(
                    {
                        "items": (
                            f"Inspected quantity sum ({detail_sum}) for SKU '{item.sku_snapshot}' "
                            f"must equal returned_quantity ({item.returned_quantity})."
                        )
                    }
                )

            qty_restock = sum(
                d["quantity"] for d in details if d["disposition"] == POSReturnDisposition.RESTOCK_SELLABLE
            )
            qty_quarantine = sum(
                d["quantity"] for d in details if d["disposition"] == POSReturnDisposition.QUARANTINE_REVIEW
            )
            qty_damaged = sum(
                d["quantity"] for d in details if d["disposition"] == POSReturnDisposition.DAMAGED_UNSELLABLE
            )
            qty_supplier = sum(
                d["quantity"] for d in details if d["disposition"] == POSReturnDisposition.RETURN_TO_SUPPLIER
            )
            qty_dispose = sum(
                d["quantity"] for d in details if d["disposition"] == POSReturnDisposition.DISPOSE_WRITEOFF
            )

            variant = variant_map[item.variant_id]
            if qty_restock > 0 and (not variant.is_active or variant.product.status != ProductStatus.ACTIVE):
                raise ValidationError(
                    {
                        "items": (
                            f"SKU '{item.sku_snapshot}' is inactive or archived and cannot use RESTOCK_SELLABLE; "
                            "route it to QUARANTINE_REVIEW or DAMAGED_UNSELLABLE."
                        )
                    }
                )

            item_serials = ret_serials_by_item.get(str(item.id), [])
            req_serial_disps = row.get("serial_dispositions")
            if variant.product.track_serial_numbers or bool(item_serials):
                if len(item_serials) != item.returned_quantity:
                    raise ValidationError(
                        {"items": f"Missing serial return links for SKU '{item.sku_snapshot}'."}
                    )
                if req_serial_disps is not None:
                    if len(req_serial_disps) != len(item_serials):
                        raise ValidationError(
                            {
                                "items": (
                                    f"serial_dispositions must cover all {len(item_serials)} serials "
                                    f"on SKU '{item.sku_snapshot}'."
                                )
                            }
                        )
                    by_sid = {str(rs.serial_item_id): rs for rs in item_serials}
                    by_snum = {rs.serial_number_snapshot.upper(): rs for rs in item_serials}
                    matched_pairs = []
                    seen_rs = set()
                    for sd in req_serial_disps:
                        rs = by_sid.get(sd["serial_id"]) if sd.get("serial_id") else by_snum.get(sd["serial_number"].upper())
                        if rs is None or rs.id in seen_rs:
                            raise ValidationError(
                                {"items": f"Invalid or duplicate serial reference in serial_dispositions for '{item.sku_snapshot}'."}
                            )
                        seen_rs.add(rs.id)
                        matched_pairs.append((rs, sd["condition"], sd["disposition"]))
                else:
                    if len(details) > 1:
                        raise ValidationError(
                            {
                                "items": (
                                    f"SKU '{item.sku_snapshot}' uses mixed dispositions; provide serial_dispositions "
                                    "assigning each returned serial."
                                )
                            }
                        )
                    single_cond = details[0]["condition"]
                    single_disp = details[0]["disposition"]
                    matched_pairs = [(rs, single_cond, single_disp) for rs in item_serials]

                for rs, s_cond, s_disp in matched_pairs:
                    rs.condition = s_cond
                    rs.disposition = s_disp
                    rs.save(update_fields=["condition", "disposition"])
                    ser = serial_objs_map[rs.serial_item_id]
                    if ser.status == SerialStatus.SOLD:
                        catalog_services.transition_serial_record_locked(
                            ser,
                            target_status=SerialStatus.RETURNED,
                            actor=actor,
                            branch=branch,
                            update_branch=True,
                            reference_type="POS_RETURN",
                            reference_id=pos_return.id,
                            reference_code=pos_return.return_number,
                            reason=f"POS return {pos_return.return_number} inspection ({s_disp})",
                        )
                    elif ser.status == SerialStatus.RETURNED and ser.reference_type == "POS_RETURN" and ser.reference_id == pos_return.id:
                        pass
                    else:
                        raise ValidationError(
                            {
                                "items": (
                                    f"Serial '{ser.serial_number}' has status '{ser.status}' and cannot be inspected "
                                    f"for return '{pos_return.return_number}'."
                                )
                            }
                        )
            elif req_serial_disps is not None:
                raise ValidationError(
                    {"items": f"Product '{item.product_name_snapshot}' does not track serial numbers."}
                )

            distinct_conditions = {d["condition"] for d in details}
            summary_condition = (
                next(iter(distinct_conditions)) if len(distinct_conditions) == 1 else POSReturnCondition.MIXED
            )

            item.inspection_details.all().delete()
            for d in details:
                POSReturnItemInspectionDetail.objects.create(
                    return_item=item,
                    condition=d["condition"],
                    disposition=d["disposition"],
                    quantity=d["quantity"],
                    reason_code=d["reason_code"],
                    notes=d["notes"],
                )

            item.is_inspected = True
            item.inspection_condition = summary_condition
            item.qty_restock_sellable = qty_restock
            item.qty_quarantine = qty_quarantine
            item.qty_damaged = qty_damaged
            item.qty_return_to_supplier = qty_supplier
            item.qty_dispose = qty_dispose
            item.save(
                update_fields=[
                    "is_inspected",
                    "inspection_condition",
                    "qty_restock_sellable",
                    "qty_quarantine",
                    "qty_damaged",
                    "qty_return_to_supplier",
                    "qty_dispose",
                ]
            )
            restock_total += qty_restock

            max_round = (
                POSReturnInspectionLog.objects.filter(return_item=item).aggregate(m=Max("inspection_round"))["m"] or 0
            )
            POSReturnInspectionLog.objects.create(
                shop=shop,
                pos_return=pos_return,
                return_item=item,
                inspection_round=max_round + 1,
                summary_condition=summary_condition,
                qty_restock_sellable=qty_restock,
                qty_quarantine=qty_quarantine,
                qty_damaged=qty_damaged,
                qty_return_to_supplier=qty_supplier,
                qty_dispose=qty_dispose,
                details_snapshot=details,
                inspected_by=actor,
            )

        pos_return.status = POSReturnStatus.INSPECTED
        pos_return.restock_total_quantity = restock_total
        pos_return.inspected_by = actor
        pos_return.inspected_at = now
        pos_return.reconciliation_required = False
        pos_return.reconciliation_reason = ""
        if can_re_inspect_reconcile:
            pos_return.approved_by = None
            pos_return.approved_at = None
            if pos_return.recorded_refund_amount == ZERO_MONEY:
                pos_return.approved_refund_amount = ZERO_MONEY
        pos_return.save()

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_INSPECT,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def approve_return(shop_id, branch_id, return_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    ret_uuid = uuid.UUID(str(return_id))
    canonical_payload = {"return_id": str(ret_uuid), "action": "APPROVE_RETURN"}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_APPROVE, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS return approval requires an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS return approval requires an ACTIVE branch."})

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})
        if pos_return.status != POSReturnStatus.INSPECTED:
            raise ValidationError({"status": "Only INSPECTED returns can be approved."})

        items = list(
            POSReturnItem.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .order_by("id")
        )
        if not items or any(not item.is_inspected for item in items):
            raise ValidationError({"items": "Every return item must complete inspection before approval."})
        if pos_return.return_subtotal_amount <= ZERO_MONEY:
            raise ValidationError({"approved_refund_amount": "Zero-refund returns are not supported in Phase 7B2."})

        restock_total = sum(item.qty_restock_sellable for item in items)
        pos_return.status = POSReturnStatus.APPROVED
        pos_return.approved_refund_amount = pos_return.return_subtotal_amount
        pos_return.restock_total_quantity = restock_total
        pos_return.approved_by = actor
        pos_return.approved_at = timezone.now()
        pos_return.reconciliation_required = False
        pos_return.reconciliation_reason = ""
        pos_return.save(
            update_fields=[
                "status",
                "approved_refund_amount",
                "restock_total_quantity",
                "approved_by",
                "approved_at",
                "reconciliation_required",
                "reconciliation_reason",
                "updated_at",
            ]
        )

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_APPROVE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def request_refund(shop_id, branch_id, return_id, actor, validated_data, raw_header_key=None):
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=validated_data.get("idempotency_key"),
        mandatory=True,
    )
    ret_uuid = uuid.UUID(str(return_id))
    orig_payment_id = uuid.UUID(str(validated_data["original_payment_id"]))
    amount = _quantize_money(validated_data["amount"], "amount")
    raw_method = (validated_data.get("refund_method") or "").strip()
    override_reason = (validated_data.get("method_override_reason") or "").strip()
    payout_notes = (validated_data.get("payout_notes") or "").strip()

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_pos_operator(caller_org_mem, caller_shop_mem, branch)

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})

        original_payment = (
            POSPayment.objects.select_for_update(of=("self",))
            .filter(pk=orig_payment_id, shop=shop, sale_id=pos_return.original_sale_id)
            .first()
        )
        if original_payment is None:
            raise ValidationError(
                {"original_payment_id": "Original confirmed POS payment was not found on the linked sale."}
            )

        resolved_method = raw_method or original_payment.payment_method
        if resolved_method not in POSPaymentMethod.values:
            raise ValidationError({"refund_method": f"Unsupported refund method '{resolved_method}'."})

        is_method_override = resolved_method != original_payment.payment_method
        if is_method_override:
            inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        canonical_payload = {
            "return_id": str(ret_uuid),
            "original_payment_id": str(orig_payment_id),
            "refund_method": resolved_method,
            "amount": inv_services.canonicalize_decimal(amount),
            "method_override_reason": override_reason,
            "payout_notes": payout_notes,
        }
        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_REFUND_REQUEST, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "POS refund requests require an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "POS refund requests require an ACTIVE branch."})
        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Refunds can only be requested after return approval."})
        if original_payment.status != POSPaymentStatus.CONFIRMED:
            raise ValidationError({"original_payment_id": "Only CONFIRMED original payments can be refunded."})

        if is_method_override and not override_reason:
            raise ValidationError(
                {
                    "method_override_reason": (
                        "A reason is required when overriding the original payment method."
                    )
                }
            )
        if not is_method_override and override_reason:
            override_reason = ""

        # Lock existing refunds on this return and all active refunds referencing original_payment
        return_refunds = list(
            POSRefund.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .order_by("id")
        )
        if any(r.original_payment_id == original_payment.id and r.status in ACTIVE_REFUND_STATUSES for r in return_refunds):
            raise ValidationError(
                {
                    "original_payment_id": (
                        "An active refund already exists for this return and original payment. "
                        "Fail or cancel it before requesting a replacement."
                    )
                }
            )

        payment_refunds = list(
            POSRefund.objects.select_for_update(of=("self",))
            .filter(original_payment=original_payment, status__in=ACTIVE_REFUND_STATUSES)
            .order_by("id")
        )
        payment_committed = sum((r.amount for r in payment_refunds), ZERO_MONEY)
        if payment_committed + amount > original_payment.amount:
            raise ValidationError(
                {
                    "amount": (
                        f"Refund amount {amount:.2f} exceeds remaining refundable balance "
                        f"{(original_payment.amount - payment_committed):.2f} on this payment "
                        f"(confirmed paid amount {original_payment.amount:.2f})."
                    )
                }
            )

        return_committed = sum(
            (r.amount for r in return_refunds if r.status in ACTIVE_REFUND_STATUSES),
            ZERO_MONEY,
        )
        if return_committed + amount > pos_return.approved_refund_amount:
            raise ValidationError(
                {
                    "amount": (
                        f"Refund amount {amount:.2f} exceeds remaining approved refund balance "
                        f"{(pos_return.approved_refund_amount - return_committed):.2f} for this return."
                    )
                }
            )

        POSRefund.objects.create(
            shop=shop,
            pos_return=pos_return,
            original_payment=original_payment,
            refund_method=resolved_method,
            status=POSRefundStatus.REQUESTED,
            amount=amount,
            method_override_reason=override_reason,
            payout_notes=payout_notes,
            requested_by=actor,
        )
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_REQUEST,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_201_CREATED


def _lock_refund_transition_context(
    shop_id,
    branch_id,
    return_id,
    refund_id,
    actor,
    op_type,
    key,
    canonical_payload,
):
    _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
    branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
    branch = branch_map[uuid.UUID(str(branch_id))]
    inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

    ref_uuid = uuid.UUID(str(refund_id))
    ret_uuid = uuid.UUID(str(return_id))
    key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
        shop, op_type, ref_uuid, key, canonical_payload
    )
    if is_replay:
        return shop, branch, None, None, key, req_hash, replay_status, replay_payload, True

    if shop.status != ShopStatus.ACTIVE:
        raise ValidationError({"shop": "POS refund operations require an ACTIVE shop."})
    if branch.status != BranchStatus.ACTIVE:
        raise ValidationError({"branch": "POS refund operations require an ACTIVE branch."})

    pos_return = (
        POSReturn.objects.select_for_update(of=("self",))
        .filter(pk=ret_uuid, shop=shop)
        .first()
    )
    if pos_return is None:
        raise ValidationError({"return_id": "POS return was not found in this shop."})
    if pos_return.return_branch_id != branch.id:
        raise ValidationError({"branch": "Return does not belong to this branch."})

    refunds = list(
        POSRefund.objects.select_for_update(of=("self",))
        .filter(pos_return=pos_return)
        .order_by("id")
    )
    refund = next((r for r in refunds if r.id == ref_uuid), None)
    if refund is None:
        raise ValidationError({"refund_id": "POS refund was not found on this return."})

    return shop, branch, pos_return, refund, key, req_hash, None, None, False


def approve_refund(shop_id, branch_id, return_id, refund_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    canonical_payload = {
        "return_id": str(return_id),
        "refund_id": str(refund_id),
        "action": "APPROVE_REFUND",
    }

    with transaction.atomic():
        shop, branch, pos_return, refund, key, req_hash, r_status, r_payload, is_replay = (
            _lock_refund_transition_context(
                shop_id,
                branch_id,
                return_id,
                refund_id,
                actor,
                POSOperationType.POS_REFUND_APPROVE,
                key,
                canonical_payload,
            )
        )
        if is_replay:
            return r_payload, r_status

        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Return must remain APPROVED before approving refunds."})
        if refund.status != POSRefundStatus.REQUESTED:
            raise ValidationError({"status": f"Only REQUESTED refunds can be approved (current: {refund.status})."})

        refund.status = POSRefundStatus.APPROVED
        refund.approved_by = actor
        refund.approved_at = timezone.now()
        refund.save(update_fields=["status", "approved_by", "approved_at", "updated_at"])
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_APPROVE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_REFUND",
            reference_id=refund.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def record_manual_refund(shop_id, branch_id, return_id, refund_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    external_reference = (data.get("external_reference") or "").strip()
    payout_notes = (data.get("payout_notes") or "").strip()
    canonical_payload = {
        "return_id": str(return_id),
        "refund_id": str(refund_id),
        "external_reference": external_reference,
        "payout_notes": payout_notes,
        "action": "RECORD_MANUAL_REFUND",
    }

    with transaction.atomic():
        shop, branch, pos_return, refund, key, req_hash, r_status, r_payload, is_replay = (
            _lock_refund_transition_context(
                shop_id,
                branch_id,
                return_id,
                refund_id,
                actor,
                POSOperationType.POS_REFUND_RECORD_MANUAL,
                key,
                canonical_payload,
            )
        )
        if is_replay:
            return r_payload, r_status

        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Return must remain APPROVED to record a refund payout."})
        if refund.status != POSRefundStatus.APPROVED:
            raise ValidationError(
                {"status": f"Only APPROVED refunds can be recorded as manual payouts (current: {refund.status})."}
            )

        refund.status = POSRefundStatus.RECORDED_MANUAL
        if external_reference:
            refund.external_reference = external_reference
        if payout_notes:
            refund.payout_notes = payout_notes
        refund.recorded_by = actor
        refund.recorded_at = timezone.now()
        refund.save(
            update_fields=[
                "status",
                "external_reference",
                "payout_notes",
                "recorded_by",
                "recorded_at",
                "updated_at",
            ]
        )
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_RECORD_MANUAL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_REFUND",
            reference_id=refund.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def confirm_external_refund(shop_id, branch_id, return_id, refund_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    external_reference = (data.get("external_reference") or "").strip()
    payout_notes = (data.get("payout_notes") or "").strip()
    canonical_payload = {
        "return_id": str(return_id),
        "refund_id": str(refund_id),
        "external_reference": external_reference,
        "payout_notes": payout_notes,
        "action": "CONFIRM_EXTERNAL_REFUND",
    }

    with transaction.atomic():
        shop, branch, pos_return, refund, key, req_hash, r_status, r_payload, is_replay = (
            _lock_refund_transition_context(
                shop_id,
                branch_id,
                return_id,
                refund_id,
                actor,
                POSOperationType.POS_REFUND_CONFIRM_EXTERNAL,
                key,
                canonical_payload,
            )
        )
        if is_replay:
            return r_payload, r_status

        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Return must remain APPROVED to confirm external settlement."})
        if refund.refund_method == POSPaymentMethod.CASH:
            raise ValidationError(
                {"refund_method": "CASH refunds settle at RECORDED_MANUAL and cannot be externally confirmed."}
            )
        if refund.status != POSRefundStatus.RECORDED_MANUAL:
            raise ValidationError(
                {
                    "status": (
                        f"Only RECORDED_MANUAL external refunds can be staff-confirmed (current: {refund.status})."
                    )
                }
            )

        final_reference = external_reference or refund.external_reference.strip()
        if not final_reference:
            raise ValidationError(
                {
                    "external_reference": (
                        "An external settlement reference is required to confirm a non-cash refund."
                    )
                }
            )

        refund.status = POSRefundStatus.CONFIRMED_EXTERNAL
        refund.external_reference = final_reference
        if payout_notes:
            refund.payout_notes = payout_notes
        refund.confirmed_by = actor
        refund.confirmed_at = timezone.now()
        refund.save(
            update_fields=[
                "status",
                "external_reference",
                "payout_notes",
                "confirmed_by",
                "confirmed_at",
                "updated_at",
            ]
        )
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_CONFIRM_EXTERNAL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_REFUND",
            reference_id=refund.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def fail_refund(shop_id, branch_id, return_id, refund_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    failure_reason = (data.get("failure_reason") or "").strip()
    if not failure_reason:
        raise ValidationError({"failure_reason": "A failure reason is required."})

    canonical_payload = {
        "return_id": str(return_id),
        "refund_id": str(refund_id),
        "failure_reason": failure_reason,
        "action": "FAIL_REFUND",
    }

    with transaction.atomic():
        shop, branch, pos_return, refund, key, req_hash, r_status, r_payload, is_replay = (
            _lock_refund_transition_context(
                shop_id,
                branch_id,
                return_id,
                refund_id,
                actor,
                POSOperationType.POS_REFUND_FAIL,
                key,
                canonical_payload,
            )
        )
        if is_replay:
            return r_payload, r_status

        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Refunds can only be failed while the return is APPROVED."})
        if refund.status not in (
            POSRefundStatus.REQUESTED,
            POSRefundStatus.APPROVED,
            POSRefundStatus.RECORDED_MANUAL,
        ):
            raise ValidationError(
                {"status": f"Cannot fail a refund in status '{refund.status}'."}
            )

        refund.status = POSRefundStatus.FAILED
        refund.failure_reason = failure_reason
        refund.save(update_fields=["status", "failure_reason", "updated_at"])
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_FAIL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_REFUND",
            reference_id=refund.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def cancel_refund(shop_id, branch_id, return_id, refund_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    notes = (data.get("payout_notes") or data.get("failure_reason") or "").strip()
    canonical_payload = {
        "return_id": str(return_id),
        "refund_id": str(refund_id),
        "payout_notes": notes,
        "action": "CANCEL_REFUND",
    }

    with transaction.atomic():
        shop, branch, pos_return, refund, key, req_hash, r_status, r_payload, is_replay = (
            _lock_refund_transition_context(
                shop_id,
                branch_id,
                return_id,
                refund_id,
                actor,
                POSOperationType.POS_REFUND_CANCEL,
                key,
                canonical_payload,
            )
        )
        if is_replay:
            return r_payload, r_status

        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Refunds can only be cancelled while the return is APPROVED."})
        if refund.status not in (POSRefundStatus.REQUESTED, POSRefundStatus.APPROVED):
            raise ValidationError(
                {
                    "status": (
                        f"Only REQUESTED or APPROVED refunds can be cancelled (current: {refund.status})."
                    )
                }
            )

        refund.status = POSRefundStatus.CANCELLED
        if notes:
            refund.payout_notes = notes
        refund.save(update_fields=["status", "payout_notes", "updated_at"])
        _recompute_return_refund_state(pos_return)

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_REFUND_CANCEL,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_REFUND",
            reference_id=refund.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK


def complete_return(shop_id, branch_id, return_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    key = _resolve_optional_idempotency_key(
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
        mandatory=True,
    )
    ret_uuid = uuid.UUID(str(return_id))
    canonical_payload = {"return_id": str(ret_uuid), "action": "COMPLETE_RETURN"}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch_map = inv_services._lock_branches_and_assignments(shop, [branch_id])
        branch = branch_map[uuid.UUID(str(branch_id))]
        inv_services._assert_branch_manager(caller_org_mem, caller_shop_mem, branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_pos_idempotency(
            shop, POSOperationType.POS_RETURN_COMPLETE, ret_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Completing a POS return requires an ACTIVE shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"branch": "Completing a POS return requires an ACTIVE branch."})

        pos_return = (
            POSReturn.objects.select_for_update(of=("self",))
            .filter(pk=ret_uuid, shop=shop)
            .first()
        )
        if pos_return is None:
            raise ValidationError({"return_id": "POS return was not found in this shop."})
        if pos_return.return_branch_id != branch.id:
            raise ValidationError({"branch": "Return does not belong to this branch."})
        if pos_return.status != POSReturnStatus.APPROVED:
            raise ValidationError({"status": "Only APPROVED returns can be completed."})

        list(POSRefund.objects.select_for_update(of=("self",)).filter(pos_return=pos_return).order_by("id"))
        _recompute_return_refund_state(pos_return)
        if pos_return.approved_refund_amount <= ZERO_MONEY:
            raise ValidationError({"approved_refund_amount": "Zero-refund returns cannot be completed."})
        if pos_return.refund_status != POSReturnRefundStatus.SETTLED:
            raise ValidationError(
                {
                    "refund_status": (
                        f"All refunds must reach SETTLED before completion (current: {pos_return.refund_status})."
                    )
                }
            )

        items = list(
            POSReturnItem.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .select_related("variant", "variant__product")
            .order_by("id")
        )
        ret_serial_links = list(
            POSReturnItemSerial.objects.select_for_update(of=("self",))
            .filter(pos_return=pos_return)
            .select_related("return_item")
            .order_by("id")
        )
        serial_objs_map = (
            {
                s.id: s
                for s in ItemSerialNumber.objects.select_for_update()
                .filter(pk__in=[rs.serial_item_id for rs in ret_serial_links])
                .order_by("id")
            }
            if ret_serial_links
            else {}
        )
        restock_serials_by_variant = {}
        damaged_serial_links = []
        for rs in ret_serial_links:
            if rs.disposition == POSReturnDisposition.RESTOCK_SELLABLE:
                restock_serials_by_variant.setdefault(str(rs.return_item.variant_id), []).append(
                    str(rs.serial_item_id)
                )
            elif rs.disposition in (
                POSReturnDisposition.DAMAGED_UNSELLABLE,
                POSReturnDisposition.RETURN_TO_SUPPLIER,
                POSReturnDisposition.DISPOSE_WRITEOFF,
            ):
                damaged_serial_links.append(rs)

        restock_items = [
            {"variant_id": item.variant_id, "quantity": item.qty_restock_sellable}
            for item in items
            if item.qty_restock_sellable > 0
        ]
        restock_total = sum(i["quantity"] for i in restock_items)

        inv_op_id = None
        if restock_total > 0:
            inv_idem_key = f"pos-return-complete-{pos_return.id}-{pos_return.inspected_at.isoformat() if pos_return.inspected_at else ''}"
            try:
                with transaction.atomic():
                    inv_payload, _ = inv_services.record_customer_return(
                        shop.id,
                        branch.id,
                        actor,
                        {
                            "reference_code": pos_return.return_number,
                            "reason": f"POS customer return {pos_return.return_number}",
                            "items": restock_items,
                        },
                        raw_header_key=inv_idem_key,
                        reference_type="POS_RETURN",
                        reference_id=pos_return.id,
                        serial_ids_by_variant=restock_serials_by_variant or None,
                    )
                    inv_op_id = uuid.UUID(inv_payload["operation_id"])
            except ValidationError as exc:
                pos_return.reconciliation_required = True
                pos_return.reconciliation_reason = _flatten_validation_error(exc)
                pos_return.save(
                    update_fields=["reconciliation_required", "reconciliation_reason", "updated_at"]
                )
                return serialize_return_dict(pos_return), status.HTTP_409_CONFLICT

        for rs in damaged_serial_links:
            ser = serial_objs_map[rs.serial_item_id]
            if ser.status == SerialStatus.RETURNED:
                catalog_services.transition_serial_record_locked(
                    ser,
                    target_status=SerialStatus.DAMAGED,
                    actor=actor,
                    reference_type="POS_RETURN",
                    reference_id=pos_return.id,
                    reference_code=pos_return.return_number,
                    reason=f"{rs.disposition}: POS return {pos_return.return_number}",
                )

        receipt_number = pos_return.return_receipt_number or _allocate_return_receipt_number(shop)
        pos_return.status = POSReturnStatus.COMPLETED
        pos_return.restock_total_quantity = restock_total
        pos_return.inventory_operation_id = inv_op_id
        pos_return.return_receipt_number = receipt_number
        pos_return.completed_by = actor
        pos_return.completed_at = timezone.now()
        pos_return.reconciliation_required = False
        pos_return.reconciliation_reason = ""
        pos_return.save(
            update_fields=[
                "status",
                "restock_total_quantity",
                "inventory_operation",
                "return_receipt_number",
                "completed_by",
                "completed_at",
                "reconciliation_required",
                "reconciliation_reason",
                "updated_at",
            ]
        )

        payload_out = serialize_return_dict(pos_return)
        _record_pos_op(
            shop,
            POSOperationType.POS_RETURN_COMPLETE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=branch,
            reference_type="POS_RETURN",
            reference_id=pos_return.id,
            reference_code=pos_return.return_number,
        )
        return payload_out, status.HTTP_200_OK
