import re
import uuid

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email as django_validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.inventory import services as inv_services
from apps.shops.models import AssignmentStatus, BranchAccessScope, BranchAssignment, BranchRole, BranchStatus, ShopRole, ShopStatus

from .models import (
    Customer,
    CustomerOperation,
    CustomerOperationType,
    CustomerStatus,
    ShopCustomerCounter,
)

PHONE_STRIP_RE = re.compile(r"[\s\-\(\)\.]+")
PHONE_FORMAT_RE = re.compile(r"^\+?\d+$")
INDIAN_MOBILE_10_RE = re.compile(r"^[6-9]\d{9}$")


def normalize_phone(raw_phone: str) -> str:
    """
    Canonicalize customer phone numbers for consistent search and duplicate detection.
    - Blank/whitespace returns "".
    - Strips spaces, dashes, parentheses, and dots.
    - Maps 10-digit Indian mobile numbers ([6-9]XXXXXXXXX), 0+10 digits, and 91+10 digits to +91XXXXXXXXXX.
    - Preserves explicit international +<7..15 digits> E.164 format or plain 7..15 digits.
    """
    cleaned = PHONE_STRIP_RE.sub("", (raw_phone or "").strip())
    if not cleaned:
        return ""
    if not PHONE_FORMAT_RE.match(cleaned):
        raise ValidationError({"phone": "Phone number may only contain digits, spaces, '-', '()', and an optional leading '+'."})

    has_plus = cleaned.startswith("+")
    digits = cleaned[1:] if has_plus else cleaned
    if len(digits) < 7 or len(digits) > 15:
        raise ValidationError({"phone": "Phone number must contain between 7 and 15 digits."})

    if not has_plus:
        if len(digits) == 10 and INDIAN_MOBILE_10_RE.match(digits):
            return f"+91{digits}"
        if len(digits) == 11 and digits.startswith("0") and INDIAN_MOBILE_10_RE.match(digits[1:]):
            return f"+91{digits[1:]}"
        if len(digits) == 12 and digits.startswith("91") and INDIAN_MOBILE_10_RE.match(digits[2:]):
            return f"+91{digits[2:]}"
        return digits

    if len(digits) == 12 and digits.startswith("91") and INDIAN_MOBILE_10_RE.match(digits[2:]):
        return f"+91{digits[2:]}"
    if digits.startswith("0"):
        raise ValidationError({"phone": "Country code after '+' cannot start with 0."})
    return f"+{digits}"


def normalize_email(raw_email: str) -> str:
    cleaned = (raw_email or "").strip().lower()
    if not cleaned:
        return ""
    try:
        django_validate_email(cleaned)
    except DjangoValidationError as exc:
        raise ValidationError({"email": "Enter a valid email address."}) from exc
    return cleaned


def serialize_customer_summary_dict(customer: Customer) -> dict:
    """Lightweight directory summary minimizing unnecessary PII in list responses."""
    return {
        "id": str(customer.id),
        "shop_id": str(customer.shop_id),
        "home_branch_id": str(customer.home_branch_id) if customer.home_branch_id else None,
        "home_branch_name": customer.home_branch.name if customer.home_branch_id else None,
        "home_branch_code": customer.home_branch.code if customer.home_branch_id else None,
        "customer_code": customer.customer_code,
        "full_name": customer.full_name,
        "phone": customer.phone,
        "email": customer.email,
        "status": customer.status,
        "created_at": customer.created_at.isoformat() if customer.created_at else None,
    }


def serialize_customer_dict(customer: Customer) -> dict:
    """Full CRM profile representation stored for detail views and idempotent replays."""
    return {
        **serialize_customer_summary_dict(customer),
        "marketing_opt_in": customer.marketing_opt_in,
        "notes": customer.notes,
        "created_by_id": str(customer.created_by_id),
        "created_by_email": customer.created_by.email,
        "updated_by_id": str(customer.updated_by_id) if customer.updated_by_id else None,
        "updated_by_email": customer.updated_by.email if customer.updated_by else None,
        "updated_at": customer.updated_at.isoformat() if customer.updated_at else None,
    }


