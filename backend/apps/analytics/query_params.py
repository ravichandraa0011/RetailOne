import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from rest_framework.exceptions import ValidationError

IST_TZ = ZoneInfo("Asia/Kolkata")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DEFAULT_ANALYTICS_DAYS = 30
MAX_ANALYTICS_RANGE_DAYS = 366
DEFAULT_MALL_EXPIRING_DAYS = 90
MAX_MALL_EXPIRING_DAYS = 366


def decimal_to_str(value) -> str:
    """Serialize Decimal/None consistently to 2-decimal-place strings."""
    if value is None:
        return "0.00"
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return f"{value.quantize(Decimal('0.01'))}"


def parse_iso_date(raw_value: str | None, field_name: str) -> date | None:
    if raw_value is None:
        return None
    cleaned = str(raw_value).strip()
    if not cleaned:
        return None
    if not _ISO_DATE_RE.match(cleaned):
        raise ValidationError({field_name: f"'{field_name}' must use YYYY-MM-DD format."})
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        raise ValidationError({field_name: f"Invalid calendar date for '{field_name}'."})


def parse_bounded_int(
    raw_value: str | None,
    field_name: str,
    *,
    default: int,
    min_value: int,
    max_value: int,
) -> int:
    if raw_value is None or str(raw_value).strip() == "":
        return default
    try:
        parsed = int(str(raw_value).strip())
    except (ValueError, TypeError):
        raise ValidationError({field_name: f"'{field_name}' must be an integer."})
    if parsed < min_value or parsed > max_value:
        raise ValidationError(
            {field_name: f"'{field_name}' must be between {min_value} and {max_value}."}
        )
    return parsed


def parse_analytics_date_range(
    *,
    date_from_raw: str | None,
    date_to_raw: str | None,
    default_days: int = DEFAULT_ANALYTICS_DAYS,
    max_days: int = MAX_ANALYTICS_RANGE_DAYS,
    forward_from_today: bool = False,
) -> dict:
    """
    Parse and validate an inclusive [date_from, date_to] calendar range in Asia/Kolkata,
    producing half-open timezone-aware datetimes [start_dt, end_dt_exclusive) for DB filtering.
    """
    date_from = parse_iso_date(date_from_raw, "date_from")
    date_to = parse_iso_date(date_to_raw, "date_to")
    today_ist = datetime.now(IST_TZ).date()

    if date_from is None and date_to is None:
        if forward_from_today:
            date_from = today_ist
            date_to = today_ist + timedelta(days=default_days - 1)
        else:
            date_to = today_ist
            date_from = today_ist - timedelta(days=default_days - 1)
    elif date_from is not None and date_to is None:
        date_to = date_from + timedelta(days=default_days - 1)
        if not forward_from_today and date_to > today_ist and date_from <= today_ist:
            date_to = today_ist
    elif date_from is None and date_to is not None:
        date_from = date_to - timedelta(days=default_days - 1)

    if date_from > date_to:
        raise ValidationError({"date_from": "'date_from' cannot be after 'date_to'."})

    span_days = (date_to - date_from).days + 1
    if span_days > max_days:
        raise ValidationError(
            {"date_range": f"Date range cannot exceed {max_days} days (requested {span_days} days)."}
        )

    start_dt = datetime.combine(date_from, time.min, tzinfo=IST_TZ)
    end_dt_exclusive = datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=IST_TZ)

    return {
        "date_from": date_from,
        "date_to": date_to,
        "span_days": span_days,
        "start_dt": start_dt,
        "end_dt_exclusive": end_dt_exclusive,
        "timezone": "Asia/Kolkata",
    }
