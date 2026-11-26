from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import (
    Case,
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    IntegerField,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Abs, Coalesce, TruncDate

from apps.catalog.models import ProductStatus, ProductVariant
from apps.inventory.models import (
    INFLOW_MOVEMENT_TYPES,
    OUTFLOW_MOVEMENT_TYPES,
    BranchInventory,
    StockMovement,
)
from apps.orders.models import ShopOrder, ShopOrderItem, ShopOrderStatus
from apps.payments.models import (
    MarketplaceRefund,
    MarketplaceRefundStatus,
    ShopAllocationStatus,
    ShopPaymentAllocation,
)
from apps.pos.models import (
    POSPayment,
    POSPaymentStatus,
    POSRefund,
    POSRefundStatus,
    POSReturn,
    POSReturnItem,
    POSReturnStatus,
    POSSale,
    POSSaleItem,
    POSSaleStatus,
)
from apps.purchasing.models import (
    PurchaseOrder,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    PurchaseReceiptItem,
    SupplierProduct,
)
from apps.shops.models import Shop

from .csv_utils import MAX_CSV_ROWS
from .query_params import IST_TZ, decimal_to_str

ZERO = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
CANCELLED_ORDER_STATUSES = (
    ShopOrderStatus.CANCELLED_BY_BUYER,
    ShopOrderStatus.CANCELLED_BY_SELLER,
)
OPEN_ORDER_STATUSES = (
    ShopOrderStatus.PLACED,
    ShopOrderStatus.CONFIRMED,
    ShopOrderStatus.PACKED,
    ShopOrderStatus.READY_FOR_PICKUP,
    ShopOrderStatus.DISPATCHED,
)
REALIZED_ORDER_STATUSES = (
    ShopOrderStatus.DELIVERED,
    ShopOrderStatus.COMPLETED,
)
SETTLED_POS_REFUND_STATUSES = (
    POSRefundStatus.RECORDED_MANUAL,
    POSRefundStatus.CONFIRMED_EXTERNAL,
)
COMMITTED_PO_STATUSES = (
    PurchaseOrderStatus.APPROVED,
    PurchaseOrderStatus.PARTIALLY_RECEIVED,
    PurchaseOrderStatus.RECEIVED,
    PurchaseOrderStatus.CLOSED_SHORT,
)


def _compute_pos_summary(shop: Shop, branch_ids: list, start_dt, end_dt_exclusive) -> dict:
    if not branch_ids:
        return {
            "completed_sales_count": 0,
            "units_sold": 0,
            "subtotal_amount": "0.00",
            "discount_amount": "0.00",
            "tax_amount": "0.00",
            "completed_sales_amount": "0.00",
            "average_order_value": "0.00",
            "cancelled_sales_count": 0,
            "cancelled_sales_amount": "0.00",
            "open_drafts_count": 0,
            "payment_methods": [],
            "returns": {
                "completed_returns_count": 0,
                "returned_units": 0,
                "restocked_units": 0,
                "approved_refund_amount": "0.00",
                "settled_refund_amount": "0.00",
                "refund_methods": [],
            },
            "_raw_completed_amount": Decimal("0.00"),
            "_raw_settled_refund_amount": Decimal("0.00"),
        }

    sale_agg = (
        POSSale.objects.filter(
            shop=shop,
            branch_id__in=branch_ids,
            status=POSSaleStatus.COMPLETED,
        )
        .annotate(event_ts=Coalesce("completed_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            completed_sales_count=Count("id"),
            subtotal_amount=Coalesce(Sum("subtotal_amount"), ZERO),
            discount_amount=Coalesce(Sum("discount_amount"), ZERO),
            tax_amount=Coalesce(Sum("tax_amount"), ZERO),
            completed_sales_amount=Coalesce(Sum("total_amount"), ZERO),
        )
    )
    units_agg = (
        POSSaleItem.objects.filter(
            sale__shop=shop,
            sale__branch_id__in=branch_ids,
            sale__status=POSSaleStatus.COMPLETED,
        )
        .annotate(event_ts=Coalesce("sale__completed_at", "sale__created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(units_sold=Coalesce(Sum("quantity"), 0))
    )
    cancelled_agg = (
        POSSale.objects.filter(
            shop=shop,
            branch_id__in=branch_ids,
            status=POSSaleStatus.CANCELLED,
        )
        .annotate(event_ts=Coalesce("cancelled_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            cancelled_sales_count=Count("id"),
            cancelled_sales_amount=Coalesce(Sum("total_amount"), ZERO),
        )
    )
    open_drafts_count = POSSale.objects.filter(
        shop=shop,
        branch_id__in=branch_ids,
        status=POSSaleStatus.DRAFT,
    ).count()

    payment_rows = (
        POSPayment.objects.filter(
            shop=shop,
            sale__branch_id__in=branch_ids,
            sale__status=POSSaleStatus.COMPLETED,
            status=POSPaymentStatus.CONFIRMED,
        )
        .annotate(event_ts=Coalesce("sale__completed_at", "sale__created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .values("payment_method")
        .annotate(
            payment_count=Count("id"),
            sale_count=Count("sale_id", distinct=True),
            total_amount=Coalesce(Sum("amount"), ZERO),
        )
        .order_by("payment_method")
    )

    ret_agg = (
        POSReturn.objects.filter(
            shop=shop,
            return_branch_id__in=branch_ids,
            status=POSReturnStatus.COMPLETED,
        )
        .annotate(event_ts=Coalesce("completed_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            completed_returns_count=Count("id"),
            restocked_units=Coalesce(Sum("restock_total_quantity"), 0),
            approved_refund_amount=Coalesce(Sum("approved_refund_amount"), ZERO),
            settled_refund_amount=Coalesce(Sum("settled_refund_amount"), ZERO),
        )
    )
    ret_units_agg = (
        POSReturnItem.objects.filter(
            pos_return__shop=shop,
            pos_return__return_branch_id__in=branch_ids,
            pos_return__status=POSReturnStatus.COMPLETED,
        )
        .annotate(event_ts=Coalesce("pos_return__completed_at", "pos_return__created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(returned_units=Coalesce(Sum("returned_quantity"), 0))
    )
    refund_method_rows = (
        POSRefund.objects.filter(
            shop=shop,
            pos_return__return_branch_id__in=branch_ids,
            pos_return__status=POSReturnStatus.COMPLETED,
            status__in=SETTLED_POS_REFUND_STATUSES,
        )
        .annotate(event_ts=Coalesce("pos_return__completed_at", "pos_return__created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .values("refund_method")
        .annotate(
            refund_count=Count("id"),
            total_amount=Coalesce(Sum("amount"), ZERO),
        )
        .order_by("refund_method")
    )

    completed_count = sale_agg["completed_sales_count"]
    completed_amount = sale_agg["completed_sales_amount"]
    avg_order = (completed_amount / completed_count) if completed_count else Decimal("0.00")

    return {
        "completed_sales_count": completed_count,
        "units_sold": units_agg["units_sold"],
        "subtotal_amount": decimal_to_str(sale_agg["subtotal_amount"]),
        "discount_amount": decimal_to_str(sale_agg["discount_amount"]),
        "tax_amount": decimal_to_str(sale_agg["tax_amount"]),
        "completed_sales_amount": decimal_to_str(completed_amount),
        "average_order_value": decimal_to_str(avg_order),
        "cancelled_sales_count": cancelled_agg["cancelled_sales_count"],
        "cancelled_sales_amount": decimal_to_str(cancelled_agg["cancelled_sales_amount"]),
        "open_drafts_count": open_drafts_count,
        "payment_methods": [
            {
                "payment_method": r["payment_method"],
                "payment_count": r["payment_count"],
                "sale_count": r["sale_count"],
                "total_amount": decimal_to_str(r["total_amount"]),
            }
            for r in payment_rows
        ],
        "returns": {
            "completed_returns_count": ret_agg["completed_returns_count"],
            "returned_units": ret_units_agg["returned_units"],
            "restocked_units": ret_agg["restocked_units"],
            "approved_refund_amount": decimal_to_str(ret_agg["approved_refund_amount"]),
            "settled_refund_amount": decimal_to_str(ret_agg["settled_refund_amount"]),
            "refund_methods": [
                {
                    "refund_method": r["refund_method"],
                    "refund_count": r["refund_count"],
                    "total_amount": decimal_to_str(r["total_amount"]),
                }
                for r in refund_method_rows
            ],
        },
        "_raw_completed_amount": completed_amount,
        "_raw_settled_refund_amount": ret_agg["settled_refund_amount"],
    }


def _compute_marketplace_summary(
    shop: Shop,
    branch_ids: list,
    start_dt,
    end_dt_exclusive,
    *,
    can_view_cost_data: bool,
) -> dict:
    if not branch_ids:
        result = {
            "total_orders_count": 0,
            "non_cancelled_orders_count": 0,
            "non_cancelled_orders_amount": "0.00",
            "delivered_completed_orders_count": 0,
            "delivered_completed_orders_amount": "0.00",
            "open_orders_count": 0,
            "cancelled_orders_count": 0,
            "cancelled_orders_amount": "0.00",
            "units_sold": 0,
            "average_order_value": "0.00",
            "payment_methods": [],
            "fulfillment_types": [],
            "refunds": {
                "processed_refunds_count": 0,
                "processed_refund_amount": "0.00",
                "pending_refunds_count": 0,
            },
            "allocations": None,
            "_raw_non_cancelled_amount": Decimal("0.00"),
            "_raw_realized_amount": Decimal("0.00"),
            "_raw_refund_amount": Decimal("0.00"),
            "_raw_non_cancelled_refund_amount": Decimal("0.00"),
        }
        return result

    orders_in_range = ShopOrder.objects.filter(
        shop=shop,
        fulfillment_branch_id__in=branch_ids,
        created_at__gte=start_dt,
        created_at__lt=end_dt_exclusive,
    )
    non_cancelled_filter = ~Q(status__in=CANCELLED_ORDER_STATUSES)
    realized_filter = Q(status__in=REALIZED_ORDER_STATUSES)
    cancelled_filter = Q(status__in=CANCELLED_ORDER_STATUSES)
    open_filter = Q(status__in=OPEN_ORDER_STATUSES)

    order_agg = orders_in_range.aggregate(
        total_orders_count=Count("id"),
        non_cancelled_orders_count=Count("id", filter=non_cancelled_filter),
        non_cancelled_orders_amount=Coalesce(Sum("total_amount", filter=non_cancelled_filter), ZERO),
        delivered_completed_orders_count=Count("id", filter=realized_filter),
        delivered_completed_orders_amount=Coalesce(Sum("total_amount", filter=realized_filter), ZERO),
        open_orders_count=Count("id", filter=open_filter),
        cancelled_orders_count=Count("id", filter=cancelled_filter),
        cancelled_orders_amount=Coalesce(Sum("total_amount", filter=cancelled_filter), ZERO),
    )

    units_agg = (
        ShopOrderItem.objects.filter(
            shop_order__shop=shop,
            shop_order__fulfillment_branch_id__in=branch_ids,
            shop_order__created_at__gte=start_dt,
            shop_order__created_at__lt=end_dt_exclusive,
        )
        .exclude(shop_order__status__in=CANCELLED_ORDER_STATUSES)
        .aggregate(units_sold=Coalesce(Sum("quantity"), 0))
    )

    non_cancelled_qs = orders_in_range.exclude(status__in=CANCELLED_ORDER_STATUSES)
    payment_method_rows = (
        non_cancelled_qs.values("payment_method")
        .annotate(
            order_count=Count("id"),
            total_amount=Coalesce(Sum("total_amount"), ZERO),
        )
        .order_by("payment_method")
    )
    fulfillment_rows = (
        non_cancelled_qs.values("fulfillment_type")
        .annotate(
            order_count=Count("id"),
            total_amount=Coalesce(Sum("total_amount"), ZERO),
        )
        .order_by("fulfillment_type")
    )

    processed_refund_agg = (
        MarketplaceRefund.objects.filter(
            shop=shop,
            shop_order__fulfillment_branch_id__in=branch_ids,
            status=MarketplaceRefundStatus.PROCESSED,
        )
        .annotate(event_ts=Coalesce("processed_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            processed_refunds_count=Count("id"),
            processed_refund_amount=Coalesce(Sum("amount"), ZERO),
            non_cancelled_order_refund_amount=Coalesce(
                Sum("amount", filter=~Q(shop_order__status__in=CANCELLED_ORDER_STATUSES)),
                ZERO,
            ),
        )
    )
    pending_refunds_count = MarketplaceRefund.objects.filter(
        shop=shop,
        shop_order__fulfillment_branch_id__in=branch_ids,
        status__in=[
            MarketplaceRefundStatus.REQUESTED,
            MarketplaceRefundStatus.APPROVED,
            MarketplaceRefundStatus.INITIATED,
        ],
    ).count()

    non_cancelled_count = order_agg["non_cancelled_orders_count"]
    non_cancelled_amount = order_agg["non_cancelled_orders_amount"]
    avg_order = (non_cancelled_amount / non_cancelled_count) if non_cancelled_count else Decimal("0.00")

    payload = {
        "total_orders_count": order_agg["total_orders_count"],
        "non_cancelled_orders_count": non_cancelled_count,
        "non_cancelled_orders_amount": decimal_to_str(non_cancelled_amount),
        "delivered_completed_orders_count": order_agg["delivered_completed_orders_count"],
        "delivered_completed_orders_amount": decimal_to_str(
            order_agg["delivered_completed_orders_amount"]
        ),
        "open_orders_count": order_agg["open_orders_count"],
        "cancelled_orders_count": order_agg["cancelled_orders_count"],
        "cancelled_orders_amount": decimal_to_str(order_agg["cancelled_orders_amount"]),
        "units_sold": units_agg["units_sold"],
        "average_order_value": decimal_to_str(avg_order),
        "payment_methods": [
            {
                "payment_method": r["payment_method"],
                "order_count": r["order_count"],
                "total_amount": decimal_to_str(r["total_amount"]),
            }
            for r in payment_method_rows
        ],
        "fulfillment_types": [
            {
                "fulfillment_type": r["fulfillment_type"],
                "order_count": r["order_count"],
                "total_amount": decimal_to_str(r["total_amount"]),
            }
            for r in fulfillment_rows
        ],
        "refunds": {
            "processed_refunds_count": processed_refund_agg["processed_refunds_count"],
            "processed_refund_amount": decimal_to_str(
                processed_refund_agg["processed_refund_amount"]
            ),
            "pending_refunds_count": pending_refunds_count,
        },
        "_raw_non_cancelled_amount": non_cancelled_amount,
        "_raw_realized_amount": order_agg["delivered_completed_orders_amount"],
        "_raw_refund_amount": processed_refund_agg["processed_refund_amount"],
        "_raw_non_cancelled_refund_amount": processed_refund_agg["non_cancelled_order_refund_amount"],
    }

    if can_view_cost_data:
        alloc_agg = (
            ShopPaymentAllocation.objects.filter(
                shop=shop,
                shop_order__fulfillment_branch_id__in=branch_ids,
            )
            .exclude(status=ShopAllocationStatus.PENDING)
            .annotate(event_ts=Coalesce("allocated_at", "created_at"))
            .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
            .aggregate(
                allocations_count=Count("id"),
                gross_allocated_amount=Coalesce(Sum("gross_amount"), ZERO),
                platform_fee_amount=Coalesce(Sum("platform_fee_amount"), ZERO),
                net_seller_amount=Coalesce(Sum("net_seller_amount"), ZERO),
                refunded_amount=Coalesce(Sum("refunded_amount"), ZERO),
            )
        )
        payload["allocations"] = {
            "allocations_count": alloc_agg["allocations_count"],
            "gross_allocated_amount": decimal_to_str(alloc_agg["gross_allocated_amount"]),
            "platform_fee_amount": decimal_to_str(alloc_agg["platform_fee_amount"]),
            "net_seller_amount": decimal_to_str(alloc_agg["net_seller_amount"]),
            "refunded_amount": decimal_to_str(alloc_agg["refunded_amount"]),
        }
    else:
        payload["allocations"] = None

    return payload


def _compute_daily_sales_trend(
    shop: Shop,
    branch_ids: list,
    date_from,
    date_to,
    start_dt,
    end_dt_exclusive,
) -> list[dict]:
    buckets = defaultdict(
        lambda: {
            "pos_sales_count": 0,
            "pos_sales_amount": Decimal("0.00"),
            "marketplace_orders_count": 0,
            "marketplace_orders_amount": Decimal("0.00"),
            "pos_refund_amount": Decimal("0.00"),
            "marketplace_refund_amount": Decimal("0.00"),
            "marketplace_non_cancelled_refund_amount": Decimal("0.00"),
        }
    )

    if branch_ids:
        pos_daily = (
            POSSale.objects.filter(
                shop=shop,
                branch_id__in=branch_ids,
                status=POSSaleStatus.COMPLETED,
            )
            .annotate(event_ts=Coalesce("completed_at", "created_at"))
            .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
            .annotate(day=TruncDate("event_ts", tzinfo=IST_TZ))
            .values("day")
            .annotate(count=Count("id"), amount=Coalesce(Sum("total_amount"), ZERO))
        )
        for row in pos_daily:
            b = buckets[row["day"]]
            b["pos_sales_count"] = row["count"]
            b["pos_sales_amount"] = row["amount"]

        mkt_daily = (
            ShopOrder.objects.filter(
                shop=shop,
                fulfillment_branch_id__in=branch_ids,
                created_at__gte=start_dt,
                created_at__lt=end_dt_exclusive,
            )
            .exclude(status__in=CANCELLED_ORDER_STATUSES)
            .annotate(day=TruncDate("created_at", tzinfo=IST_TZ))
            .values("day")
            .annotate(count=Count("id"), amount=Coalesce(Sum("total_amount"), ZERO))
        )
        for row in mkt_daily:
            b = buckets[row["day"]]
            b["marketplace_orders_count"] = row["count"]
            b["marketplace_orders_amount"] = row["amount"]

        pos_ret_daily = (
            POSReturn.objects.filter(
                shop=shop,
                return_branch_id__in=branch_ids,
                status=POSReturnStatus.COMPLETED,
            )
            .annotate(event_ts=Coalesce("completed_at", "created_at"))
            .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
            .annotate(day=TruncDate("event_ts", tzinfo=IST_TZ))
            .values("day")
            .annotate(amount=Coalesce(Sum("settled_refund_amount"), ZERO))
        )
        for row in pos_ret_daily:
            buckets[row["day"]]["pos_refund_amount"] = row["amount"]

        mkt_ref_daily = (
            MarketplaceRefund.objects.filter(
                shop=shop,
                shop_order__fulfillment_branch_id__in=branch_ids,
                status=MarketplaceRefundStatus.PROCESSED,
            )
            .annotate(event_ts=Coalesce("processed_at", "created_at"))
            .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
            .annotate(day=TruncDate("event_ts", tzinfo=IST_TZ))
            .values("day")
            .annotate(
                refund_total=Coalesce(Sum("amount"), ZERO),
                non_cancelled_refund_total=Coalesce(
                    Sum("amount", filter=~Q(shop_order__status__in=CANCELLED_ORDER_STATUSES)),
                    ZERO,
                ),
            )
        )
        for row in mkt_ref_daily:
            buckets[row["day"]]["marketplace_refund_amount"] = row["refund_total"]
            buckets[row["day"]]["marketplace_non_cancelled_refund_amount"] = row[
                "non_cancelled_refund_total"
            ]

    series = []
    current = date_from
    while current <= date_to:
        b = buckets[current]
        gross = b["pos_sales_amount"] + b["marketplace_orders_amount"]
        refunds = b["pos_refund_amount"] + b["marketplace_refund_amount"]
        deductible_refunds = b["pos_refund_amount"] + b["marketplace_non_cancelled_refund_amount"]
        series.append(
            {
                "date": current.isoformat(),
                "pos_sales_count": b["pos_sales_count"],
                "pos_sales_amount": decimal_to_str(b["pos_sales_amount"]),
                "marketplace_orders_count": b["marketplace_orders_count"],
                "marketplace_orders_amount": decimal_to_str(b["marketplace_orders_amount"]),
                "gross_sales_amount": decimal_to_str(gross),
                "refunds_amount": decimal_to_str(refunds),
                "net_sales_amount": decimal_to_str(gross - deductible_refunds),
            }
        )
        current += timedelta(days=1)
    return series


def _compute_top_products(
    shop: Shop,
    branch_ids: list,
    start_dt,
    end_dt_exclusive,
    *,
    limit: int,
) -> list[dict]:
    if not branch_ids:
        return []

    combined = {}

    def _entry(variant_id):
        if variant_id not in combined:
            combined[variant_id] = {
                "pos_units_sold": 0,
                "pos_revenue": Decimal("0.00"),
                "marketplace_units_sold": 0,
                "marketplace_revenue": Decimal("0.00"),
            }
        return combined[variant_id]

    pos_rows = (
        POSSaleItem.objects.filter(
            sale__shop=shop,
            sale__branch_id__in=branch_ids,
            sale__status=POSSaleStatus.COMPLETED,
        )
        .annotate(event_ts=Coalesce("sale__completed_at", "sale__created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .values("variant_id")
        .annotate(units=Coalesce(Sum("quantity"), 0), revenue=Coalesce(Sum("line_total"), ZERO))
    )
    for row in pos_rows:
        item = _entry(row["variant_id"])
        item["pos_units_sold"] += row["units"]
        item["pos_revenue"] += row["revenue"]

    mkt_rows = (
        ShopOrderItem.objects.filter(
            shop_order__shop=shop,
            shop_order__fulfillment_branch_id__in=branch_ids,
            shop_order__created_at__gte=start_dt,
            shop_order__created_at__lt=end_dt_exclusive,
        )
        .exclude(shop_order__status__in=CANCELLED_ORDER_STATUSES)
        .values("variant_id")
        .annotate(units=Coalesce(Sum("quantity"), 0), revenue=Coalesce(Sum("line_total"), ZERO))
    )
    for row in mkt_rows:
        item = _entry(row["variant_id"])
        item["marketplace_units_sold"] += row["units"]
        item["marketplace_revenue"] += row["revenue"]

    if not combined:
        return []

    variants_map = (
        ProductVariant.objects.filter(shop=shop, id__in=list(combined.keys()))
        .select_related("product", "product__category")
        .in_bulk()
    )

    ranked = []
    for variant_id, metrics in combined.items():
        variant = variants_map.get(variant_id)
        if not variant:
            continue
        total_units = metrics["pos_units_sold"] + metrics["marketplace_units_sold"]
        total_revenue = metrics["pos_revenue"] + metrics["marketplace_revenue"]
        ranked.append(
            {
                "variant_id": str(variant.id),
                "product_id": str(variant.product_id),
                "product_code": variant.product.product_code,
                "product_name": variant.product.name,
                "category_name": variant.product.category.name if variant.product.category_id else None,
                "sku": variant.sku,
                "size": variant.size,
                "color": variant.color,
                "pos_units_sold": metrics["pos_units_sold"],
                "marketplace_units_sold": metrics["marketplace_units_sold"],
                "total_units_sold": total_units,
                "pos_revenue_amount": decimal_to_str(metrics["pos_revenue"]),
                "marketplace_revenue_amount": decimal_to_str(metrics["marketplace_revenue"]),
                "total_revenue_amount": decimal_to_str(total_revenue),
                "_sort_rev": total_revenue,
                "_sort_units": total_units,
            }
        )

    ranked.sort(key=lambda r: (-r["_sort_rev"], -r["_sort_units"], r["sku"]))
    trimmed = ranked[:limit]
    for item in trimmed:
        item.pop("_sort_rev", None)
        item.pop("_sort_units", None)
    return trimmed


def _compute_inventory_analytics(
    shop: Shop,
    branch_ids: list,
    *,
    low_stock_threshold: int,
    can_view_cost_data: bool,
    item_limit: int = 25,
    include_all_rows: bool = False,
) -> tuple[dict, list[dict]]:
    variants_qs = ProductVariant.objects.filter(shop=shop).select_related(
        "product", "product__category"
    )

    if branch_ids:
        inv_base = BranchInventory.objects.filter(
            shop=shop,
            variant_id=OuterRef("pk"),
            branch_id__in=branch_ids,
        ).values("variant_id")
        on_hand_subq = inv_base.annotate(total=Sum("on_hand")).values("total")[:1]
        reserved_subq = inv_base.annotate(total=Sum("reserved")).values("total")[:1]
        variants_qs = variants_qs.annotate(
            on_hand_qty=Coalesce(Subquery(on_hand_subq, output_field=IntegerField()), Value(0)),
            reserved_qty=Coalesce(Subquery(reserved_subq, output_field=IntegerField()), Value(0)),
        )
    else:
        variants_qs = variants_qs.annotate(
            on_hand_qty=Value(0, output_field=IntegerField()),
            reserved_qty=Value(0, output_field=IntegerField()),
        )

    variants_qs = variants_qs.annotate(
        available_qty=F("on_hand_qty") - F("reserved_qty"),
        effective_retail_price=Coalesce(
            "price_override",
            "product__base_price",
            ZERO,
            output_field=DecimalField(max_digits=12, decimal_places=2),
        ),
    ).filter(Q(product__status=ProductStatus.ACTIVE, is_active=True) | Q(on_hand_qty__gt=0))

    value_fields = [
        "id",
        "sku",
        "size",
        "color",
        "product_id",
        "product__product_code",
        "product__name",
        "product__category__name",
        "on_hand_qty",
        "reserved_qty",
        "available_qty",
        "effective_retail_price",
    ]

    if can_view_cost_data:
        supplier_cost_subq = (
            SupplierProduct.objects.filter(
                shop=shop,
                variant_id=OuterRef("pk"),
                is_active=True,
                last_cost_price__isnull=False,
            )
            .order_by("-is_preferred", "-updated_at")
            .values("last_cost_price")[:1]
        )
        po_cost_subq = (
            PurchaseOrderItem.objects.filter(
                purchase_order__shop=shop,
                purchase_order__status__in=COMMITTED_PO_STATUSES,
                variant_id=OuterRef("pk"),
            )
            .order_by("-purchase_order__created_at", "-id")
            .values("unit_cost")[:1]
        )
        variants_qs = variants_qs.annotate(
            estimated_unit_cost=Coalesce(
                Subquery(supplier_cost_subq, output_field=DecimalField(max_digits=12, decimal_places=2)),
                Subquery(po_cost_subq, output_field=DecimalField(max_digits=12, decimal_places=2)),
            )
        )
        value_fields.append("estimated_unit_cost")

    rows = list(variants_qs.values(*value_fields).order_by("available_qty", "sku", "id"))

    total_tracked = len(rows)
    total_on_hand = 0
    total_reserved = 0
    total_available = 0
    in_stock_count = 0
    low_stock_count = 0
    out_of_stock_count = 0
    retail_valuation = Decimal("0.00")
    cost_valuation = Decimal("0.00")
    costed_variants_count = 0
    uncosted_on_hand_units = 0

    low_or_out_items = []
    all_serialized_rows = []

    for row in rows:
        on_hand = int(row["on_hand_qty"] or 0)
        reserved = int(row["reserved_qty"] or 0)
        available = int(row["available_qty"] or 0)
        retail_price = row["effective_retail_price"] or Decimal("0.00")

        total_on_hand += on_hand
        total_reserved += reserved
        total_available += available
        retail_valuation += retail_price * on_hand

        if available <= 0:
            out_of_stock_count += 1
            stock_state = "OUT_OF_STOCK"
        elif available <= low_stock_threshold:
            low_stock_count += 1
            stock_state = "LOW_STOCK"
        else:
            in_stock_count += 1
            stock_state = "IN_STOCK"

        item_payload = {
            "variant_id": str(row["id"]),
            "product_id": str(row["product_id"]),
            "product_code": row["product__product_code"],
            "product_name": row["product__name"],
            "category_name": row["product__category__name"],
            "sku": row["sku"],
            "size": row["size"],
            "color": row["color"],
            "on_hand": on_hand,
            "reserved": reserved,
            "available": available,
            "stock_state": stock_state,
            "retail_unit_price": decimal_to_str(retail_price),
            "retail_valuation_amount": decimal_to_str(retail_price * on_hand),
        }

        if can_view_cost_data:
            unit_cost = row.get("estimated_unit_cost")
            if unit_cost is not None:
                costed_variants_count += 1
                item_cost_val = unit_cost * on_hand
                cost_valuation += item_cost_val
                item_payload["estimated_unit_cost"] = decimal_to_str(unit_cost)
                item_payload["cost_valuation_amount"] = decimal_to_str(item_cost_val)
            else:
                uncosted_on_hand_units += on_hand
                item_payload["estimated_unit_cost"] = None
                item_payload["cost_valuation_amount"] = None

        if available <= low_stock_threshold and len(low_or_out_items) < item_limit:
            low_or_out_items.append(item_payload)

        if include_all_rows and len(all_serialized_rows) < MAX_CSV_ROWS:
            all_serialized_rows.append(item_payload)

    summary = {
        "low_stock_threshold": low_stock_threshold,
        "total_tracked_variants": total_tracked,
        "total_on_hand_units": total_on_hand,
        "total_reserved_units": total_reserved,
        "total_available_units": total_available,
        "in_stock_variants_count": in_stock_count,
        "low_stock_variants_count": low_stock_count,
        "out_of_stock_variants_count": out_of_stock_count,
        "retail_valuation_amount": decimal_to_str(retail_valuation),
        "cost_valuation_amount": decimal_to_str(cost_valuation) if can_view_cost_data else None,
        "costed_variants_count": costed_variants_count if can_view_cost_data else None,
        "uncosted_on_hand_units": uncosted_on_hand_units if can_view_cost_data else None,
        "low_stock_items": low_or_out_items,
    }
    return summary, all_serialized_rows


def _compute_stock_movements_summary(shop: Shop, branch_ids: list, start_dt, end_dt_exclusive) -> dict:
    if not branch_ids:
        return {
            "total_movements_count": 0,
            "total_inflow_units": 0,
            "total_outflow_units": 0,
            "net_quantity_delta": 0,
            "by_type": [],
        }

    rows = (
        StockMovement.objects.filter(
            shop=shop,
            branch_id__in=branch_ids,
            created_at__gte=start_dt,
            created_at__lt=end_dt_exclusive,
        )
        .values("movement_type")
        .annotate(
            movement_count=Count("id"),
            net_quantity_delta=Coalesce(Sum("quantity_delta"), 0),
            inflow_units=Coalesce(
                Sum(
                    Case(
                        When(movement_type__in=INFLOW_MOVEMENT_TYPES, then=Abs("quantity_delta")),
                        default=Value(0),
                        output_field=IntegerField(),
                    )
                ),
                0,
            ),
            outflow_units=Coalesce(
                Sum(
                    Case(
                        When(movement_type__in=OUTFLOW_MOVEMENT_TYPES, then=Abs("quantity_delta")),
                        default=Value(0),
                        output_field=IntegerField(),
                    )
                ),
                0,
            ),
        )
        .order_by("movement_type")
    )

    by_type = []
    total_count = 0
    total_inflow = 0
    total_outflow = 0
    net_delta = 0

    for r in rows:
        total_count += r["movement_count"]
        total_inflow += r["inflow_units"]
        total_outflow += r["outflow_units"]
        net_delta += r["net_quantity_delta"]
        by_type.append(
            {
                "movement_type": r["movement_type"],
                "movement_count": r["movement_count"],
                "inflow_units": r["inflow_units"],
                "outflow_units": r["outflow_units"],
                "net_quantity_delta": r["net_quantity_delta"],
            }
        )

    return {
        "total_movements_count": total_count,
        "total_inflow_units": total_inflow,
        "total_outflow_units": total_outflow,
        "net_quantity_delta": net_delta,
        "by_type": by_type,
    }


def _compute_purchasing_summary(shop: Shop, branch_ids: list, start_dt, end_dt_exclusive) -> dict:
    if not branch_ids:
        return {
            "total_purchase_orders_count": 0,
            "committed_purchase_orders_count": 0,
            "committed_spend_amount": "0.00",
            "received_purchase_orders_count": 0,
            "received_po_spend_amount": "0.00",
            "cancelled_purchase_orders_count": 0,
            "receipts_accepted_units": 0,
            "receipts_accepted_value_amount": "0.00",
            "by_status": [],
        }

    po_qs = PurchaseOrder.objects.filter(
        shop=shop,
        destination_branch_id__in=branch_ids,
        created_at__gte=start_dt,
        created_at__lt=end_dt_exclusive,
    )
    po_agg = po_qs.aggregate(
        total_purchase_orders_count=Count("id"),
        committed_purchase_orders_count=Count("id", filter=Q(status__in=COMMITTED_PO_STATUSES)),
        committed_spend_amount=Coalesce(Sum("total_amount", filter=Q(status__in=COMMITTED_PO_STATUSES)), ZERO),
        received_purchase_orders_count=Count("id", filter=Q(status=PurchaseOrderStatus.RECEIVED)),
        received_po_spend_amount=Coalesce(
            Sum("total_amount", filter=Q(status=PurchaseOrderStatus.RECEIVED)), ZERO
        ),
        cancelled_purchase_orders_count=Count("id", filter=Q(status=PurchaseOrderStatus.CANCELLED)),
    )
    by_status_rows = (
        po_qs.values("status")
        .annotate(po_count=Count("id"), total_amount=Coalesce(Sum("total_amount"), ZERO))
        .order_by("status")
    )

    line_value_expr = ExpressionWrapper(
        F("accepted_quantity") * F("unit_cost_snapshot"),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    grn_agg = PurchaseReceiptItem.objects.filter(
        receipt__shop=shop,
        receipt__branch_id__in=branch_ids,
        receipt__received_at__gte=start_dt,
        receipt__received_at__lt=end_dt_exclusive,
    ).aggregate(
        receipts_accepted_units=Coalesce(Sum("accepted_quantity"), 0),
        receipts_accepted_value_amount=Coalesce(Sum(line_value_expr), ZERO),
    )

    return {
        "total_purchase_orders_count": po_agg["total_purchase_orders_count"],
        "committed_purchase_orders_count": po_agg["committed_purchase_orders_count"],
        "committed_spend_amount": decimal_to_str(po_agg["committed_spend_amount"]),
        "received_purchase_orders_count": po_agg["received_purchase_orders_count"],
        "received_po_spend_amount": decimal_to_str(po_agg["received_po_spend_amount"]),
        "cancelled_purchase_orders_count": po_agg["cancelled_purchase_orders_count"],
        "receipts_accepted_units": grn_agg["receipts_accepted_units"],
        "receipts_accepted_value_amount": decimal_to_str(grn_agg["receipts_accepted_value_amount"]),
        "by_status": [
            {
                "status": r["status"],
                "po_count": r["po_count"],
                "total_amount": decimal_to_str(r["total_amount"]),
            }
            for r in by_status_rows
        ],
    }


def get_shop_analytics(
    shop: Shop,
    *,
    scope: dict,
    date_range: dict,
    low_stock_threshold: int = 5,
    top_limit: int = 10,
) -> dict:
    """Compute complete role- and branch-scoped shop analytics payload."""
    branch_ids = scope["effective_branch_ids"]
    can_view_cost_data = scope["can_view_cost_data"]
    start_dt = date_range["start_dt"]
    end_dt_exclusive = date_range["end_dt_exclusive"]
    selected_branch = scope["selected_branch"]

    pos_summary = _compute_pos_summary(shop, branch_ids, start_dt, end_dt_exclusive)
    mkt_summary = _compute_marketplace_summary(
        shop,
        branch_ids,
        start_dt,
        end_dt_exclusive,
        can_view_cost_data=can_view_cost_data,
    )

    pos_gross = pos_summary.pop("_raw_completed_amount")
    pos_refunds = pos_summary.pop("_raw_settled_refund_amount")
    mkt_gross = mkt_summary.pop("_raw_non_cancelled_amount")
    mkt_realized = mkt_summary.pop("_raw_realized_amount")
    mkt_refunds = mkt_summary.pop("_raw_refund_amount")
    mkt_deductible_refunds = mkt_summary.pop("_raw_non_cancelled_refund_amount")

    gross_sales = pos_gross + mkt_gross
    realized_sales = pos_gross + mkt_realized
    total_refunds = pos_refunds + mkt_refunds
    net_sales = gross_sales - (pos_refunds + mkt_deductible_refunds)
    total_tx = pos_summary["completed_sales_count"] + mkt_summary["non_cancelled_orders_count"]

    daily_trend = _compute_daily_sales_trend(
        shop,
        branch_ids,
        date_range["date_from"],
        date_range["date_to"],
        start_dt,
        end_dt_exclusive,
    )
    top_products = _compute_top_products(
        shop,
        branch_ids,
        start_dt,
        end_dt_exclusive,
        limit=top_limit,
    )
    inventory_summary, _ = _compute_inventory_analytics(
        shop,
        branch_ids,
        low_stock_threshold=low_stock_threshold,
        can_view_cost_data=can_view_cost_data,
    )
    stock_movements = _compute_stock_movements_summary(shop, branch_ids, start_dt, end_dt_exclusive)
    purchasing = (
        _compute_purchasing_summary(shop, branch_ids, start_dt, end_dt_exclusive)
        if can_view_cost_data
        else None
    )

    return {
        "shop": {
            "id": str(shop.id),
            "name": shop.name,
            "code": shop.code,
            "status": shop.status,
            "currency": shop.currency,
        },
        "scope": {
            "branch_id": str(selected_branch.id) if selected_branch else None,
            "branch_name": selected_branch.name if selected_branch else None,
            "permitted_branch_count": len(branch_ids),
            "can_view_cost_data": can_view_cost_data,
        },
        "period": {
            "date_from": date_range["date_from"].isoformat(),
            "date_to": date_range["date_to"].isoformat(),
            "span_days": date_range["span_days"],
            "timezone": date_range["timezone"],
        },
        "overview": {
            "gross_sales_amount": decimal_to_str(gross_sales),
            "realized_sales_amount": decimal_to_str(realized_sales),
            "total_refunds_amount": decimal_to_str(total_refunds),
            "net_sales_amount": decimal_to_str(net_sales),
            "total_transactions_count": total_tx,
            "total_units_sold": pos_summary["units_sold"] + mkt_summary["units_sold"],
            "pos_share_pct": (
                round(float((pos_gross / gross_sales) * Decimal("100")), 2)
                if gross_sales > 0
                else 0.0
            ),
            "marketplace_share_pct": (
                round(float((mkt_gross / gross_sales) * Decimal("100")), 2)
                if gross_sales > 0
                else 0.0
            ),
        },
        "pos": pos_summary,
        "marketplace": mkt_summary,
        "daily_sales_trend": daily_trend,
        "top_products": top_products,
        "inventory": inventory_summary,
        "stock_movements": stock_movements,
        "purchasing": purchasing,
    }


def build_shop_csv_dataset(
    shop: Shop,
    *,
    scope: dict,
    date_range: dict,
    report_type: str,
    low_stock_threshold: int = 5,
    top_limit: int = 100,
) -> tuple[str, list[str], list[list]]:
    """Build CSV filename, headers, and rows for authorized shop analytics export."""
    branch_ids = scope["effective_branch_ids"]
    can_view_cost_data = scope["can_view_cost_data"]
    start_dt = date_range["start_dt"]
    end_dt_exclusive = date_range["end_dt_exclusive"]
    suffix = f"{shop.code}_{date_range['date_from'].isoformat()}_{date_range['date_to'].isoformat()}"

    if report_type == "sales_daily":
        trend = _compute_daily_sales_trend(
            shop,
            branch_ids,
            date_range["date_from"],
            date_range["date_to"],
            start_dt,
            end_dt_exclusive,
        )
        headers = [
            "date",
            "pos_sales_count",
            "pos_sales_amount",
            "marketplace_orders_count",
            "marketplace_orders_amount",
            "gross_sales_amount",
            "refunds_amount",
            "net_sales_amount",
        ]
        rows = [[row[h] for h in headers] for row in trend[:MAX_CSV_ROWS]]
        return f"shop_{suffix}_sales_daily.csv", headers, rows

    if report_type == "top_products":
        top = _compute_top_products(
            shop,
            branch_ids,
            start_dt,
            end_dt_exclusive,
            limit=min(top_limit, MAX_CSV_ROWS),
        )
        headers = [
            "sku",
            "product_code",
            "product_name",
            "category_name",
            "size",
            "color",
            "pos_units_sold",
            "marketplace_units_sold",
            "total_units_sold",
            "pos_revenue_amount",
            "marketplace_revenue_amount",
            "total_revenue_amount",
        ]
        rows = [[row.get(h, "") for h in headers] for row in top]
        return f"shop_{suffix}_top_products.csv", headers, rows

    if report_type == "inventory":
        _, all_rows = _compute_inventory_analytics(
            shop,
            branch_ids,
            low_stock_threshold=low_stock_threshold,
            can_view_cost_data=can_view_cost_data,
            include_all_rows=True,
        )
        headers = [
            "sku",
            "product_code",
            "product_name",
            "category_name",
            "size",
            "color",
            "on_hand",
            "reserved",
            "available",
            "stock_state",
            "retail_unit_price",
            "retail_valuation_amount",
        ]
        if can_view_cost_data:
            headers.extend(["estimated_unit_cost", "cost_valuation_amount"])
        rows = [[row.get(h, "") for h in headers] for row in all_rows]
        return f"shop_{suffix}_inventory.csv", headers, rows

    if report_type == "stock_movements":
        mv_summary = _compute_stock_movements_summary(shop, branch_ids, start_dt, end_dt_exclusive)
        headers = [
            "movement_type",
            "movement_count",
            "inflow_units",
            "outflow_units",
            "net_quantity_delta",
        ]
        rows = [[row[h] for h in headers] for row in mv_summary["by_type"]]
        return f"shop_{suffix}_stock_movements.csv", headers, rows

    if report_type == "purchasing":
        po_summary = _compute_purchasing_summary(shop, branch_ids, start_dt, end_dt_exclusive)
        headers = ["status", "po_count", "total_amount"]
        rows = [[row[h] for h in headers] for row in po_summary["by_status"]]
        return f"shop_{suffix}_purchasing.csv", headers, rows

    raise ValueError(f"Unsupported shop analytics export report_type: {report_type}")