def _lock_shop_customer_counter(shop) -> ShopCustomerCounter:
    counter = ShopCustomerCounter.objects.select_for_update().filter(shop=shop).first()
    if counter is None:
        try:
            with transaction.atomic():
                ShopCustomerCounter.objects.create(shop=shop)
        except IntegrityError:
            pass
        counter = ShopCustomerCounter.objects.select_for_update().get(shop=shop)
    return counter


def _allocate_customer_code(shop) -> str:
    counter = _lock_shop_customer_counter(shop)
    seq = counter.next_customer_seq
    counter.next_customer_seq = seq + 1
    counter.save(update_fields=["next_customer_seq", "updated_at"])
    return f"CUS-{seq:05d}"


def _resolve_idempotency_key(raw_header_key=None, body_key=None, mandatory=False):
    if mandatory or raw_header_key is not None or body_key is not None:
        return inv_services.resolve_idempotency_key(raw_header_key, body_key)
    return None


def _check_customer_idempotency(shop, op_type, target_id, key, payload):
    req_hash = inv_services.compute_request_hash(op_type, shop.id, target_id, payload)
    if key is None:
        return None, req_hash, None, None, False
    existing = CustomerOperation.objects.filter(shop=shop, idempotency_key=key).first()
    if existing:
        if existing.request_hash == req_hash:
            return key, req_hash, existing.response_status, existing.response_payload, True
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, target, or request payload."
        )
    return key, req_hash, None, None, False


