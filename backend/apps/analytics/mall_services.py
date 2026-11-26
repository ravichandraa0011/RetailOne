from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

from apps.malls.models import Mall, MallFloor, MallLease, MallLeaseStatus, MallUnit, MallUnitStatus

from .csv_utils import MAX_CSV_ROWS
from .query_params import IST_TZ, decimal_to_str

ZERO_AREA = Value(Decimal("0.00"), output_field=DecimalField(max_digits=14, decimal_places=2))


def _pct(part, total) -> float:
    if not total:
        return 0.0
    return round(float((Decimal(part) / Decimal(total)) * Decimal("100")), 2)


def get_mall_analytics(mall: Mall, *, date_range: dict, expiring_limit: int = 100) -> dict:
    """
    Compute strict ADR-04-compliant Mall analytics over topology & leases ONLY.
    Never queries shop sales, cost prices, inventory counts, customers, or private financials.
    """
    date_from = date_range["date_from"]
    date_to = date_range["date_to"]
    today_ist = datetime.now(IST_TZ).date()

    unit_totals = MallUnit.objects.filter(mall=mall).aggregate(
        total_units=Count("id"),
        occupied_units=Count("id", filter=Q(status=MallUnitStatus.OCCUPIED)),
        vacant_units=Count("id", filter=Q(status=MallUnitStatus.VACANT)),
        maintenance_units=Count("id", filter=Q(status=MallUnitStatus.MAINTENANCE)),
        total_area_sqft=Coalesce(Sum("area_sqft"), ZERO_AREA),
        occupied_area_sqft=Coalesce(
            Sum("area_sqft", filter=Q(status=MallUnitStatus.OCCUPIED)), ZERO_AREA
        ),
        vacant_area_sqft=Coalesce(
            Sum("area_sqft", filter=Q(status=MallUnitStatus.VACANT)), ZERO_AREA
        ),
        maintenance_area_sqft=Coalesce(
            Sum("area_sqft", filter=Q(status=MallUnitStatus.MAINTENANCE)), ZERO_AREA
        ),
    )

    floors = list(
        MallFloor.objects.filter(mall=mall)
        .annotate(
            total_units=Count("units"),
            occupied_units=Count("units", filter=Q(units__status=MallUnitStatus.OCCUPIED)),
            vacant_units=Count("units", filter=Q(units__status=MallUnitStatus.VACANT)),
            maintenance_units=Count("units", filter=Q(units__status=MallUnitStatus.MAINTENANCE)),
            total_area_sqft=Coalesce(Sum("units__area_sqft"), ZERO_AREA),
            occupied_area_sqft=Coalesce(
                Sum("units__area_sqft", filter=Q(units__status=MallUnitStatus.OCCUPIED)),
                ZERO_AREA,
            ),
        )
        .order_by("level_order", "code")
    )
    floor_breakdown = [
        {
            "floor_id": str(f.id),
            "floor_code": f.code,
            "floor_name": f.name,
            "level_order": f.level_order,
            "is_active": f.is_active,
            "total_units": f.total_units,
            "occupied_units": f.occupied_units,
            "vacant_units": f.vacant_units,
            "maintenance_units": f.maintenance_units,
            "occupancy_rate_pct": _pct(f.occupied_units, f.total_units),
            "total_area_sqft": decimal_to_str(f.total_area_sqft),
            "occupied_area_sqft": decimal_to_str(f.occupied_area_sqft),
        }
        for f in floors
    ]

    zone_rows = (
        MallUnit.objects.filter(mall=mall)
        .values("zone_label")
        .annotate(
            total_units=Count("id"),
            occupied_units=Count("id", filter=Q(status=MallUnitStatus.OCCUPIED)),
            vacant_units=Count("id", filter=Q(status=MallUnitStatus.VACANT)),
            maintenance_units=Count("id", filter=Q(status=MallUnitStatus.MAINTENANCE)),
            total_area_sqft=Coalesce(Sum("area_sqft"), ZERO_AREA),
            occupied_area_sqft=Coalesce(
                Sum("area_sqft", filter=Q(status=MallUnitStatus.OCCUPIED)), ZERO_AREA
            ),
        )
        .order_by("zone_label")
    )
    zone_map = defaultdict(
        lambda: {
            "total_units": 0,
            "occupied_units": 0,
            "vacant_units": 0,
            "maintenance_units": 0,
            "total_area_sqft": Decimal("0.00"),
            "occupied_area_sqft": Decimal("0.00"),
        }
    )
    for row in zone_rows:
        label = (row["zone_label"] or "").strip() or "UNASSIGNED"
        bucket = zone_map[label]
        bucket["total_units"] += row["total_units"]
        bucket["occupied_units"] += row["occupied_units"]
        bucket["vacant_units"] += row["vacant_units"]
        bucket["maintenance_units"] += row["maintenance_units"]
        bucket["total_area_sqft"] += row["total_area_sqft"]
        bucket["occupied_area_sqft"] += row["occupied_area_sqft"]

    zone_breakdown = [
        {
            "zone_label": label,
            "total_units": data["total_units"],
            "occupied_units": data["occupied_units"],
            "vacant_units": data["vacant_units"],
            "maintenance_units": data["maintenance_units"],
            "occupancy_rate_pct": _pct(data["occupied_units"], data["total_units"]),
            "total_area_sqft": decimal_to_str(data["total_area_sqft"]),
            "occupied_area_sqft": decimal_to_str(data["occupied_area_sqft"]),
        }
        for label, data in sorted(zone_map.items(), key=lambda kv: kv[0])
    ]

    lease_agg = MallLease.objects.filter(mall=mall).aggregate(
        active_leases_count=Count("id", filter=Q(status=MallLeaseStatus.ACTIVE)),
        invited_leases_count=Count("id", filter=Q(status=MallLeaseStatus.INVITED)),
        requested_leases_count=Count("id", filter=Q(status=MallLeaseStatus.REQUESTED)),
        terminated_leases_count=Count("id", filter=Q(status=MallLeaseStatus.TERMINATED)),
        cancelled_leases_count=Count("id", filter=Q(status=MallLeaseStatus.CANCELLED)),
        rejected_leases_count=Count("id", filter=Q(status=MallLeaseStatus.REJECTED)),
        expired_leases_count=Count("id", filter=Q(status=MallLeaseStatus.EXPIRED)),
        participating_shops_count=Count(
            "shop_id", filter=Q(status=MallLeaseStatus.ACTIVE), distinct=True
        ),
        participating_branches_count=Count(
            "branch_id", filter=Q(status=MallLeaseStatus.ACTIVE), distinct=True
        ),
        overdue_active_leases_count=Count(
            "id",
            filter=Q(status=MallLeaseStatus.ACTIVE, end_date__isnull=False, end_date__lt=today_ist),
        ),
    )

    expiring_qs = (
        MallLease.objects.filter(
            mall=mall,
            status=MallLeaseStatus.ACTIVE,
            end_date__isnull=False,
            end_date__gte=date_from,
            end_date__lte=date_to,
        )
        .select_related("unit__floor", "shop", "branch")
        .order_by("end_date", "lease_number")
    )
    expiring_total = expiring_qs.count()
    expiring_items = [
        {
            "lease_id": str(l.id),
            "lease_number": l.lease_number,
            "unit_number": l.unit.unit_number,
            "floor_code": l.unit.floor.code,
            "zone_label": (l.unit.zone_label or "").strip() or "UNASSIGNED",
            "shop_id": str(l.shop_id),
            "shop_name": l.directory_name_snapshot or l.shop.name,
            "branch_id": str(l.branch_id),
            "branch_code": l.branch.code,
            "start_date": l.start_date.isoformat() if l.start_date else None,
            "end_date": l.end_date.isoformat(),
            "days_remaining": (l.end_date - today_ist).days,
        }
        for l in expiring_qs[:expiring_limit]
    ]

    return {
        "mall": {
            "id": str(mall.id),
            "name": mall.name,
            "code": mall.code,
            "status": mall.status,
            "city": mall.city,
            "state": mall.state,
            "timezone": mall.timezone,
        },
        "expiring_window": {
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "span_days": date_range["span_days"],
        },
        "occupancy_overview": {
            "total_floors": len(floors),
            "active_floors": sum(1 for f in floors if f.is_active),
            "total_units": unit_totals["total_units"],
            "occupied_units": unit_totals["occupied_units"],
            "vacant_units": unit_totals["vacant_units"],
            "maintenance_units": unit_totals["maintenance_units"],
            "unit_occupancy_rate_pct": _pct(
                unit_totals["occupied_units"], unit_totals["total_units"]
            ),
            "total_area_sqft": decimal_to_str(unit_totals["total_area_sqft"]),
            "occupied_area_sqft": decimal_to_str(unit_totals["occupied_area_sqft"]),
            "vacant_area_sqft": decimal_to_str(unit_totals["vacant_area_sqft"]),
            "maintenance_area_sqft": decimal_to_str(unit_totals["maintenance_area_sqft"]),
            "area_occupancy_rate_pct": _pct(
                unit_totals["occupied_area_sqft"], unit_totals["total_area_sqft"]
            ),
        },
        "lease_pipeline": lease_agg,
        "floor_breakdown": floor_breakdown,
        "zone_breakdown": zone_breakdown,
        "expiring_leases": {
            "count": expiring_total,
            "items": expiring_items,
        },
    }


