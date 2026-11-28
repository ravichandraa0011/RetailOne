import os
import re
import uuid
from decimal import Decimal, InvalidOperation
from PIL import Image, UnidentifiedImageError
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import PermissionDenied, ValidationError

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
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)
from .codes import (
    build_catalog_qr_payload,
    parse_catalog_qr_target,
    parse_optional_uuid,
)
from .models import (
    BarcodeType,
    ItemSerialEvent,
    ItemSerialNumber,
    Product,
    ProductCategory,
    ProductImage,
    ProductPhotoType,
    ProductStatus,
    ProductVariant,
    SerialStatus,
    ShopCatalogCounter,
    catalog_image_upload_path,
)

MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGES_PER_PRODUCT = 10
ALLOWED_IMAGE_FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}

VALID_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9._-]{0,63}$")


def _parse_non_negative_decimal(raw_value, field_name):
    if raw_value is None or raw_value == "":
        return None
    try:
        dec = Decimal(str(raw_value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError({field_name: f"Invalid monetary value for {field_name}."})
    if dec < 0:
        raise ValidationError({field_name: f"{field_name} cannot be negative."})
    return dec


def _resolve_shop_and_org_ids(shop_id):
    row = Shop.objects.filter(pk=shop_id).values("id", "organization_id").first()
    if not row:
        raise ValidationError({"shop": "Shop not found."})
    return row["organization_id"], row["id"]


def _lock_shop_context(shop_id, actor):
    """
    Canonical top-down lock acquisition inside an active transaction:
    1. Organization -> 2. OrganizationMembership -> 3. Shop -> 4. ShopMembership.
    Rejects inactive orgs and SUSPENDED or INACTIVE shops.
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
        raise PermissionDenied(
            "This shop is suspended by platform administration and cannot be modified."
        )
    if shop.status == ShopStatus.INACTIVE:
        raise PermissionDenied(
            "This shop is inactive. Reactivate the shop before performing catalog operations."
        )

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


def _is_catalog_manager(caller_org_mem, caller_shop_mem):
    """Shop owners, Org owners/admins, and ALL_BRANCHES SHOP_MANAGERs only."""
    if caller_org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return True
    if not caller_shop_mem or caller_shop_mem.status != AssignmentStatus.ACTIVE:
        return False
    if caller_shop_mem.role == ShopRole.SHOP_OWNER:
        return True
    if caller_shop_mem.role == ShopRole.SHOP_MANAGER and caller_shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        return True
    return False


def _require_catalog_manager(caller_org_mem, caller_shop_mem):
    if not _is_catalog_manager(caller_org_mem, caller_shop_mem):
        raise PermissionDenied(
            "Only Shop Owners, Organization Admins, or Shop-Wide Managers can modify catalog products or variants."
        )


def _require_image_manager(shop, caller_org_mem, caller_shop_mem, product):
    """
    Authorized catalog managers can manage images on DRAFT/ACTIVE products.
    Active SHOP_STAFF can manage images strictly on ACTIVE products inside an ACTIVE shop.
    BRANCH_MANAGER and SHOP_VIEWER are strictly denied.
    """
    if product.status == ProductStatus.ARCHIVED:
        raise ValidationError("Cannot modify images of an ARCHIVED product.")

    if _is_catalog_manager(caller_org_mem, caller_shop_mem):
        return

    if caller_shop_mem and caller_shop_mem.role == ShopRole.SHOP_STAFF and caller_shop_mem.status == AssignmentStatus.ACTIVE:
        if shop.status != ShopStatus.ACTIVE:
            raise PermissionDenied("Shop staff cannot manage images while the shop is not ACTIVE.")
        if product.status != ProductStatus.ACTIVE:
            raise PermissionDenied("Shop staff can only manage images on ACTIVE catalog products.")
        return

    raise PermissionDenied("You do not have permission to manage product images for this shop.")


def _normalize_code(raw_value, field_name):
    normalized = (raw_value or "").strip().upper()
    if not normalized or not VALID_CODE_RE.match(normalized):
        raise ValidationError(
            {
                field_name: f"Invalid {field_name}. Use uppercase letters, digits, dots, underscores, or hyphens."
            }
        )
    return normalized


MAX_COUNTER_SEQ = 2_000_000_000


def _barcode_prefix(shop) -> str:
    return re.sub(r"[^A-Z0-9]+", "", (shop.code or "").upper())[:10] or "SHP"


def _extract_product_code_seq(code: str):
    match = re.match(r"^PRD-(\d+)$", (code or "").strip().upper())
    if not match:
        return None
    seq = int(match.group(1))
    return seq if 1 <= seq < MAX_COUNTER_SEQ else None


def _extract_barcode_seq(shop, code: str):
    prefix = re.escape(_barcode_prefix(shop))
    match = re.match(rf"^INT-{prefix}-(\d+)$", (code or "").strip().upper())
    if not match:
        return None
    seq = int(match.group(1))
    return seq if 1 <= seq < MAX_COUNTER_SEQ else None


ALLOWED_SERIAL_TRANSITIONS = {
    SerialStatus.IN_STOCK: {SerialStatus.RESERVED, SerialStatus.SOLD, SerialStatus.DAMAGED},
    SerialStatus.RESERVED: {SerialStatus.IN_STOCK, SerialStatus.SOLD, SerialStatus.DAMAGED},
    SerialStatus.SOLD: {SerialStatus.RETURNED},
    SerialStatus.RETURNED: {SerialStatus.IN_STOCK, SerialStatus.DAMAGED},
    SerialStatus.DAMAGED: set(),
}


def _extract_serial_seq(code: str):
    match = re.match(r"^ITEM-(\d+)$", (code or "").strip().upper())
    if not match:
        return None
    seq = int(match.group(1))
    return seq if 1 <= seq < MAX_COUNTER_SEQ else None


def compute_initial_catalog_seqs(shop) -> tuple[int, int, int]:
    """
    Compute initial monotonic counter values above any existing product codes,
    internal barcodes, or serial numbers in the shop so sequences never collide or backtrack.
    """
    max_prod_seq = 0
    for code in Product.objects.filter(shop=shop).values_list("product_code", flat=True):
        seq = _extract_product_code_seq(code)
        if seq and seq > max_prod_seq:
            max_prod_seq = seq

    max_bc_seq = 0
    for bc in (
        ProductVariant.objects.filter(shop=shop)
        .exclude(internal_barcode="")
        .values_list("internal_barcode", flat=True)
    ):
        seq = _extract_barcode_seq(shop, bc)
        if seq and seq > max_bc_seq:
            max_bc_seq = seq

    max_serial_seq = 0
    for sn in ItemSerialNumber.objects.filter(shop=shop).values_list("serial_number", flat=True):
        seq = _extract_serial_seq(sn)
        if seq and seq > max_serial_seq:
            max_serial_seq = seq

    return max_prod_seq + 1, max_bc_seq + 1, max_serial_seq + 1


def _lock_shop_catalog_counter(shop) -> ShopCatalogCounter:
    counter = ShopCatalogCounter.objects.select_for_update().filter(shop=shop).first()
    if counter is None:
        init_prod_seq, init_bc_seq, init_serial_seq = compute_initial_catalog_seqs(shop)
        try:
            with transaction.atomic():
                ShopCatalogCounter.objects.create(
                    shop=shop,
                    next_product_seq=init_prod_seq,
                    next_barcode_seq=init_bc_seq,
                    next_serial_seq=init_serial_seq,
                )
        except IntegrityError:
            pass
        counter = ShopCatalogCounter.objects.select_for_update().get(shop=shop)
    return counter


def _allocate_next_serial_number(shop, counter=None) -> str:
    counter = counter or _lock_shop_catalog_counter(shop)
    seq = counter.next_serial_seq
    while ItemSerialNumber.objects.filter(shop=shop, serial_number=f"ITEM-{seq:06d}").exists():
        seq += 1
    candidate = f"ITEM-{seq:06d}"
    counter.next_serial_seq = seq + 1
    counter.save(update_fields=["next_serial_seq", "updated_at"])
    return candidate


def _allocate_next_product_code(shop, counter=None) -> str:
    counter = counter or _lock_shop_catalog_counter(shop)
    seq = counter.next_product_seq
    while Product.objects.filter(shop=shop, product_code=f"PRD-{seq:04d}").exists():
        seq += 1
    candidate = f"PRD-{seq:04d}"
    counter.next_product_seq = seq + 1
    counter.save(update_fields=["next_product_seq", "updated_at"])
    return candidate


def _generate_next_variant_sku(shop, product, color, size):
    existing = set(ProductVariant.objects.filter(shop=shop).values_list("sku", flat=True))
    color_part = re.sub(r"[^A-Z0-9]+", "", color.upper())[:6] or "CLR"
    size_part = re.sub(r"[^A-Z0-9]+", "", size.upper())[:6] or "SZ"
    base = f"{product.product_code[:24]}-{color_part}-{size_part}"
    if base not in existing:
        return base
    seq = 2
    while True:
        candidate = f"{base[:55]}-{seq}"
        if candidate not in existing:
            return candidate
        seq += 1


def _allocate_next_internal_barcode(shop, counter=None) -> str:
    counter = counter or _lock_shop_catalog_counter(shop)
    prefix = _barcode_prefix(shop)
    seq = counter.next_barcode_seq
    while ProductVariant.objects.filter(shop=shop, internal_barcode=f"INT-{prefix}-{seq:06d}").exists():
        seq += 1
    candidate = f"INT-{prefix}-{seq:06d}"
    counter.next_barcode_seq = seq + 1
    counter.save(update_fields=["next_barcode_seq", "updated_at"])
    return candidate


def _validate_image_file(uploaded_file):
    """Server-side image inspection using Pillow bytes/header validation."""
    if not uploaded_file:
        raise ValidationError({"image": "An image file is required."})

    size = getattr(uploaded_file, "size", 0)
    if size <= 0:
        raise ValidationError({"image": "Uploaded image file is empty."})
    if size > MAX_IMAGE_SIZE_BYTES:
        raise ValidationError({"image": "Image file size exceeds the 5 MB limit."})

    try:
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            img_format = (img.format or "").upper()
            img.verify()
        uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            width, height = img.size
            if width <= 0 or height <= 0:
                raise ValidationError({"image": "Image dimensions must be positive."})
        uploaded_file.seek(0)
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise ValidationError({"image": "Invalid or corrupted image file."})

    if img_format not in ALLOWED_IMAGE_FORMATS:
        raise ValidationError(
            {"image": f"Unsupported image format '{img_format}'. Allowed formats: JPEG, PNG, WEBP."}
        )

    mime_type, _ = ALLOWED_IMAGE_FORMATS[img_format]
    safe_original = os.path.basename(getattr(uploaded_file, "name", "") or "")[:255]
    return {
        "content_type": mime_type,
        "file_size_bytes": size,
        "width": width,
        "height": height,
        "original_filename": safe_original,
    }


def _create_with_unique_slug(model_cls, shop, name, unique_field_errors, **fields):
    """Create a shop-scoped slugged record cleanly using PostgreSQL savepoints."""
    base_slug = (slugify(name) or "item")[:220]
    existing_slugs = set(model_cls.objects.filter(shop=shop, slug__startswith=base_slug).values_list("slug", flat=True))
    candidate = base_slug
    counter = 1
    while candidate in existing_slugs:
        candidate = f"{base_slug}-{counter}"
        counter += 1

    for attempt in range(10):
        try:
            with transaction.atomic():
                return model_cls.objects.create(shop=shop, name=name, slug=candidate, **fields)
        except IntegrityError as exc:
            err = str(exc).lower()
            for constraint_name, error_dict in unique_field_errors.items():
                if constraint_name in err:
                    raise ValidationError(error_dict)
            if "slug" in err:
                if attempt < 5:
                    candidate = f"{base_slug}-{counter}"
                    counter += 1
                else:
                    candidate = f"{base_slug[:210]}-{uuid.uuid4().hex[:8]}"
                continue
            raise ValidationError("Unable to create record due to constraint violation.")

    raise ValidationError("Unable to allocate a unique slug after multiple attempts.")


# =============================================================================
# CATEGORY SERVICES
# =============================================================================


def create_category(shop_id, actor, validated_data):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        locked_cats = list(
            ProductCategory.objects.select_for_update().filter(shop=shop).order_by("id")
        )
        name = validated_data["name"].strip()
        if any(c.name.lower() == name.lower() for c in locked_cats):
            raise ValidationError({"name": "A category with this name already exists in this shop."})

        parent = None
        parent_id = validated_data.get("parent_id")
        if parent_id:
            parent = next((c for c in locked_cats if str(c.id) == str(parent_id)), None)
            if not parent:
                raise ValidationError({"parent_id": "Parent category does not belong to this shop."})

        return _create_with_unique_slug(
            ProductCategory,
            shop,
            name,
            {
                "unique_category_name_per_shop": {"name": "Category name already exists in this shop."},
            },
            parent=parent,
            is_active=validated_data.get("is_active", True),
        )


def update_category(shop_id, category_id, actor, validated_data):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        locked_cats = list(
            ProductCategory.objects.select_for_update().filter(shop=shop).order_by("id")
        )
        target = next((c for c in locked_cats if str(c.id) == str(category_id)), None)
        if not target:
            raise ValidationError({"category_id": "Category does not belong to this shop."})

        if "name" in validated_data:
            new_name = validated_data["name"].strip()
            if any(c.id != target.id and c.name.lower() == new_name.lower() for c in locked_cats):
                raise ValidationError({"name": "Category name already exists in this shop."})
            target.name = new_name

        if "parent_id" in validated_data:
            parent_id = validated_data["parent_id"]
            if parent_id is None:
                target.parent = None
            else:
                if str(parent_id) == str(target.id):
                    raise ValidationError({"parent_id": "Category cannot be its own parent."})
                cat_map = {c.id: c for c in locked_cats}
                parent = next((c for c in locked_cats if str(c.id) == str(parent_id)), None)
                if not parent:
                    raise ValidationError({"parent_id": "Parent category does not belong to this shop."})

                visited = set()
                cursor = parent
                while cursor is not None:
                    if cursor.id == target.id:
                        raise ValidationError(
                            {"parent_id": "Invalid category hierarchy: circular parent relationship detected."}
                        )
                    if cursor.id in visited:
                        break
                    visited.add(cursor.id)
                    cursor = cat_map.get(cursor.parent_id)

                target.parent = parent

        if "is_active" in validated_data:
            target.is_active = validated_data["is_active"]

        target.save()
        return target


def deactivate_category(shop_id, category_id, actor):
    return update_category(shop_id, category_id, actor, {"is_active": False})


# =============================================================================
# PRODUCT SERVICES
# =============================================================================


def create_product(shop_id, actor, validated_data):
    """
    Create a shop-isolated Product.
    ALWAYS starts in ProductStatus.DRAFT; never auto-activates.
    """
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        locked_cats = list(
            ProductCategory.objects.select_for_update().filter(shop=shop).order_by("id")
        )
        category = None
        category_id = validated_data.get("category_id")
        if category_id:
            category = next((c for c in locked_cats if str(c.id) == str(category_id)), None)
            if not category:
                raise ValidationError({"category_id": "Category does not belong to this shop."})
            if not category.is_active:
                raise ValidationError({"category_id": "Cannot assign an inactive category to a new product."})

        # Lock per-shop catalog sequence counter to serialize monotonic product_code allocation
        counter = _lock_shop_catalog_counter(shop)

        raw_code = validated_data.get("product_code")
        if raw_code:
            product_code = _normalize_code(raw_code, "product_code")
            if Product.objects.filter(shop=shop, product_code=product_code).exists():
                raise ValidationError({"product_code": "A product with this code already exists in this shop."})
            manual_seq = _extract_product_code_seq(product_code)
            if manual_seq and manual_seq >= counter.next_product_seq:
                counter.next_product_seq = manual_seq + 1
                counter.save(update_fields=["next_product_seq", "updated_at"])
        else:
            product_code = _allocate_next_product_code(shop, counter=counter)

        base_price = _parse_non_negative_decimal(validated_data.get("base_price"), "base_price")

        return _create_with_unique_slug(
            Product,
            shop,
            validated_data["name"].strip(),
            {
                "unique_product_code_per_shop": {"product_code": "Product code already exists in this shop."},
            },
            category=category,
            product_code=product_code,
            brand=validated_data.get("brand", "").strip(),
            description=validated_data.get("description", ""),
            gender_audience=validated_data.get("gender_audience", Product._meta.get_field("gender_audience").default),
            fabric=validated_data.get("fabric", "").strip(),
            fit=validated_data.get("fit", "").strip(),
            season=validated_data.get("season", "").strip(),
            care_instructions=validated_data.get("care_instructions", ""),
            base_price=base_price,
            status=ProductStatus.DRAFT,
            track_serial_numbers=bool(validated_data.get("track_serial_numbers", False)),
        )


def update_product(shop_id, product_id, actor, validated_data):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        locked_cats = list(
            ProductCategory.objects.select_for_update().filter(shop=shop).order_by("id")
        )
        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})
        if product.status == ProductStatus.ARCHIVED:
            raise ValidationError("Archived products cannot be edited.")

        if "category_id" in validated_data:
            cat_id = validated_data["category_id"]
            if cat_id is None:
                product.category = None
            elif str(cat_id) != str(product.category_id or ""):
                category = next((c for c in locked_cats if str(c.id) == str(cat_id)), None)
                if not category:
                    raise ValidationError({"category_id": "Category does not belong to this shop."})
                if not category.is_active:
                    raise ValidationError({"category_id": "Cannot assign an inactive category to a product."})
                product.category = category

        if "base_price" in validated_data:
            product.base_price = _parse_non_negative_decimal(validated_data["base_price"], "base_price")

        if "name" in validated_data:
            product.name = validated_data["name"].strip()
        if "description" in validated_data:
            product.description = validated_data["description"]
        if "gender_audience" in validated_data:
            product.gender_audience = validated_data["gender_audience"]
        if "care_instructions" in validated_data:
            product.care_instructions = validated_data["care_instructions"]
        if "track_serial_numbers" in validated_data:
            requested_tracked = bool(validated_data["track_serial_numbers"])
            if product.track_serial_numbers and not requested_tracked:
                has_active_serials = ItemSerialNumber.objects.filter(
                    product=product,
                    status__in=[
                        SerialStatus.IN_STOCK,
                        SerialStatus.RESERVED,
                        SerialStatus.RETURNED,
                    ],
                ).exists()
                if has_active_serials:
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot disable serial tracking while in-stock, reserved, "
                                "or returned serial numbers remain for this product."
                            )
                        }
                    )
            elif not product.track_serial_numbers and requested_tracked:
                from django.apps import apps

                POSSaleItem = apps.get_model("pos", "POSSaleItem")
                if POSSaleItem.objects.filter(
                    variant__product=product,
                    sale__status="DRAFT",
                ).exists():
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot enable serial tracking while draft POS sales exist for this product."
                            )
                        }
                    )

                ShopOrderItem = apps.get_model("orders", "ShopOrderItem")
                if (
                    ShopOrderItem.objects.filter(variant__product=product)
                    .filter(
                        Q(reserved_quantity__gt=0)
                        | Q(
                            shop_order__status__in=[
                                "PENDING_PAYMENT",
                                "CONFIRMED",
                                "PACKED",
                                "READY_FOR_PICKUP",
                                "DISPATCHED",
                            ]
                        )
                    )
                    .exists()
                ):
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot enable serial tracking while active or reserved marketplace orders exist for this product."
                            )
                        }
                    )

                BranchTransferItem = apps.get_model("inventory", "BranchTransferItem")
                if BranchTransferItem.objects.filter(
                    variant__product=product,
                    transfer__status__in=["DRAFT", "DISPATCHED"],
                ).exists():
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot enable serial tracking while open or in-transit branch transfers exist for this product."
                            )
                        }
                    )

                POSReturnItem = apps.get_model("pos", "POSReturnItem")
                if POSReturnItem.objects.filter(
                    variant__product=product,
                    pos_return__status__in=["DRAFT", "INSPECTED", "APPROVED"],
                ).exists():
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot enable serial tracking while open POS returns exist for this product."
                            )
                        }
                    )

                ShopOrderReturnItem = apps.get_model("orders", "ShopOrderReturnItem")
                if ShopOrderReturnItem.objects.filter(
                    variant__product=product,
                    order_return__status__in=["REQUESTED", "INSPECTED"],
                ).exists():
                    raise ValidationError(
                        {
                            "track_serial_numbers": (
                                "Cannot enable serial tracking while open marketplace order returns exist for this product."
                            )
                        }
                    )
            product.track_serial_numbers = requested_tracked

        for field in ["brand", "fabric", "fit", "season"]:
            if field in validated_data:
                setattr(product, field, validated_data[field].strip())

        product.save()
        return product


def activate_product(shop_id, product_id, actor):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})
        if product.status == ProductStatus.ACTIVE:
            return product

        product.status = ProductStatus.ACTIVE
        product.save(update_fields=["status", "updated_at"])
        return product


def archive_product(shop_id, product_id, actor):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})

        product.status = ProductStatus.ARCHIVED
        product.save(update_fields=["status", "updated_at"])
        return product


# =============================================================================
# VARIANT & SKU SERVICES
# =============================================================================


def create_variant(shop_id, product_id, actor, validated_data):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})
        if product.status == ProductStatus.ARCHIVED:
            raise ValidationError("Cannot add variants to an archived product.")

        # Lock per-shop catalog counter and existing shop variants to protect monotonic sequences & uniqueness
        counter = _lock_shop_catalog_counter(shop)
        shop_variants = list(
            ProductVariant.objects.select_for_update().filter(shop=shop).order_by("id")
        )

        size = validated_data["size"].strip()
        color = validated_data["color"].strip()
        if not size or not color:
            raise ValidationError("Both size and color are required.")

        if any(
            v.product_id == product.id
            and v.size.lower() == size.lower()
            and v.color.lower() == color.lower()
            for v in shop_variants
        ):
            raise ValidationError(
                {"non_field_errors": "A variant with this size and color already exists for this product."}
            )

        raw_sku = validated_data.get("sku")
        if raw_sku:
            sku = _normalize_code(raw_sku, "sku")
            if any(v.sku == sku for v in shop_variants):
                raise ValidationError({"sku": "A variant with this SKU already exists in this shop."})
        else:
            sku = _generate_next_variant_sku(shop, product, color, size)

        barcode_type = validated_data.get("barcode_type", BarcodeType.INTERNAL_CODE128)
        raw_barcode = validated_data.get("internal_barcode", "")
        if barcode_type == BarcodeType.NONE:
            internal_barcode = ""
        elif raw_barcode:
            internal_barcode = _normalize_code(raw_barcode, "internal_barcode")
            if any(v.internal_barcode == internal_barcode for v in shop_variants if v.internal_barcode):
                raise ValidationError({"internal_barcode": "This internal barcode is already assigned in this shop."})
            manual_bc_seq = _extract_barcode_seq(shop, internal_barcode)
            if manual_bc_seq and manual_bc_seq >= counter.next_barcode_seq:
                counter.next_barcode_seq = manual_bc_seq + 1
                counter.save(update_fields=["next_barcode_seq", "updated_at"])
        else:
            internal_barcode = _allocate_next_internal_barcode(shop, counter=counter)

        price_override = _parse_non_negative_decimal(validated_data.get("price_override"), "price_override")

        return ProductVariant.objects.create(
            shop=shop,
            product=product,
            sku=sku,
            internal_barcode=internal_barcode,
            barcode_type=barcode_type,
            size=size,
            color=color,
            price_override=price_override,
            is_active=validated_data.get("is_active", True),
        )


def update_variant(shop_id, product_id, variant_id, actor, validated_data):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})
        if product.status == ProductStatus.ARCHIVED:
            raise ValidationError("Cannot edit variants of an archived product.")

        shop_variants = list(
            ProductVariant.objects.select_for_update().filter(shop=shop).order_by("id")
        )
        target = next((v for v in shop_variants if v.product_id == product.id and str(v.id) == str(variant_id)), None)
        if not target:
            raise ValidationError({"variant_id": "Variant not found for this product."})

        new_size = validated_data.get("size", target.size).strip()
        new_color = validated_data.get("color", target.color).strip()
        if any(
            v.id != target.id
            and v.product_id == product.id
            and v.size.lower() == new_size.lower()
            and v.color.lower() == new_color.lower()
            for v in shop_variants
        ):
            raise ValidationError(
                {"non_field_errors": "Another variant with this size and color already exists for this product."}
            )

        if "price_override" in validated_data:
            target.price_override = _parse_non_negative_decimal(validated_data["price_override"], "price_override")

        target.size = new_size
        target.color = new_color
        if "is_active" in validated_data:
            target.is_active = validated_data["is_active"]

        target.save()
        return target


def deactivate_variant(shop_id, product_id, variant_id, actor):
    return update_variant(shop_id, product_id, variant_id, actor, {"is_active": False})


# =============================================================================
# PRODUCT IMAGE SERVICES
# =============================================================================


def upload_product_image(shop_id, product_id, actor, uploaded_file, validated_data):
    """
    Validate image server-side with Pillow, then store metadata under locks.
    Allowed for Shop-Wide Managers and active SHOP_STAFF (on ACTIVE shops/products only).
    Cleans up newly written storage files if the database operation fails or rolls back.
    """
    file_meta = _validate_image_file(uploaded_file)
    saved_storage_name = None

    try:
        with transaction.atomic():
            _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
            product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
            if not product:
                raise ValidationError({"product_id": "Product not found in this shop."})

            _require_image_manager(shop, caller_org_mem, caller_shop_mem, product)

            locked_variants = list(
                ProductVariant.objects.select_for_update().filter(product=product).order_by("id")
            )
            locked_images = list(
                ProductImage.objects.select_for_update().filter(product=product).order_by("id")
            )

            if len(locked_images) >= MAX_IMAGES_PER_PRODUCT:
                raise ValidationError(
                    {"image": f"Maximum limit of {MAX_IMAGES_PER_PRODUCT} images per product reached."}
                )

            variant = None
            variant_id = validated_data.get("variant_id")
            if variant_id:
                variant = next((v for v in locked_variants if str(v.id) == str(variant_id)), None)
                if not variant:
                    raise ValidationError({"variant_id": "Variant does not belong to this product."})

            req_primary = validated_data.get("is_primary", False)
            has_primary = any(img.is_primary for img in locked_images)
            if not has_primary:
                req_primary = True
            elif req_primary:
                for img in locked_images:
                    if img.is_primary:
                        img.is_primary = False
                        img.save(update_fields=["is_primary", "updated_at"])

            if "display_order" in validated_data and validated_data["display_order"] is not None:
                display_order = validated_data["display_order"]
            else:
                display_order = max((img.display_order for img in locked_images), default=-1) + 1

            img_record = ProductImage(
                product=product,
                variant=variant,
                original_filename=file_meta["original_filename"],
                content_type=file_meta["content_type"],
                file_size_bytes=file_meta["file_size_bytes"],
                width=file_meta["width"],
                height=file_meta["height"],
                alt_text=validated_data.get("alt_text", "").strip(),
                photo_type=validated_data.get("photo_type", ProductPhotoType.OTHER),
                display_order=display_order,
                is_primary=req_primary,
            )
            upload_path = catalog_image_upload_path(
                img_record, getattr(uploaded_file, "name", "")
            )
            saved_storage_name = default_storage.save(upload_path, uploaded_file)
            img_record.image.name = saved_storage_name
            img_record.save()
            if transaction.get_rollback():
                raise RuntimeError("Database transaction marked for rollback during image upload.")
            return img_record
    except Exception:
        if saved_storage_name:
            try:
                default_storage.delete(saved_storage_name)
            except Exception:
                pass
        raise


def update_product_image(shop_id, product_id, image_id, actor, validated_data):
    """
    Update image metadata (variant, angle/photo_type, alt_text, display_order) and/or
    safely replace the stored image file. Cleans up newly saved files on DB rollback
    and removes the superseded storage file only after transaction commit.
    """
    new_file = validated_data.get("image")
    file_meta = _validate_image_file(new_file) if new_file is not None else None
    new_storage_name = None

    try:
        with transaction.atomic():
            _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
            product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
            if not product:
                raise ValidationError({"product_id": "Product not found in this shop."})

            _require_image_manager(shop, caller_org_mem, caller_shop_mem, product)

            locked_variants = list(
                ProductVariant.objects.select_for_update().filter(product=product).order_by("id")
            )
            locked_images = list(
                ProductImage.objects.select_for_update().filter(product=product).order_by("id")
            )
            target = next((img for img in locked_images if str(img.id) == str(image_id)), None)
            if not target:
                raise ValidationError({"image_id": "Product image not found for this product."})

            if "variant_id" in validated_data:
                vid = validated_data["variant_id"]
                if vid is None:
                    target.variant = None
                else:
                    variant = next((v for v in locked_variants if str(v.id) == str(vid)), None)
                    if not variant:
                        raise ValidationError({"variant_id": "Variant does not belong to this product."})
                    target.variant = variant

            if "photo_type" in validated_data:
                target.photo_type = validated_data["photo_type"]
            if "alt_text" in validated_data:
                target.alt_text = validated_data["alt_text"].strip()
            if "display_order" in validated_data:
                target.display_order = validated_data["display_order"]

            old_storage_name = None
            if new_file is not None:
                old_storage_name = target.image.name
                upload_path = catalog_image_upload_path(target, getattr(new_file, "name", ""))
                new_storage_name = default_storage.save(upload_path, new_file)
                target.image.name = new_storage_name
                target.original_filename = file_meta["original_filename"]
                target.content_type = file_meta["content_type"]
                target.file_size_bytes = file_meta["file_size_bytes"]
                target.width = file_meta["width"]
                target.height = file_meta["height"]

            target.save()
            if transaction.get_rollback():
                raise RuntimeError("Database transaction marked for rollback during image update.")

            if old_storage_name and old_storage_name != new_storage_name:
                transaction.on_commit(lambda name=old_storage_name: default_storage.delete(name))

            return target
    except Exception:
        if new_storage_name:
            try:
                default_storage.delete(new_storage_name)
            except Exception:
                pass
        raise


def set_primary_product_image(shop_id, product_id, image_id, actor):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})

        _require_image_manager(shop, caller_org_mem, caller_shop_mem, product)

        locked_images = list(
            ProductImage.objects.select_for_update().filter(product=product).order_by("id")
        )
        target = next((img for img in locked_images if str(img.id) == str(image_id)), None)
        if not target:
            raise ValidationError({"image_id": "Product image not found for this product."})

        if target.is_primary:
            return target

        for img in locked_images:
            if img.is_primary and img.id != target.id:
                img.is_primary = False
                img.save(update_fields=["is_primary", "updated_at"])

        target.is_primary = True
        target.save(update_fields=["is_primary", "updated_at"])
        return target


def reorder_product_images(shop_id, product_id, actor, ordered_image_ids):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})

        _require_image_manager(shop, caller_org_mem, caller_shop_mem, product)

        locked_images = list(
            ProductImage.objects.select_for_update().filter(product=product).order_by("id")
        )
        existing_map = {str(img.id): img for img in locked_images}
        provided_ids = [str(i) for i in ordered_image_ids]

        if len(provided_ids) != len(set(provided_ids)) or set(provided_ids) != set(existing_map.keys()):
            raise ValidationError(
                {"image_ids": "ordered image_ids must contain every existing image of this product exactly once."}
            )

        for idx, img_id in enumerate(provided_ids):
            img = existing_map[img_id]
            if img.display_order != idx:
                img.display_order = idx
                img.save(update_fields=["display_order", "updated_at"])

        return list(
            ProductImage.objects.filter(product=product).order_by("-is_primary", "display_order", "created_at")
        )


def delete_product_image(shop_id, product_id, image_id, actor):
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        product = Product.objects.select_for_update().filter(pk=product_id, shop=shop).first()
        if not product:
            raise ValidationError({"product_id": "Product not found in this shop."})

        _require_image_manager(shop, caller_org_mem, caller_shop_mem, product)

        locked_images = list(
            ProductImage.objects.select_for_update()
            .filter(product=product)
            .order_by("display_order", "created_at", "id")
        )
        target = next((img for img in locked_images if str(img.id) == str(image_id)), None)
        if not target:
            raise ValidationError({"image_id": "Product image not found for this product."})

        was_primary = target.is_primary
        storage_name = target.image.name
        target.delete()

        if was_primary:
            remaining = [img for img in locked_images if img.id != target.id]
            if remaining:
                next_primary = remaining[0]
                next_primary.is_primary = True
                next_primary.save(update_fields=["is_primary", "updated_at"])

        if storage_name:
            transaction.on_commit(lambda name=storage_name: default_storage.delete(name))


def resolve_catalog_qr(
    shop,
    is_manager: bool,
    qr_raw: str = "",
    product_id=None,
    variant_id=None,
    serial_id=None,
    request=None,
) -> dict:
    """
    Resolve an authenticated RetailOne QR payload or product/variant/serial UUID into
    non-secret catalog metadata while enforcing tenant and visibility rules.
    """
    clean_qr = (qr_raw or "").strip()
    resolved_prod_id = parse_optional_uuid(product_id, "product_id")
    resolved_var_id = parse_optional_uuid(variant_id, "variant_id")
    resolved_ser_id = parse_optional_uuid(serial_id, "serial_id")

    if clean_qr:
        parsed = parse_catalog_qr_target(clean_qr)
        if parsed is None:
            raise ValidationError({"qr": "Unrecognized RetailOne QR payload."})
        qr_shop_id, qr_prod_id, qr_var_id, qr_ser_id = parsed
        if qr_shop_id != shop.id:
            raise PermissionDenied("Scanned QR code belongs to a different shop.")
        if resolved_prod_id is not None and qr_prod_id is not None and resolved_prod_id != qr_prod_id:
            raise ValidationError({"qr": "QR payload conflicts with provided product_id."})
        if resolved_var_id is not None and qr_var_id is not None and resolved_var_id != qr_var_id:
            raise ValidationError({"qr": "QR payload conflicts with provided variant_id."})
        if resolved_ser_id is not None and qr_ser_id is not None and resolved_ser_id != qr_ser_id:
            raise ValidationError({"qr": "QR payload conflicts with provided serial_id."})
        resolved_prod_id = resolved_prod_id or qr_prod_id
        resolved_var_id = resolved_var_id or qr_var_id
        resolved_ser_id = resolved_ser_id or qr_ser_id

    if resolved_prod_id is None and resolved_var_id is None and resolved_ser_id is None:
        raise ValidationError({"product_id": "Provide product_id, variant_id, serial_id, or a RetailOne QR payload."})

    serial_item = None
    if resolved_ser_id is not None:
        ser_qs = ItemSerialNumber.objects.filter(pk=resolved_ser_id, shop=shop).select_related(
            "product", "product__category", "variant", "branch"
        )
        if not is_manager:
            ser_qs = ser_qs.filter(product__status=ProductStatus.ACTIVE).filter(
                Q(variant__isnull=True) | Q(variant__is_active=True)
            )
        serial_item = get_object_or_404(ser_qs)
        if resolved_prod_id is not None and serial_item.product_id != resolved_prod_id:
            raise ValidationError({"qr": "Serial item does not belong to provided product_id."})
        if resolved_var_id is not None and serial_item.variant_id != resolved_var_id:
            raise ValidationError({"qr": "Serial item does not belong to provided variant_id."})
        product = serial_item.product
        variant = serial_item.variant
    elif resolved_var_id is not None:
        var_qs = ProductVariant.objects.filter(pk=resolved_var_id, shop=shop).select_related(
            "product", "product__category"
        )
        if resolved_prod_id is not None:
            var_qs = var_qs.filter(product_id=resolved_prod_id)
        if not is_manager:
            var_qs = var_qs.filter(is_active=True, product__status=ProductStatus.ACTIVE)
        variant = get_object_or_404(var_qs)
        product = variant.product
    else:
        variant = None
        prod_qs = Product.objects.filter(pk=resolved_prod_id, shop=shop).select_related("category")
        if not is_manager:
            prod_qs = prod_qs.filter(status=ProductStatus.ACTIVE)
        product = get_object_or_404(prod_qs)

    effective_price = None
    if variant is not None:
        raw_eff = variant.price_override if variant.price_override is not None else product.base_price
        effective_price = f"{raw_eff:.2f}" if raw_eff is not None else None

    if serial_item is not None:
        entity_type = "SERIAL"
    elif variant is not None:
        entity_type = "VARIANT"
    else:
        entity_type = "PRODUCT"

    return {
        "entity_type": entity_type,
        "is_public_verification": False,
        "qr_url": build_catalog_qr_payload(
            request,
            shop.id,
            product.id,
            variant.id if variant is not None else None,
            serial_item.id if serial_item is not None else None,
        ),
        "shop": {
            "id": str(shop.id),
            "code": shop.code,
            "name": shop.name,
            "currency": shop.currency,
            "status": shop.status,
        },
        "product": {
            "id": str(product.id),
            "product_code": product.product_code,
            "name": product.name,
            "slug": product.slug,
            "brand": product.brand,
            "status": product.status,
            "category_name": product.category.name if product.category else None,
            "gender_audience": product.gender_audience,
            "track_serial_numbers": product.track_serial_numbers,
            "base_price": f"{product.base_price:.2f}" if product.base_price is not None else None,
        },
        "variant": (
            {
                "id": str(variant.id),
                "sku": variant.sku,
                "internal_barcode": variant.internal_barcode,
                "barcode_type": variant.barcode_type,
                "size": variant.size,
                "color": variant.color,
                "price_override": f"{variant.price_override:.2f}" if variant.price_override is not None else None,
                "effective_price": effective_price,
                "is_active": variant.is_active,
            }
            if variant is not None
            else None
        ),
        "serial": (
            {
                "id": str(serial_item.id),
                "serial_number": serial_item.serial_number,
                "status": serial_item.status,
                "branch_id": str(serial_item.branch_id) if serial_item.branch_id else None,
                "branch_code": serial_item.branch.code if serial_item.branch_id else None,
                "branch_name": serial_item.branch.name if serial_item.branch_id else None,
                "variant_id": str(serial_item.variant_id) if serial_item.variant_id else None,
                "product_id": str(serial_item.product_id),
            }
            if serial_item is not None
            else None
        ),
    }


# =============================================================================
# ITEM SERIAL NUMBER DOMAIN HELPERS (LOCKED PRIMITIVES & METADATA SERVICES)
# =============================================================================


def normalize_and_validate_serial_code(raw_value, field_name: str = "serial_number") -> str:
    return _normalize_code(raw_value, field_name)


def allocate_next_serial_number_locked(shop, counter=None) -> str:
    return _allocate_next_serial_number(shop, counter=counter)


def create_serial_event(
    *,
    serial_item: ItemSerialNumber,
    from_status: str,
    to_status: str,
    from_branch=None,
    to_branch=None,
    reference_type: str = "",
    reference_id=None,
    reference_code: str = "",
    reason: str = "",
    notes: str = "",
    actor=None,
) -> ItemSerialEvent:
    return ItemSerialEvent.objects.create(
        shop=serial_item.shop,
        serial_item=serial_item,
        from_status=from_status,
        to_status=to_status,
        from_branch=from_branch,
        branch=to_branch,
        reference_type=(reference_type or "").strip()[:32],
        reference_id=reference_id,
        reference_code=(reference_code or "").strip()[:64],
        reason=(reason or "").strip()[:255],
        notes=(notes or "").strip(),
        actor=actor,
    )


def mint_serial_record_locked(
    *,
    shop,
    product: Product,
    variant: ProductVariant | None,
    branch: Branch | None,
    actor,
    serial_number: str | None = None,
    status: str = SerialStatus.IN_STOCK,
    reference_type: str = "",
    reference_id=None,
    reference_code: str = "",
    notes: str = "",
    reason: str = "Initial serial registration",
) -> ItemSerialNumber:
    """
    Create one atomic ItemSerialNumber + ItemSerialEvent under caller-held shop/product/variant/branch locks.
    Allocates ITEM-000001 monotonically when `serial_number` is omitted, or validates & advances counter when manual.
    """
    if not product.track_serial_numbers:
        raise ValidationError(
            {"product": f"Serial tracking is not enabled on product '{product.product_code}'."}
        )
    if product.shop_id != shop.id:
        raise ValidationError({"product": "Product does not belong to this shop."})
    if variant is not None and (variant.shop_id != shop.id or variant.product_id != product.id):
        raise ValidationError({"variant": "Variant does not belong to this product/shop."})
    if branch is not None and branch.shop_id != shop.id:
        raise ValidationError({"branch": "Branch does not belong to this shop."})

    counter = _lock_shop_catalog_counter(shop)
    if serial_number:
        norm_serial = _normalize_code(serial_number, "serial_number")
        if ItemSerialNumber.objects.filter(shop=shop, serial_number=norm_serial).exists():
            raise ValidationError(
                {"serial_number": f"Serial number '{norm_serial}' already exists in this shop."}
            )
        manual_seq = _extract_serial_seq(norm_serial)
        if manual_seq and manual_seq >= counter.next_serial_seq:
            counter.next_serial_seq = manual_seq + 1
            counter.save(update_fields=["next_serial_seq", "updated_at"])
    else:
        norm_serial = _allocate_next_serial_number(shop, counter=counter)

    now = timezone.now()
    clean_notes = (notes or "").strip()
    clean_ref_type = (reference_type or "").strip()[:32]
    clean_ref_code = (reference_code or "").strip()[:64]

    serial_item = ItemSerialNumber.objects.create(
        shop=shop,
        product=product,
        variant=variant,
        branch=branch,
        serial_number=norm_serial,
        status=status,
        reference_type=clean_ref_type,
        reference_id=reference_id,
        reference_code=clean_ref_code,
        notes=clean_notes,
        created_by=actor,
        updated_by=actor,
        status_changed_at=now,
    )
    create_serial_event(
        serial_item=serial_item,
        from_status="",
        to_status=status,
        from_branch=None,
        to_branch=branch,
        reference_type=clean_ref_type,
        reference_id=reference_id,
        reference_code=clean_ref_code,
        reason=reason,
        notes=clean_notes,
        actor=actor,
    )
    return serial_item


def transition_serial_record_locked(
    serial_item: ItemSerialNumber,
    *,
    target_status: str,
    actor,
    branch=None,
    update_branch: bool = False,
    reference_type: str | None = None,
    reference_id=None,
    reference_code: str | None = None,
    reason: str = "",
    notes: str | None = None,
    allow_same_status: bool = False,
) -> ItemSerialNumber:
    """
    Enforce ALLOWED_SERIAL_TRANSITIONS on a caller-locked ItemSerialNumber row and append ItemSerialEvent.
    Only authorized domain workflows (inventory, POS, orders) should invoke status/branch transitions.
    """
    old_status = serial_item.status
    old_branch = serial_item.branch

    if target_status != old_status:
        allowed = ALLOWED_SERIAL_TRANSITIONS.get(old_status, set())
        if target_status not in allowed:
            raise ValidationError(
                {
                    "serial_number": (
                        f"Invalid lifecycle transition for serial '{serial_item.serial_number}': "
                        f"'{old_status}' -> '{target_status}'."
                    )
                }
            )
        serial_item.status = target_status
        serial_item.status_changed_at = timezone.now()
    elif not allow_same_status:
        raise ValidationError(
            {
                "serial_number": (
                    f"Serial '{serial_item.serial_number}' is already in '{old_status}' status."
                )
            }
        )

    new_branch = old_branch
    if update_branch:
        if branch is not None and branch.shop_id != serial_item.shop_id:
            raise ValidationError({"branch": "Branch does not belong to the serial item's shop."})
        serial_item.branch = branch
        new_branch = branch

    if reference_type is not None:
        serial_item.reference_type = (reference_type or "").strip()[:32]
        serial_item.reference_id = reference_id
        serial_item.reference_code = (reference_code or "").strip()[:64]

    if notes is not None:
        serial_item.notes = (notes or "").strip()

    serial_item.updated_by = actor
    serial_item.save()

    create_serial_event(
        serial_item=serial_item,
        from_status=old_status,
        to_status=serial_item.status,
        from_branch=old_branch,
        to_branch=new_branch,
        reference_type=(reference_type if reference_type is not None else serial_item.reference_type),
        reference_id=(reference_id if reference_type is not None else serial_item.reference_id),
        reference_code=(reference_code if reference_type is not None else serial_item.reference_code),
        reason=reason or f"Lifecycle transition {old_status} -> {serial_item.status}",
        notes=serial_item.notes,
        actor=actor,
    )
    return serial_item


def update_serial_notes(shop_id, serial_id, actor, validated_data):
    """
    Safely update non-workflow descriptive `notes` on an ItemSerialNumber without
    modifying lifecycle status, branch location, or inventory quantities.
    """
    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = _lock_shop_context(shop_id, actor)
        _require_catalog_manager(caller_org_mem, caller_shop_mem)

        serial_item = (
            ItemSerialNumber.objects.select_for_update()
            .filter(pk=serial_id, shop=shop)
            .first()
        )
        if not serial_item:
            raise ValidationError({"serial_id": "Serial number record not found in this shop."})

        new_notes = (validated_data.get("notes") or "").strip()
        if new_notes != serial_item.notes:
            serial_item.notes = new_notes
            serial_item.updated_by = actor
            serial_item.save(update_fields=["notes", "updated_by", "updated_at"])
            create_serial_event(
                serial_item=serial_item,
                from_status=serial_item.status,
                to_status=serial_item.status,
                from_branch=serial_item.branch,
                to_branch=serial_item.branch,
                reference_type="NOTES",
                reference_id=serial_item.id,
                reference_code=serial_item.serial_number,
                reason="Serial notes updated",
                notes=new_notes,
                actor=actor,
            )
        return serial_item
