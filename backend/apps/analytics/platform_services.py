from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncDate

from apps.malls.models import Mall, MallLeaseStatus, MallStatus
from apps.orders.models import ShopOrder, ShopOrderStatus
from apps.organizations.models import Organization
from apps.payments.models import (
    LedgerAccountCode,
    LedgerDirection,
    LedgerEntry,
    MarketplacePayment,
    MarketplacePaymentStatus,
    MarketplaceRefund,
    MarketplaceRefundStatus,
    ShopAllocationStatus,
    ShopPaymentAllocation,
)
from apps.shops.models import Shop, ShopStatus
from apps.subscriptions.models import (
    OPEN_SUBSCRIPTION_STATUSES,
    OrganizationSubscription,
    SubscriptionPlan,
    SubscriptionStatus,
)

from .csv_utils import MAX_CSV_ROWS
from .query_params import IST_TZ, decimal_to_str

ZERO = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))
CANCELLED_ORDER_STATUSES = (
    ShopOrderStatus.CANCELLED_BY_BUYER,
    ShopOrderStatus.CANCELLED_BY_SELLER,
)
REALIZED_ORDER_STATUSES = (
    ShopOrderStatus.DELIVERED,
    ShopOrderStatus.COMPLETED,
)
CAPTURED_PAYMENT_STATUSES = (
    MarketplacePaymentStatus.CAPTURED,
    MarketplacePaymentStatus.PARTIALLY_REFUNDED,
    MarketplacePaymentStatus.REFUNDED,
)


