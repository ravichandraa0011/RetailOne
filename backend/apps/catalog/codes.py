import io
import re
import uuid
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urlencode, urlparse

import barcode
from barcode.errors import BarcodeError
from barcode.writer import ImageWriter, SVGWriter
from django.http import HttpResponse
from django.urls import reverse
import qrcode
from qrcode.image.svg import SvgPathImage
from rest_framework.exceptions import ValidationError


QR_RESOLVE_PATH_RE = re.compile(
    r"^/api/v1/shops/(?P<shop_id>[0-9a-fA-F-]{36})/catalog/qr/resolve/?$"
)
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def normalize_render_format(raw_fmt: str | None) -> str:
    fmt = (raw_fmt or "svg").strip().lower()
    if fmt not in ("svg", "png"):
        raise ValidationError({"format": "Unsupported format. Use 'svg' or 'png'."})
    return fmt


def sanitize_filename_component(raw_value: str, fallback: str = "item") -> str:
    cleaned = SAFE_FILENAME_RE.sub("_", (raw_value or "").strip()).strip("._")
    return (cleaned or fallback)[:64]


def render_code128_barcode(barcode_value: str, fmt: str = "svg") -> tuple[bytes, str, str]:
    """
    Render an existing stored internal Code-128 identifier as SVG or PNG in memory.
    Never generates EAN-13/UPC-A or persists binary outputs in PostgreSQL.
    """
    value = (barcode_value or "").strip()
    if not value:
        raise ValidationError({"internal_barcode": "No barcode value available for rendering."})

    render_fmt = normalize_render_format(fmt)
    code128_cls = barcode.get_barcode_class("code128")
    buf = io.BytesIO()
    try:
        if render_fmt == "svg":
            instance = code128_cls(value, writer=SVGWriter())
            instance.write(buf, options={"quiet_zone": 3.5, "font_size": 10, "text_distance": 4.0})
            return buf.getvalue(), "image/svg+xml; charset=utf-8", "svg"

        instance = code128_cls(value, writer=ImageWriter())
        instance.write(
            buf,
            options={"module_width": 0.25, "module_height": 12.0, "quiet_zone": 3.5, "font_size": 10},
        )
        return buf.getvalue(), "image/png", "png"
    except BarcodeError as exc:
        raise ValidationError({"internal_barcode": f"Unable to encode value as Code-128: {exc}"}) from exc


def build_catalog_qr_payload(request, shop_id, product_id, variant_id=None, serial_id=None) -> str:
    """
    Build a deterministic, non-secret RetailOne QR target pointing to the
    authenticated server-side catalog QR resolver endpoint.
    """
    resolve_path = reverse("catalog-qr-resolve", kwargs={"shop_id": str(shop_id)})
    params = [("product_id", str(product_id))]
    if variant_id is not None:
        params.append(("variant_id", str(variant_id)))
    if serial_id is not None:
        params.append(("serial_id", str(serial_id)))
    relative_url = f"{resolve_path}?{urlencode(params)}"
    if request is not None:
        return request.build_absolute_uri(relative_url)
    return relative_url


def parse_optional_uuid(raw_value, field_name: str):
    if raw_value is None or str(raw_value).strip() == "":
        return None
    try:
        return uuid.UUID(str(raw_value).strip())
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError({field_name: f"Invalid UUID for '{field_name}'."}) from exc


def parse_catalog_qr_target(raw_value: str):
    """
    Parse a scanned RetailOne catalog/serial QR payload URL/path.
    Returns (shop_id, product_id, variant_id, serial_id) when raw_value matches the
    RetailOne catalog QR resolver route; returns None for ordinary search strings.
    """
    text = (raw_value or "").strip()
    if not text or "/catalog/qr/resolve" not in text:
        return None

    parsed = urlparse(text)
    match = QR_RESOLVE_PATH_RE.match(parsed.path or "")
    if not match:
        raise ValidationError({"qr": "Unrecognized RetailOne QR resolver URL."})

    shop_id = parse_optional_uuid(match.group("shop_id"), "qr")
    qs = parse_qs(parsed.query, keep_blank_values=False)
    raw_prod = qs.get("product_id", [None])[0]
    raw_var = qs.get("variant_id", [None])[0]
    raw_ser = qs.get("serial_id", [None])[0]
    product_id = parse_optional_uuid(raw_prod, "qr")
    variant_id = parse_optional_uuid(raw_var, "qr")
    serial_id = parse_optional_uuid(raw_ser, "qr")
    if product_id is None and variant_id is None and serial_id is None:
        raise ValidationError({"qr": "QR payload does not specify a product_id, variant_id, or serial_id."})
    return shop_id, product_id, variant_id, serial_id


def parse_catalog_qr_payload(raw_value: str):
    """
    Backward-compatible 3-tuple QR parser returning (shop_id, product_id, variant_id)
    or None for ordinary search strings.
    """
    parsed = parse_catalog_qr_target(raw_value)
    if parsed is None:
        return None
    shop_id, product_id, variant_id, _serial_id = parsed
    return shop_id, product_id, variant_id


def render_dynamic_qr_code(payload: str, fmt: str = "svg") -> tuple[bytes, str, str]:
    """Render a QR code image as SVG or PNG in memory without persisting binaries in PostgreSQL."""
    data = (payload or "").strip()
    if not data:
        raise ValidationError({"qr": "QR payload cannot be empty."})

    render_fmt = normalize_render_format(fmt)
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(data)
    qr.make(fit=True)

    buf = io.BytesIO()
    if render_fmt == "svg":
        img = qr.make_image(image_factory=SvgPathImage)
        # Ensure opaque white background so dark-mode viewers and thermal label apps scan reliably
        root = img._img
        bg_rect = ET.Element("{http://www.w3.org/2000/svg}rect", {"width": "100%", "height": "100%", "fill": "#ffffff"})
        root.insert(0, bg_rect)
        img.save(buf)
        return buf.getvalue(), "image/svg+xml; charset=utf-8", "svg"

    img = qr.make_image(fill_color="black", back_color="white")
    img.save(buf, format="PNG")
    return buf.getvalue(), "image/png", "png"


def build_rendered_code_response(
    data: bytes,
    content_type: str,
    filename: str,
    download: bool = False,
) -> HttpResponse:
    disposition = "attachment" if download else "inline"
    response = HttpResponse(data, content_type=content_type)
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    if content_type.startswith("image/svg+xml"):
        response["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
    return response