def _record_customer_op(
    shop,
    op_type,
    key,
    req_hash,
    status_code,
    payload_out,
    actor,
    branch=None,
    reference_type="CUSTOMER",
    reference_id=None,
    reference_code="",
):
    if key is None:
        return None
    return CustomerOperation.objects.create(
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


def has_customer_operator_access(shop, org_mem, shop_mem) -> bool:
    if inv_services._is_shop_wide_inventory_manager(org_mem, shop_mem):
        return True
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return False
    if shop_mem.role == ShopRole.SHOP_STAFF and shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        return True
    if shop_mem.scope == BranchAccessScope.ASSIGNED_BRANCHES and shop_mem.role in (
        ShopRole.SHOP_MANAGER,
        ShopRole.SHOP_STAFF,
    ):
        return BranchAssignment.objects.filter(
            shop_membership=shop_mem,
            status=AssignmentStatus.ACTIVE,
            role__in=[BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF],
            branch__shop=shop,
        ).exists()
    return False


def has_customer_manager_access(shop, org_mem, shop_mem) -> bool:
    if inv_services._is_shop_wide_inventory_manager(org_mem, shop_mem):
        return True
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE or shop_mem.role != ShopRole.SHOP_MANAGER:
        return False
    return BranchAssignment.objects.filter(
        shop_membership=shop_mem,
        status=AssignmentStatus.ACTIVE,
        role=BranchRole.BRANCH_MANAGER,
        branch__shop=shop,
    ).exists()


def _assert_customer_operator(shop, org_mem, shop_mem, branch=None):
    if branch is not None:
        inv_services._assert_branch_pos_operator(org_mem, shop_mem, branch)
        return
    if not has_customer_operator_access(shop, org_mem, shop_mem):
        raise PermissionDenied("At least BRANCH_STAFF permission is required to manage customers.")


def _assert_customer_manager(shop, org_mem, shop_mem, branch=None):
    if branch is not None:
        inv_services._assert_branch_manager(org_mem, shop_mem, branch)
        return
    if not has_customer_manager_access(shop, org_mem, shop_mem):
        raise PermissionDenied("Branch Manager+ permission is required to change customer activation status.")


def _validate_unique_contact_in_shop(shop, norm_phone: str, norm_email: str, exclude_customer_id=None):
    if norm_phone:
        qs = Customer.objects.filter(shop=shop, phone=norm_phone)
        if exclude_customer_id is not None:
            qs = qs.exclude(pk=exclude_customer_id)
        if qs.exists():
            raise ValidationError(
                {"phone": f"A customer with normalized phone '{norm_phone}' already exists in this shop."}
            )
    if norm_email:
        qs = Customer.objects.filter(shop=shop, email__iexact=norm_email)
        if exclude_customer_id is not None:
            qs = qs.exclude(pk=exclude_customer_id)
        if qs.exists():
            raise ValidationError(
                {"email": f"A customer with email '{norm_email}' already exists in this shop."}
            )


def list_shop_customers_queryset(shop, search="", status_filter="", home_branch_id=None):
    qs = Customer.objects.filter(shop=shop).select_related("home_branch", "created_by", "updated_by")
    if status_filter:
        qs = qs.filter(status=status_filter)
    if home_branch_id:
        qs = qs.filter(home_branch_id=home_branch_id)
    clean_search = (search or "").strip()
    if clean_search:
        digits_search = PHONE_STRIP_RE.sub("", clean_search)
        q = (
            Q(full_name__icontains=clean_search)
            | Q(customer_code__icontains=clean_search)
            | Q(email__icontains=clean_search)
            | Q(phone__icontains=clean_search)
        )
        if digits_search and len(digits_search) >= 4:
            q = q | Q(phone__icontains=digits_search)
        qs = qs.filter(q)
    return qs


def resolve_shop_customer_for_pos(shop, customer_id, require_active: bool = True) -> Customer:
    """
    Validate customer membership in `shop` for POS sales & returns.
    Rejects cross-shop IDs and INACTIVE customers on new sales while keeping historical references intact.
    """
    try:
        cust_uuid = uuid.UUID(str(customer_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValidationError({"customer_id": "Invalid customer_id UUID."}) from exc

    customer = Customer.objects.filter(pk=cust_uuid, shop=shop).first()
    if customer is None:
        raise ValidationError({"customer_id": "Customer was not found in this shop."})
    if require_active and customer.status != CustomerStatus.ACTIVE:
        raise ValidationError(
            {
                "customer_id": (
                    f"Customer '{customer.customer_code}' is INACTIVE and cannot be linked to a new POS sale."
                )
            }
        )
    return customer


def create_customer(shop_id, actor, validated_data, raw_header_key=None):
    key = _resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    full_name = (validated_data.get("full_name") or "").strip()
    if not full_name:
        raise ValidationError({"full_name": "Customer full name is required."})
    norm_phone = normalize_phone(validated_data.get("phone") or "")
    norm_email = normalize_email(validated_data.get("email") or "")
    marketing_opt_in = bool(validated_data.get("marketing_opt_in", False))
    notes = (validated_data.get("notes") or "").strip()
    raw_branch_id = validated_data.get("home_branch_id")
    branch_uuid = uuid.UUID(str(raw_branch_id)) if raw_branch_id else None

    canonical_payload = {
        "home_branch_id": str(branch_uuid) if branch_uuid else None,
        "full_name": full_name,
        "phone": norm_phone,
        "email": norm_email,
        "marketing_opt_in": marketing_opt_in,
        "notes": notes,
    }

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        branch = None
        if branch_uuid is not None:
            branch_map = inv_services._lock_branches_and_assignments(shop, [branch_uuid])
            branch = branch_map[branch_uuid]
        _assert_customer_operator(shop, caller_org_mem, caller_shop_mem, branch=branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_customer_idempotency(
            shop, CustomerOperationType.CUSTOMER_CREATE, branch_uuid or shop.id, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Creating customers requires an ACTIVE shop."})
        if branch is not None and branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"home_branch_id": "Selected home branch must be ACTIVE."})

        _validate_unique_contact_in_shop(shop, norm_phone, norm_email)
        code = _allocate_customer_code(shop)

        try:
            with transaction.atomic():
                customer = Customer.objects.create(
                    shop=shop,
                    home_branch=branch,
                    customer_code=code,
                    full_name=full_name,
                    phone=norm_phone,
                    email=norm_email,
                    status=CustomerStatus.ACTIVE,
                    marketing_opt_in=marketing_opt_in,
                    notes=notes,
                    created_by=actor,
                    updated_by=actor,
                )
        except IntegrityError as exc:
            raise ValidationError({"detail": "Customer with duplicate phone, email, or code already exists."}) from exc

        payload_out = serialize_customer_dict(customer)
        _record_customer_op(
            shop,
            CustomerOperationType.CUSTOMER_CREATE,
            key,
            req_hash,
            status.HTTP_201_CREATED,
            payload_out,
            actor,
            branch=branch,
            reference_id=customer.id,
            reference_code=customer.customer_code,
        )
        return payload_out, status.HTTP_201_CREATED


def update_customer(shop_id, customer_id, actor, validated_data, raw_header_key=None):
    key = _resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"), mandatory=False)
    cust_uuid = uuid.UUID(str(customer_id))

    canonical_payload = {"customer_id": str(cust_uuid)}
    if "full_name" in validated_data:
        fn = (validated_data.get("full_name") or "").strip()
        if not fn:
            raise ValidationError({"full_name": "Customer full name cannot be blank."})
        canonical_payload["full_name"] = fn
    if "phone" in validated_data:
        canonical_payload["phone"] = normalize_phone(validated_data.get("phone") or "")
    if "email" in validated_data:
        canonical_payload["email"] = normalize_email(validated_data.get("email") or "")
    if "marketing_opt_in" in validated_data:
        canonical_payload["marketing_opt_in"] = bool(validated_data["marketing_opt_in"])
    if "notes" in validated_data:
        canonical_payload["notes"] = (validated_data.get("notes") or "").strip()
    if "home_branch_id" in validated_data:
        raw_bid = validated_data.get("home_branch_id")
        canonical_payload["home_branch_id"] = str(uuid.UUID(str(raw_bid))) if raw_bid else None

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        existing_row = Customer.objects.filter(pk=cust_uuid, shop=shop).values("id", "home_branch_id").first()
        if existing_row is None:
            raise ValidationError({"customer_id": "Customer was not found in this shop."})

        branch_ids_to_lock = []
        existing_branch_id = existing_row["home_branch_id"]
        if existing_branch_id is not None:
            branch_ids_to_lock.append(existing_branch_id)
        new_branch_id = None
        if "home_branch_id" in canonical_payload and canonical_payload["home_branch_id"] is not None:
            new_branch_id = uuid.UUID(canonical_payload["home_branch_id"])
            branch_ids_to_lock.append(new_branch_id)

        branch_map = (
            inv_services._lock_branches_and_assignments(shop, branch_ids_to_lock)
            if branch_ids_to_lock
            else {}
        )
        customer = Customer.objects.select_for_update(of=("self",)).get(pk=cust_uuid, shop=shop)

        existing_branch = branch_map[existing_branch_id] if existing_branch_id else None
        if "home_branch_id" in canonical_payload:
            target_branch = branch_map[new_branch_id] if new_branch_id else None
        else:
            target_branch = existing_branch

        # Authorize against both existing home_branch (prevents hijacking/clearing another branch's customer) and new target_branch
        _assert_customer_operator(shop, caller_org_mem, caller_shop_mem, branch=existing_branch)
        if target_branch is not None and (existing_branch is None or target_branch.id != existing_branch.id):
            _assert_customer_operator(shop, caller_org_mem, caller_shop_mem, branch=target_branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_customer_idempotency(
            shop, CustomerOperationType.CUSTOMER_UPDATE, cust_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Updating customers requires an ACTIVE shop."})
        if target_branch is not None and "home_branch_id" in canonical_payload and target_branch.status != BranchStatus.ACTIVE:
            raise ValidationError({"home_branch_id": "Assigned home branch must be ACTIVE."})

        new_phone = canonical_payload["phone"] if "phone" in canonical_payload else customer.phone
        new_email = canonical_payload["email"] if "email" in canonical_payload else customer.email
        _validate_unique_contact_in_shop(shop, new_phone, new_email, exclude_customer_id=customer.id)

        if "full_name" in canonical_payload:
            customer.full_name = canonical_payload["full_name"]
        if "phone" in canonical_payload:
            customer.phone = new_phone
        if "email" in canonical_payload:
            customer.email = new_email
        if "marketing_opt_in" in canonical_payload:
            customer.marketing_opt_in = canonical_payload["marketing_opt_in"]
        if "notes" in canonical_payload:
            customer.notes = canonical_payload["notes"]
        if "home_branch_id" in canonical_payload:
            customer.home_branch = target_branch
        customer.updated_by = actor

        try:
            with transaction.atomic():
                customer.save()
        except IntegrityError as exc:
            raise ValidationError({"detail": "Customer with duplicate phone or email already exists."}) from exc

        payload_out = serialize_customer_dict(customer)
        _record_customer_op(
            shop,
            CustomerOperationType.CUSTOMER_UPDATE,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=customer.home_branch,
            reference_id=customer.id,
            reference_code=customer.customer_code,
        )
        return payload_out, status.HTTP_200_OK


def _transition_customer_status(shop_id, customer_id, actor, target_status: str, raw_header_key=None, body_key=None):
    op_type = (
        CustomerOperationType.CUSTOMER_DEACTIVATE
        if target_status == CustomerStatus.INACTIVE
        else CustomerOperationType.CUSTOMER_REACTIVATE
    )
    key = _resolve_idempotency_key(raw_header_key, body_key, mandatory=False)
    cust_uuid = uuid.UUID(str(customer_id))
    canonical_payload = {"customer_id": str(cust_uuid), "target_status": target_status}

    with transaction.atomic():
        _, caller_org_mem, shop, caller_shop_mem = inv_services._lock_shop_context(shop_id, actor)
        existing_row = Customer.objects.filter(pk=cust_uuid, shop=shop).values("id", "home_branch_id").first()
        if existing_row is None:
            raise ValidationError({"customer_id": "Customer was not found in this shop."})

        home_branch = None
        if existing_row["home_branch_id"] is not None:
            bmap = inv_services._lock_branches_and_assignments(shop, [existing_row["home_branch_id"]])
            home_branch = bmap[existing_row["home_branch_id"]]

        customer = Customer.objects.select_for_update(of=("self",)).get(pk=cust_uuid, shop=shop)
        _assert_customer_manager(shop, caller_org_mem, caller_shop_mem, branch=home_branch)

        key, req_hash, replay_status, replay_payload, is_replay = _check_customer_idempotency(
            shop, op_type, cust_uuid, key, canonical_payload
        )
        if is_replay:
            return replay_payload, replay_status

        if shop.status != ShopStatus.ACTIVE:
            raise ValidationError({"shop": "Customer lifecycle changes require an ACTIVE shop."})

        if customer.status != target_status:
            customer.status = target_status
            customer.updated_by = actor
            customer.save(update_fields=["status", "updated_by", "updated_at"])

        payload_out = serialize_customer_dict(customer)
        _record_customer_op(
            shop,
            op_type,
            key,
            req_hash,
            status.HTTP_200_OK,
            payload_out,
            actor,
            branch=customer.home_branch,
            reference_id=customer.id,
            reference_code=customer.customer_code,
        )
        return payload_out, status.HTTP_200_OK


def deactivate_customer(shop_id, customer_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    return _transition_customer_status(
        shop_id,
        customer_id,
        actor,
        CustomerStatus.INACTIVE,
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
    )


def reactivate_customer(shop_id, customer_id, actor, validated_data=None, raw_header_key=None):
    data = validated_data or {}
    return _transition_customer_status(
        shop_id,
        customer_id,
        actor,
        CustomerStatus.ACTIVE,
        raw_header_key=raw_header_key,
        body_key=data.get("idempotency_key"),
    )