def build_mall_csv_dataset(
    mall: Mall,
    *,
    date_range: dict,
    report_type: str,
) -> tuple[str, list[str], list[list]]:
    payload = get_mall_analytics(mall, date_range=date_range, expiring_limit=MAX_CSV_ROWS)
    suffix = f"{mall.code}_{date_range['date_from'].isoformat()}_{date_range['date_to'].isoformat()}"

    if report_type == "floors":
        headers = [
            "floor_code",
            "floor_name",
            "level_order",
            "is_active",
            "total_units",
            "occupied_units",
            "vacant_units",
            "maintenance_units",
            "occupancy_rate_pct",
            "total_area_sqft",
            "occupied_area_sqft",
        ]
        rows = [[row[h] for h in headers] for row in payload["floor_breakdown"][:MAX_CSV_ROWS]]
        return f"mall_{suffix}_floors.csv", headers, rows

    if report_type == "zones":
        headers = [
            "zone_label",
            "total_units",
            "occupied_units",
            "vacant_units",
            "maintenance_units",
            "occupancy_rate_pct",
            "total_area_sqft",
            "occupied_area_sqft",
        ]
        rows = [[row[h] for h in headers] for row in payload["zone_breakdown"][:MAX_CSV_ROWS]]
        return f"mall_{suffix}_zones.csv", headers, rows

    if report_type == "expiring_leases":
        headers = [
            "lease_number",
            "floor_code",
            "unit_number",
            "zone_label",
            "shop_name",
            "branch_code",
            "start_date",
            "end_date",
            "days_remaining",
        ]
        rows = [
            [row.get(h, "") for h in headers]
            for row in payload["expiring_leases"]["items"][:MAX_CSV_ROWS]
        ]
        return f"mall_{suffix}_expiring_leases.csv", headers, rows

    raise ValueError(f"Unsupported mall analytics export report_type: {report_type}")
