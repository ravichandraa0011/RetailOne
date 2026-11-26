import csv
import io
import re

from django.http import HttpResponse

MAX_CSV_ROWS = 1000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_csv_cell(value) -> str:
    """
    Convert a scalar value into a CSV-safe string with spreadsheet formula-injection
    neutralization (CWE-1236) against '=', '+', '-', '@', tab, and carriage return prefixes.
    """
    if value is None:
        return ""
    text = str(value).replace("\r", " ").replace("\n", " ")
    stripped = text.lstrip(" ")
    if text.startswith(_FORMULA_PREFIXES) or stripped.startswith(_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def build_safe_csv_response(*, filename: str, headers: list[str], rows: list[list]) -> HttpResponse:
    """
    Render a bounded UTF-8 CSV attachment response with every header and cell neutralized.
    """
    safe_name = _SAFE_FILENAME_RE.sub("_", filename).strip("._") or "analytics_export.csv"
    if not safe_name.lower().endswith(".csv"):
        safe_name = f"{safe_name}.csv"

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([sanitize_csv_cell(col) for col in headers])
    for row in rows[:MAX_CSV_ROWS]:
        writer.writerow([sanitize_csv_cell(cell) for cell in row])

    response = HttpResponse(buffer.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