def _compute_daily_growth_and_gmv(date_from, date_to, start_dt, end_dt_exclusive) -> list[dict]:
    buckets = defaultdict(
        lambda: {
            "new_organizations": 0,
            "new_shops": 0,
            "new_malls": 0,
            "non_cancelled_orders_count": 0,
            "non_cancelled_gmv": Decimal("0.00"),
            "processed_refund_amount": Decimal("0.00"),
        }
    )

    for row in (
        Organization.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        .annotate(day=TruncDate("created_at", tzinfo=IST_TZ))
        .values("day")
        .annotate(c=Count("id"))
    ):
        buckets[row["day"]]["new_organizations"] = row["c"]

    for row in (
        Shop.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        .annotate(day=TruncDate("created_at", tzinfo=IST_TZ))
        .values("day")
        .annotate(c=Count("id"))
    ):
        buckets[row["day"]]["new_shops"] = row["c"]

    for row in (
        Mall.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        .annotate(day=TruncDate("created_at", tzinfo=IST_TZ))
        .values("day")
        .annotate(c=Count("id"))
    ):
        buckets[row["day"]]["new_malls"] = row["c"]

    for row in (
        ShopOrder.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        .exclude(status__in=CANCELLED_ORDER_STATUSES)
        .annotate(day=TruncDate("created_at", tzinfo=IST_TZ))
        .values("day")
        .annotate(c=Count("id"), total=Coalesce(Sum("total_amount"), ZERO))
    ):
        buckets[row["day"]]["non_cancelled_orders_count"] = row["c"]
        buckets[row["day"]]["non_cancelled_gmv"] = row["total"]

    for row in (
        MarketplaceRefund.objects.filter(status=MarketplaceRefundStatus.PROCESSED)
        .annotate(event_ts=Coalesce("processed_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .annotate(day=TruncDate("event_ts", tzinfo=IST_TZ))
        .values("day")
        .annotate(total=Coalesce(Sum("amount"), ZERO))
    ):
        buckets[row["day"]]["processed_refund_amount"] = row["total"]

    trend = []
    current = date_from
    while current <= date_to:
        b = buckets[current]
        trend.append(
            {
                "date": current.isoformat(),
                "new_organizations": b["new_organizations"],
                "new_shops": b["new_shops"],
                "new_malls": b["new_malls"],
                "non_cancelled_orders_count": b["non_cancelled_orders_count"],
                "non_cancelled_gmv": decimal_to_str(b["non_cancelled_gmv"]),
                "processed_refund_amount": decimal_to_str(b["processed_refund_amount"]),
            }
        )
        current += timedelta(days=1)
    return trend


def get_platform_analytics(*, date_range: dict) -> dict:
    """
    Compute privacy-preserving platform-wide aggregate analytics for Platform Operators.
    Never exposes PII, credentials, bank details, secret configs, or per-tenant cost/inventory.
    """
    date_from = date_range["date_from"]
    date_to = date_range["date_to"]
    start_dt = date_range["start_dt"]
    end_dt_exclusive = date_range["end_dt_exclusive"]

    org_totals = Organization.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(is_active=True)),
        inactive=Count("id", filter=Q(is_active=False)),
        new_in_period=Count(
            "id", filter=Q(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        ),
    )
    shop_totals = Shop.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status=ShopStatus.ACTIVE)),
        pending_setup=Count("id", filter=Q(status=ShopStatus.PENDING_SETUP)),
        inactive=Count("id", filter=Q(status=ShopStatus.INACTIVE)),
        suspended=Count("id", filter=Q(status=ShopStatus.SUSPENDED)),
        marketplace_enabled=Count(
            "id", filter=Q(status=ShopStatus.ACTIVE, is_marketplace_enabled=True)
        ),
        new_in_period=Count(
            "id", filter=Q(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        ),
    )
    mall_totals = Mall.objects.aggregate(
        total=Count("id"),
        active=Count("id", filter=Q(status=MallStatus.ACTIVE)),
        pending_setup=Count("id", filter=Q(status=MallStatus.PENDING_SETUP)),
        inactive=Count("id", filter=Q(status=MallStatus.INACTIVE)),
        suspended=Count("id", filter=Q(status=MallStatus.SUSPENDED)),
        active_leases=Count(
            "leases__id", filter=Q(leases__status=MallLeaseStatus.ACTIVE), distinct=True
        ),
        new_in_period=Count(
            "id", filter=Q(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
        ),
    )

    sub_status_counts = OrganizationSubscription.objects.aggregate(
        total_subscriptions=Count("id"),
        open_subscriptions_count=Count("id", filter=Q(status__in=OPEN_SUBSCRIPTION_STATUSES)),
        trialing=Count("id", filter=Q(status=SubscriptionStatus.TRIALING)),
        active=Count("id", filter=Q(status=SubscriptionStatus.ACTIVE)),
        past_due=Count("id", filter=Q(status=SubscriptionStatus.PAST_DUE)),
        suspended=Count("id", filter=Q(status=SubscriptionStatus.SUSPENDED)),
        expired=Count("id", filter=Q(status=SubscriptionStatus.EXPIRED)),
        cancelled=Count("id", filter=Q(status=SubscriptionStatus.CANCELLED)),
    )
    subscribed_open_org_ids = OrganizationSubscription.objects.filter(
        status__in=OPEN_SUBSCRIPTION_STATUSES
    ).values("organization_id")
    unsubscribed_orgs_count = Organization.objects.exclude(id__in=subscribed_open_org_ids).count()

    plans_qs = (
        SubscriptionPlan.objects.annotate(
            open_subscriptions_count=Count(
                "organization_subscriptions",
                filter=Q(organization_subscriptions__status__in=OPEN_SUBSCRIPTION_STATUSES),
            ),
            active_count=Count(
                "organization_subscriptions",
                filter=Q(organization_subscriptions__status=SubscriptionStatus.ACTIVE),
            ),
            trialing_count=Count(
                "organization_subscriptions",
                filter=Q(organization_subscriptions__status=SubscriptionStatus.TRIALING),
            ),
            past_due_count=Count(
                "organization_subscriptions",
                filter=Q(organization_subscriptions__status=SubscriptionStatus.PAST_DUE),
            ),
            suspended_count=Count(
                "organization_subscriptions",
                filter=Q(organization_subscriptions__status=SubscriptionStatus.SUSPENDED),
            ),
        )
        .order_by("name", "code")
    )
    plan_distribution = [
        {
            "plan_id": str(p.id),
            "plan_code": p.code,
            "plan_name": p.name,
            "is_active": p.is_active,
            "open_subscriptions_count": p.open_subscriptions_count,
            "active_count": p.active_count,
            "trialing_count": p.trialing_count,
            "past_due_count": p.past_due_count,
            "suspended_count": p.suspended_count,
        }
        for p in plans_qs
    ]

    orders_qs = ShopOrder.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt_exclusive)
    non_cancelled_filter = ~Q(status__in=CANCELLED_ORDER_STATUSES)
    realized_filter = Q(status__in=REALIZED_ORDER_STATUSES)
    cancelled_filter = Q(status__in=CANCELLED_ORDER_STATUSES)
    order_agg = orders_qs.aggregate(
        total_orders_count=Count("id"),
        non_cancelled_orders_count=Count("id", filter=non_cancelled_filter),
        non_cancelled_gmv=Coalesce(Sum("total_amount", filter=non_cancelled_filter), ZERO),
        delivered_completed_orders_count=Count("id", filter=realized_filter),
        delivered_completed_gmv=Coalesce(Sum("total_amount", filter=realized_filter), ZERO),
        cancelled_orders_count=Count("id", filter=cancelled_filter),
        cancelled_gmv=Coalesce(Sum("total_amount", filter=cancelled_filter), ZERO),
    )
    by_payment_method = [
        {
            "payment_method": r["payment_method"],
            "order_count": r["order_count"],
            "total_amount": decimal_to_str(r["total_amount"]),
        }
        for r in (
            orders_qs.exclude(status__in=CANCELLED_ORDER_STATUSES)
            .values("payment_method")
            .annotate(order_count=Count("id"), total_amount=Coalesce(Sum("total_amount"), ZERO))
            .order_by("payment_method")
        )
    ]

    pay_agg = MarketplacePayment.objects.filter(
        created_at__gte=start_dt,
        created_at__lt=end_dt_exclusive,
    ).aggregate(
        total_payments_count=Count("id"),
        captured_payments_count=Count("id", filter=Q(status__in=CAPTURED_PAYMENT_STATUSES)),
        captured_amount=Coalesce(Sum("captured_amount"), ZERO),
        refunded_amount=Coalesce(Sum("refunded_amount"), ZERO),
    )

    refund_agg = (
        MarketplaceRefund.objects.filter(status=MarketplaceRefundStatus.PROCESSED)
        .annotate(event_ts=Coalesce("processed_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            processed_refunds_count=Count("id"),
            processed_refund_amount=Coalesce(Sum("amount"), ZERO),
        )
    )
    pending_refunds_count = MarketplaceRefund.objects.filter(
        status__in=[
            MarketplaceRefundStatus.REQUESTED,
            MarketplaceRefundStatus.APPROVED,
            MarketplaceRefundStatus.INITIATED,
        ]
    ).count()

    alloc_agg = (
        ShopPaymentAllocation.objects.exclude(status=ShopAllocationStatus.PENDING)
        .annotate(event_ts=Coalesce("allocated_at", "created_at"))
        .filter(event_ts__gte=start_dt, event_ts__lt=end_dt_exclusive)
        .aggregate(
            allocations_count=Count("id"),
            gross_allocated_amount=Coalesce(Sum("gross_amount"), ZERO),
            platform_commission_amount=Coalesce(Sum("platform_fee_amount"), ZERO),
            net_seller_amount=Coalesce(Sum("net_seller_amount"), ZERO),
            refunded_allocated_amount=Coalesce(Sum("refunded_amount"), ZERO),
        )
    )
    ledger_comm_agg = LedgerEntry.objects.filter(
        account_code=LedgerAccountCode.PLATFORM_COMMISSION,
        created_at__gte=start_dt,
        created_at__lt=end_dt_exclusive,
    ).aggregate(
        credits=Coalesce(Sum("amount", filter=Q(direction=LedgerDirection.CREDIT)), ZERO),
        debits=Coalesce(Sum("amount", filter=Q(direction=LedgerDirection.DEBIT)), ZERO),
    )
    ledger_net_commission = ledger_comm_agg["credits"] - ledger_comm_agg["debits"]

    daily_trend = _compute_daily_growth_and_gmv(date_from, date_to, start_dt, end_dt_exclusive)

    return {
        "period": {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "span_days": date_range["span_days"],
            "timezone": date_range["timezone"],
        },
        "tenant_growth": {
            "organizations": org_totals,
            "shops": shop_totals,
            "malls": mall_totals,
        },
        "subscriptions": {
            "total_plans": len(plan_distribution),
            "active_plans": sum(1 for p in plan_distribution if p["is_active"]),
            "total_subscriptions": sub_status_counts["total_subscriptions"],
            "open_subscriptions_count": sub_status_counts["open_subscriptions_count"],
            "unsubscribed_organizations_count": unsubscribed_orgs_count,
            "status_distribution": {
                "TRIALING": sub_status_counts["trialing"],
                "ACTIVE": sub_status_counts["active"],
                "PAST_DUE": sub_status_counts["past_due"],
                "SUSPENDED": sub_status_counts["suspended"],
                "EXPIRED": sub_status_counts["expired"],
                "CANCELLED": sub_status_counts["cancelled"],
            },
            "plan_distribution": plan_distribution,
        },
        "marketplace_transactions": {
            "orders": {
                "total_orders_count": order_agg["total_orders_count"],
                "non_cancelled_orders_count": order_agg["non_cancelled_orders_count"],
                "non_cancelled_gmv": decimal_to_str(order_agg["non_cancelled_gmv"]),
                "delivered_completed_orders_count": order_agg["delivered_completed_orders_count"],
                "delivered_completed_gmv": decimal_to_str(order_agg["delivered_completed_gmv"]),
                "cancelled_orders_count": order_agg["cancelled_orders_count"],
                "cancelled_gmv": decimal_to_str(order_agg["cancelled_gmv"]),
                "by_payment_method": by_payment_method,
            },
            "payments": {
                "total_payments_count": pay_agg["total_payments_count"],
                "captured_payments_count": pay_agg["captured_payments_count"],
                "captured_amount": decimal_to_str(pay_agg["captured_amount"]),
                "refunded_amount": decimal_to_str(pay_agg["refunded_amount"]),
            },
            "refunds": {
                "processed_refunds_count": refund_agg["processed_refunds_count"],
                "processed_refund_amount": decimal_to_str(refund_agg["processed_refund_amount"]),
                "pending_refunds_count": pending_refunds_count,
            },
            "commission_and_allocations": {
                "allocations_count": alloc_agg["allocations_count"],
                "gross_allocated_amount": decimal_to_str(alloc_agg["gross_allocated_amount"]),
                "platform_commission_amount": decimal_to_str(
                    alloc_agg["platform_commission_amount"]
                ),
                "net_seller_amount": decimal_to_str(alloc_agg["net_seller_amount"]),
                "refunded_allocated_amount": decimal_to_str(
                    alloc_agg["refunded_allocated_amount"]
                ),
                "ledger_net_commission_amount": decimal_to_str(ledger_net_commission),
            },
        },
        "daily_trend": daily_trend,
    }


def build_platform_csv_dataset(*, date_range: dict, report_type: str) -> tuple[str, list[str], list[list]]:
    payload = get_platform_analytics(date_range=date_range)
    suffix = f"{date_range['date_from'].isoformat()}_{date_range['date_to'].isoformat()}"

    if report_type in ("daily_growth", "daily_trend"):
        headers = [
            "date",
            "new_organizations",
            "new_shops",
            "new_malls",
            "non_cancelled_orders_count",
            "non_cancelled_gmv",
            "processed_refund_amount",
        ]
        rows = [[row[h] for h in headers] for row in payload["daily_trend"][:MAX_CSV_ROWS]]
        return f"platform_{suffix}_{report_type}.csv", headers, rows

    if report_type == "subscriptions_by_plan":
        headers = [
            "plan_code",
            "plan_name",
            "is_active",
            "open_subscriptions_count",
            "active_count",
            "trialing_count",
            "past_due_count",
            "suspended_count",
        ]
        rows = [
            [row[h] for h in headers]
            for row in payload["subscriptions"]["plan_distribution"][:MAX_CSV_ROWS]
        ]
        return f"platform_{suffix}_subscriptions_by_plan.csv", headers, rows

    raise ValueError(f"Unsupported platform analytics export report_type: {report_type}")
