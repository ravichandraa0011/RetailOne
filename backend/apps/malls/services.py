import hashlib
import json
import uuid

from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError

from apps.inventory import services as inv_services
from apps.notifications import events as notif_events
from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from apps.shops.models import (
    Branch,
    BranchAccessScope,
    BranchStatus,
    Shop,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import resolve_shop_access

from .models import (
    Mall,
    MallFloor,
    MallLease,
    MallLeaseCounter,
    MallLeaseStatus,
    MallMembership,
    MallMembershipStatus,
    MallOperation,
    MallOperationScope,
    MallOperationType,
    MallRole,
    MallStatus,
    MallUnit,
    MallUnitStatus,
)
from .permissions import resolve_mall_access


class MallOperationIntegrityError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Mall operation state consistency check failed."
    default_code = "mall_operation_integrity_error"


def _compute_mall_request_hash(scope_type: str, scope_id, op_type: str, action: str, target_id, payload: dict) -> str:
    envelope = {
        "scope_type": str(scope_type),
        "scope_id": str(uuid.UUID(str(scope_id))),
        "operation_type": str(op_type),
        "action": str(action),
        "target_id": str(uuid.UUID(str(target_id))) if target_id else None,
        "payload": payload,
    }
    encoded = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _allocate_lease_number() -> str:
    counter = MallLeaseCounter.objects.select_for_update().filter(pk=1).first()
    if counter is None:
        try:
            with transaction.atomic():
                MallLeaseCounter.objects.create(id=1, next_seq=1)
        except IntegrityError:
            pass
        counter = MallLeaseCounter.objects.select_for_update().get(pk=1)
    seq = counter.next_seq
    counter.next_seq = seq + 1
    counter.save(update_fields=["next_seq", "updated_at"])
    return f"LSE-{seq:06d}"


def _claim_or_replay_mall_operation(*, scope_type: str, scope_id, op_type: str, key: str, req_hash: str, actor):
    existing = (
        MallOperation.objects.select_for_update()
        .filter(scope_type=scope_type, scope_id=scope_id, idempotency_key=key)
        .first()
    )
    if existing is not None:
        if not existing.is_finalized:
            raise MallOperationIntegrityError("Concurrent mall operation is unfinalized.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, target, or payload."
        )

    try:
        with transaction.atomic():
            claim = MallOperation.objects.create(
                scope_type=scope_type,
                scope_id=scope_id,
                operation_type=op_type,
                idempotency_key=key,
                request_hash=req_hash,
                is_finalized=False,
                actor=actor,
            )
            return claim, None, None
    except IntegrityError:
        existing = MallOperation.objects.select_for_update().get(
            scope_type=scope_type, scope_id=scope_id, idempotency_key=key
        )
        if not existing.is_finalized:
            raise MallOperationIntegrityError("Concurrent mall operation is still unfinalized.")
        if existing.request_hash == req_hash:
            return None, existing.response_payload, existing.response_status
        raise inv_services.ConflictError(
            "Idempotency key has already been used with a different operation, target, or payload."
        )


def _authorize_mall_actor_read_only(request, mall_id, actor, *, require_role: str | None = None):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Active authenticated user required.")
    mall = Mall.objects.select_related("organization").filter(pk=mall_id).first()
    if mall is None:
        raise Http404("Mall not found.")

    if request is not None:
        org_mem, mall_mem = resolve_mall_access(request, mall)
        if not org_mem:
            raise PermissionDenied("Mall access denied.")
    else:
        org_mem = (
            OrganizationMembership.objects.filter(
                organization_id=mall.organization_id,
                user=actor,
                status=MembershipStatus.ACTIVE,
                organization__is_active=True,
            )
            .select_related("organization")
            .first()
        )
        if not org_mem:
            raise PermissionDenied("Active organization membership required.")
        mall_mem = MallMembership.objects.filter(
            mall=mall,
            organization_membership=org_mem,
            status=MallMembershipStatus.ACTIVE,
        ).first()

    is_org_privileged = org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
    if not is_org_privileged and not mall_mem:
        raise PermissionDenied("Active mall membership required.")

    if require_role == "admin":
        if not (is_org_privileged or (mall_mem and mall_mem.role == MallRole.MALL_ADMIN)):
            raise PermissionDenied("Mall Administrator or Organization Owner/Admin role required.")
    elif require_role == "leasing":
        if not (
            is_org_privileged
            or (mall_mem and mall_mem.role in (MallRole.MALL_ADMIN, MallRole.LEASING_MANAGER))
        ):
            raise PermissionDenied("Leasing Manager, Mall Admin, or Organization Owner/Admin role required.")
    return mall


def _authorize_shop_manager_read_only(request, shop_id, actor, *, manager_required: bool = True):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Active authenticated user required.")
    shop = Shop.objects.select_related("organization").filter(pk=shop_id).first()
    if shop is None:
        raise Http404("Shop not found.")

    if request is not None:
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            raise PermissionDenied("Shop access denied.")
    else:
        from apps.shops.models import AssignmentStatus, ShopMembership

        org_mem = (
            OrganizationMembership.objects.filter(
                organization_id=shop.organization_id,
                user=actor,
                status=MembershipStatus.ACTIVE,
                organization__is_active=True,
            )
            .select_related("organization")
            .first()
        )
        if not org_mem:
            raise PermissionDenied("Active organization membership required.")
        shop_mem = ShopMembership.objects.filter(
            shop=shop,
            organization_membership=org_mem,
            status=AssignmentStatus.ACTIVE,
        ).first()

    is_org_privileged = org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
    if not is_org_privileged and not shop_mem:
        raise PermissionDenied("Active shop membership required.")

    if manager_required:
        allowed = bool(
            is_org_privileged
            or (
                shop_mem
                and (
                    shop_mem.role == ShopRole.SHOP_OWNER
                    or (
                        shop_mem.role == ShopRole.SHOP_MANAGER
                        and shop_mem.scope == BranchAccessScope.ALL_BRANCHES
                    )
                )
            )
        )
        if not allowed:
            raise PermissionDenied("Shop-wide Manager or Owner permission is required.")
    return shop


# =============================================================================
# SERIALIZERS (MALL & TENANT LEASE SAFE ONLY — ZERO SHOP SAAS PRIVATE DATA)
# =============================================================================


def serialize_mall_dict(mall: Mall) -> dict:
    return {
        "id": str(mall.id),
        "organization_id": str(mall.organization_id),
        "name": mall.name,
        "slug": mall.slug,
        "code": mall.code,
        "description": mall.description,
        "contact_email": mall.contact_email,
        "contact_phone": mall.contact_phone,
        "address_line1": mall.address_line1,
        "address_line2": mall.address_line2,
        "city": mall.city,
        "state": mall.state,
        "postal_code": mall.postal_code,
        "country": mall.country,
        "timezone": mall.timezone,
        "operating_hours": mall.operating_hours,
        "is_public_directory_enabled": mall.is_public_directory_enabled,
        "status": mall.status,
        "created_at": mall.created_at.isoformat(),
        "updated_at": mall.updated_at.isoformat(),
    }


def serialize_floor_dict(floor: MallFloor) -> dict:
    return {
        "id": str(floor.id),
        "mall_id": str(floor.mall_id),
        "code": floor.code,
        "name": floor.name,
        "level_order": floor.level_order,
        "is_active": floor.is_active,
        "created_at": floor.created_at.isoformat(),
        "updated_at": floor.updated_at.isoformat(),
    }


def serialize_unit_dict(unit: MallUnit) -> dict:
    return {
        "id": str(unit.id),
        "mall_id": str(unit.mall_id),
        "floor_id": str(unit.floor_id),
        "floor_code": unit.floor.code,
        "floor_name": unit.floor.name,
        "unit_number": unit.unit_number,
        "zone_label": unit.zone_label,
        "area_sqft": str(unit.area_sqft) if unit.area_sqft is not None else None,
        "status": unit.status,
        "created_at": unit.created_at.isoformat(),
        "updated_at": unit.updated_at.isoformat(),
    }


def serialize_lease_dict(lease: MallLease) -> dict:
    return {
        "id": str(lease.id),
        "lease_number": lease.lease_number,
        "mall_id": str(lease.mall_id),
        "mall_name": lease.mall.name,
        "mall_code": lease.mall.code,
        "unit_id": str(lease.unit_id),
        "unit_number": lease.unit.unit_number,
        "floor_code": lease.unit.floor.code,
        "shop_id": str(lease.shop_id),
        "shop_name": lease.shop.name,
        "shop_code": lease.shop.code,
        "branch_id": str(lease.branch_id),
        "branch_name": lease.branch.name,
        "branch_code": lease.branch.code,
        "status": lease.status,
        "start_date": lease.start_date.isoformat() if lease.start_date else None,
        "end_date": lease.end_date.isoformat() if lease.end_date else None,
        "directory_name_snapshot": lease.directory_name_snapshot,
        "notes": lease.notes,
        "approved_by_mall_at": lease.approved_by_mall_at.isoformat() if lease.approved_by_mall_at else None,
        "approved_by_shop_at": lease.approved_by_shop_at.isoformat() if lease.approved_by_shop_at else None,
        "terminated_at": lease.terminated_at.isoformat() if lease.terminated_at else None,
        "termination_reason": lease.termination_reason,
        "created_at": lease.created_at.isoformat(),
        "updated_at": lease.updated_at.isoformat(),
    }


def serialize_mall_summary_dict(mall: Mall) -> dict:
    units = list(MallUnit.objects.filter(mall=mall).values_list("status", flat=True))
    total_units = len(units)
    occupied_units = sum(1 for st in units if st == MallUnitStatus.OCCUPIED)
    vacant_units = sum(1 for st in units if st == MallUnitStatus.VACANT)
    maintenance_units = sum(1 for st in units if st == MallUnitStatus.MAINTENANCE)
    occupancy_pct = round((occupied_units / total_units) * 100, 2) if total_units else 0.0

    lease_statuses = list(MallLease.objects.filter(mall=mall).values_list("status", flat=True))
    return {
        "mall_id": str(mall.id),
        "mall_name": mall.name,
        "status": mall.status,
        "total_floors": MallFloor.objects.filter(mall=mall).count(),
        "total_units": total_units,
        "occupied_units": occupied_units,
        "vacant_units": vacant_units,
        "maintenance_units": maintenance_units,
        "occupancy_rate_pct": occupancy_pct,
        "active_leases_count": sum(1 for st in lease_statuses if st == MallLeaseStatus.ACTIVE),
        "pending_requests_count": sum(1 for st in lease_statuses if st == MallLeaseStatus.REQUESTED),
        "pending_invites_count": sum(1 for st in lease_statuses if st == MallLeaseStatus.INVITED),
    }


# =============================================================================
# MALL CONFIGURATION & TOPOLOGY SERVICES
# =============================================================================


def create_mall(actor, validated_data: dict):
    if not actor or not actor.is_authenticated or not actor.is_active:
        raise PermissionDenied("Active authenticated user required.")
    org_id = validated_data["organization_id"]

    with transaction.atomic():
        org = Organization.objects.select_for_update().filter(pk=org_id).first()
        if org is None:
            raise ValidationError({"organization_id": "Organization not found."})
        if not org.is_active:
            raise ValidationError({"organization_id": "Cannot create a mall inside an inactive organization."})

        org_mem = (
            OrganizationMembership.objects.select_for_update()
            .filter(organization=org, user=actor, status=MembershipStatus.ACTIVE)
            .first()
        )
        if not org_mem or org_mem.role not in (OrganizationRole.OWNER, OrganizationRole.ADMIN):
            raise PermissionDenied("Only Organization Owners or Administrators can create malls.")

        from apps.subscriptions import services as sub_services
        sub_services.enforce_mall_quota_locked(org)

        code = validated_data["code"].strip().upper()
        name = validated_data["name"].strip()
        try:
            with transaction.atomic():
                mall = Mall.objects.create(
                    organization=org,
                    name=name,
                    code=code,
                    description=(validated_data.get("description") or "").strip(),
                    contact_email=(validated_data.get("contact_email") or "").strip(),
                    contact_phone=(validated_data.get("contact_phone") or "").strip(),
                    address_line1=(validated_data.get("address_line1") or "").strip(),
                    address_line2=(validated_data.get("address_line2") or "").strip(),
                    city=(validated_data.get("city") or "").strip(),
                    state=(validated_data.get("state") or "").strip(),
                    postal_code=(validated_data.get("postal_code") or "").strip(),
                    country=(validated_data.get("country") or "India").strip(),
                    timezone=(validated_data.get("timezone") or "Asia/Kolkata").strip(),
                    operating_hours=(validated_data.get("operating_hours") or "").strip(),
                    is_public_directory_enabled=bool(validated_data.get("is_public_directory_enabled", True)),
                    status=validated_data.get("status", MallStatus.PENDING_SETUP),
                )
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique_mall_code_per_org" in err:
                raise ValidationError({"code": "A mall with this code already exists in this organization."})
            if "unique_mall_name_per_org" in err:
                raise ValidationError({"name": "A mall with this name already exists in this organization."})
            raise inv_services.ConflictError("Unable to create mall due to uniqueness conflict.")

        MallMembership.objects.create(
            mall=mall,
            organization_membership=org_mem,
            role=MallRole.MALL_ADMIN,
            status=MallMembershipStatus.ACTIVE,
        )
        return mall


def update_mall(mall_id, actor, validated_data: dict, *, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="admin")
    with transaction.atomic():
        mall_row = Mall.objects.filter(pk=mall_id).values("organization_id").first()
        if mall_row is None:
            raise Http404("Mall not found.")
        org = Organization.objects.select_for_update().get(pk=mall_row["organization_id"])
        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status == MallStatus.SUSPENDED:
            raise PermissionDenied("Suspended malls cannot be modified by tenant users.")

        new_status = validated_data.get("status", mall.status)
        if new_status == MallStatus.SUSPENDED and mall.status != MallStatus.SUSPENDED:
            raise PermissionDenied("Malls cannot self-suspend through tenant endpoints.")

        if mall.status == MallStatus.INACTIVE and new_status != MallStatus.INACTIVE:
            from apps.subscriptions import services as sub_services
            sub_services.enforce_mall_quota_locked(org)

        # Do not silently terminate or hide active leases when moving out of ACTIVE status
        if mall.status == MallStatus.ACTIVE and new_status != MallStatus.ACTIVE:
            if MallLease.objects.select_for_update().filter(mall=mall, status=MallLeaseStatus.ACTIVE).exists():
                raise inv_services.ConflictError(
                    "Cannot change mall status out of ACTIVE while active mall leases exist. Terminate active leases first."
                )

        for field in (
            "description",
            "contact_email",
            "contact_phone",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
            "timezone",
            "operating_hours",
        ):
            if field in validated_data:
                setattr(mall, field, (validated_data[field] or "").strip())
        if "name" in validated_data:
            mall.name = validated_data["name"].strip()
        if "is_public_directory_enabled" in validated_data:
            mall.is_public_directory_enabled = bool(validated_data["is_public_directory_enabled"])
        mall.status = new_status

        try:
            with transaction.atomic():
                mall.save()
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique_mall_name_per_org" in err:
                raise ValidationError({"name": "A mall with this name already exists in this organization."})
            raise inv_services.ConflictError("Mall update violates uniqueness constraints.")
        return mall


def create_mall_floor(mall_id, actor, validated_data: dict, *, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="admin")
    with transaction.atomic():
        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status in (MallStatus.SUSPENDED, MallStatus.INACTIVE):
            raise inv_services.ConflictError("Cannot add floors to an INACTIVE or SUSPENDED mall.")

        code = validated_data["code"].strip().upper()
        name = validated_data["name"].strip()
        try:
            with transaction.atomic():
                return MallFloor.objects.create(
                    mall=mall,
                    code=code,
                    name=name,
                    level_order=validated_data.get("level_order", 0),
                    is_active=bool(validated_data.get("is_active", True)),
                )
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique_floor_code_per_mall" in err:
                raise inv_services.ConflictError("A floor with this code already exists in this mall.")
            if "unique_floor_name_per_mall" in err:
                raise inv_services.ConflictError("A floor with this name already exists in this mall.")
            raise inv_services.ConflictError("Unable to create floor due to database conflict.")


def create_mall_unit(mall_id, actor, validated_data: dict, *, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="leasing")
    floor_id = validated_data["floor_id"]
    with transaction.atomic():
        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status in (MallStatus.SUSPENDED, MallStatus.INACTIVE):
            raise inv_services.ConflictError("Cannot add units to an INACTIVE or SUSPENDED mall.")

        floor = MallFloor.objects.select_for_update().filter(pk=floor_id).first()
        if floor is None or floor.mall_id != mall.id:
            raise ValidationError({"floor_id": "Floor must belong to this mall."})

        unit_num = validated_data["unit_number"].strip().upper()
        try:
            with transaction.atomic():
                return MallUnit.objects.create(
                    mall=mall,
                    floor=floor,
                    unit_number=unit_num,
                    zone_label=(validated_data.get("zone_label") or "").strip(),
                    area_sqft=validated_data.get("area_sqft"),
                    status=validated_data.get("status", MallUnitStatus.VACANT),
                )
        except IntegrityError as exc:
            err = str(exc).lower()
            if "unique_unit_number_per_mall" in err:
                raise inv_services.ConflictError("A unit with this number already exists in this mall.")
            if "fk_malls_unit_floor_same_mall" in err:
                raise ValidationError({"floor_id": "Floor must belong to this mall."})
            raise inv_services.ConflictError("Unable to create unit due to database conflict.")


# =============================================================================
# TRANSACTIONAL LEASE WORKFLOWS (CANONICAL LOCK ORDER + IDEMPOTENCY)
# Lock order: MallOperation -> Mall -> MallUnit -> Shop -> Branch -> MallLease
# =============================================================================


def _map_lease_integrity_error(exc: IntegrityError) -> inv_services.ConflictError:
    err = str(exc).lower()
    if "unique_active_lease_per_mall_unit" in err:
        return inv_services.ConflictError("Mall unit already has an active lease.")
    if "unique_pending_invite_per_mall_unit" in err:
        return inv_services.ConflictError("Mall unit already has a pending invitation.")
    if "unique_pending_lease_per_unit_branch" in err:
        return inv_services.ConflictError("A pending lease already exists for this branch and unit.")
    if "fk_malls_lease_unit_same_mall" in err:
        return ValidationError({"unit_id": "Unit does not belong to the target mall."})
    return inv_services.ConflictError("Lease state constraint conflict.")


def invite_branch_to_unit(mall_id, actor, validated_data: dict, *, raw_header_key=None, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="leasing")
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))

    unit_id = validated_data["unit_id"]
    shop_id = validated_data["shop_id"]
    branch_id = validated_data["branch_id"]
    start_date = validated_data.get("start_date")
    end_date = validated_data.get("end_date")
    notes = (validated_data.get("notes") or "").strip()

    req_hash = _compute_mall_request_hash(
        MallOperationScope.MALL,
        mall_id,
        MallOperationType.LEASE_INVITE,
        "invite_lease",
        unit_id,
        {
            "shop_id": str(shop_id),
            "branch_id": str(branch_id),
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "directory_name_snapshot": (validated_data.get("directory_name_snapshot") or "").strip(),
            "notes": notes,
        },
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_mall_operation(
            scope_type=MallOperationScope.MALL,
            scope_id=mall_id,
            op_type=MallOperationType.LEASE_INVITE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status != MallStatus.ACTIVE:
            raise inv_services.ConflictError("Mall must be ACTIVE to invite tenant leases.")

        unit = MallUnit.objects.select_for_update().select_related("floor").filter(pk=unit_id).first()
        if unit is None or unit.mall_id != mall.id:
            raise ValidationError({"unit_id": "Unit does not belong to this mall."})
        if unit.status != MallUnitStatus.VACANT:
            raise inv_services.ConflictError(f"Mall unit is not VACANT (currently '{unit.status}').")

        shop = Shop.objects.select_for_update().filter(pk=shop_id).first()
        if shop is None:
            raise ValidationError({"shop_id": "Shop not found."})
        if shop.status != ShopStatus.ACTIVE:
            raise inv_services.ConflictError("Target shop must be ACTIVE to receive a mall invitation.")

        branch = Branch.objects.select_for_update().filter(pk=branch_id).first()
        if branch is None or branch.shop_id != shop.id:
            raise ValidationError({"branch_id": "Branch must belong to the specified shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise inv_services.ConflictError("Target branch must be ACTIVE to receive a mall invitation.")

        if MallLease.objects.select_for_update().filter(branch=branch, status=MallLeaseStatus.ACTIVE).exclude(mall=mall).exists():
            raise inv_services.ConflictError(
                "One physical Branch may hold active leases in only one Mall at a time."
            )
        if MallLease.objects.select_for_update().filter(unit=unit, status=MallLeaseStatus.ACTIVE).exists():
            raise inv_services.ConflictError("Mall unit already has an active lease.")

        try:
            with transaction.atomic():
                lease = MallLease.objects.create(
                    lease_number=_allocate_lease_number(),
                    mall=mall,
                    unit=unit,
                    shop=shop,
                    branch=branch,
                    status=MallLeaseStatus.INVITED,
                    start_date=start_date,
                    end_date=end_date,
                    directory_name_snapshot=(validated_data.get("directory_name_snapshot") or shop.name).strip(),
                    notes=notes,
                    invited_by=actor,
                    approved_by_mall_at=timezone.now(),
                )
        except IntegrityError as exc:
            err_exc = _map_lease_integrity_error(exc)
            if isinstance(err_exc, ValidationError):
                raise err_exc
            raise err_exc

        # Pending INVITED lease explicitly keeps unit.status == VACANT
        payload_out = serialize_lease_dict(lease)
        claim_id = claim.id
        MallOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_201_CREATED,
            response_payload=payload_out,
        )

    notif_events.notify_lease_event(
        lease=lease,
        event="INVITED",
        target_side="SHOP",
        operation_id=claim_id,
    )
    return payload_out, status.HTTP_201_CREATED


def request_unit_lease(shop_id, actor, validated_data: dict, *, raw_header_key=None, request=None):
    _authorize_shop_manager_read_only(request, shop_id, actor, manager_required=True)
    key = inv_services.resolve_idempotency_key(raw_header_key, validated_data.get("idempotency_key"))

    mall_id = validated_data["mall_id"]
    unit_id = validated_data["unit_id"]
    branch_id = validated_data["branch_id"]
    start_date = validated_data.get("start_date")
    end_date = validated_data.get("end_date")
    notes = (validated_data.get("notes") or "").strip()

    req_hash = _compute_mall_request_hash(
        MallOperationScope.SHOP,
        shop_id,
        MallOperationType.LEASE_REQUEST,
        "request_lease",
        unit_id,
        {
            "mall_id": str(mall_id),
            "branch_id": str(branch_id),
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "directory_name_snapshot": (validated_data.get("directory_name_snapshot") or "").strip(),
            "notes": notes,
        },
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_mall_operation(
            scope_type=MallOperationScope.SHOP,
            scope_id=shop_id,
            op_type=MallOperationType.LEASE_REQUEST,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        # Canonical lock order: Mall -> MallUnit -> Shop -> Branch -> MallLease
        mall = Mall.objects.select_for_update().filter(pk=mall_id).first()
        if mall is None:
            raise ValidationError({"mall_id": "Mall not found."})
        if mall.status != MallStatus.ACTIVE:
            raise inv_services.ConflictError("Mall must be ACTIVE to request occupancy.")

        unit = MallUnit.objects.select_for_update().select_related("floor").filter(pk=unit_id).first()
        if unit is None or unit.mall_id != mall.id:
            raise ValidationError({"unit_id": "Unit does not belong to the specified mall."})
        if unit.status != MallUnitStatus.VACANT:
            raise inv_services.ConflictError(f"Mall unit is not VACANT (currently '{unit.status}').")

        shop = Shop.objects.select_for_update().get(pk=shop_id)
        if shop.status != ShopStatus.ACTIVE:
            raise inv_services.ConflictError("Shop must be ACTIVE to request a mall unit lease.")

        branch = Branch.objects.select_for_update().filter(pk=branch_id).first()
        if branch is None or branch.shop_id != shop.id:
            raise ValidationError({"branch_id": "Branch must belong to this shop."})
        if branch.status != BranchStatus.ACTIVE:
            raise inv_services.ConflictError("Branch must be ACTIVE to request a mall unit lease.")

        if MallLease.objects.select_for_update().filter(branch=branch, status=MallLeaseStatus.ACTIVE).exclude(mall=mall).exists():
            raise inv_services.ConflictError(
                "One physical Branch may hold active leases in only one Mall at a time."
            )
        if MallLease.objects.select_for_update().filter(unit=unit, status=MallLeaseStatus.ACTIVE).exists():
            raise inv_services.ConflictError("Mall unit already has an active lease.")

        try:
            with transaction.atomic():
                lease = MallLease.objects.create(
                    lease_number=_allocate_lease_number(),
                    mall=mall,
                    unit=unit,
                    shop=shop,
                    branch=branch,
                    status=MallLeaseStatus.REQUESTED,
                    start_date=start_date,
                    end_date=end_date,
                    directory_name_snapshot=(validated_data.get("directory_name_snapshot") or shop.name).strip(),
                    notes=notes,
                    requested_by=actor,
                    approved_by_shop_at=timezone.now(),
                )
        except IntegrityError as exc:
            raise _map_lease_integrity_error(exc)

        # Pending REQUESTED lease keeps unit.status == VACANT
        payload_out = serialize_lease_dict(lease)
        claim_id = claim.id
        MallOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_201_CREATED,
            response_payload=payload_out,
        )

    notif_events.notify_lease_event(
        lease=lease,
        event="REQUESTED",
        target_side="MALL",
        operation_id=claim_id,
    )
    return payload_out, status.HTTP_201_CREATED


def _activate_lease_under_claim(*, scope_type: str, scope_id, lease_meta: dict, op_type: str, action: str, actor, key: str, req_hash: str):
    expected_from = MallLeaseStatus.REQUESTED if action == "approve" else MallLeaseStatus.INVITED

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_mall_operation(
            scope_type=scope_type,
            scope_id=scope_id,
            op_type=op_type,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        # Canonical lock order: Mall -> MallUnit -> Shop -> Branch -> MallLease
        mall = Mall.objects.select_for_update().get(pk=lease_meta["mall_id"])
        unit = MallUnit.objects.select_for_update().select_related("floor").get(pk=lease_meta["unit_id"])
        shop = Shop.objects.select_for_update().get(pk=lease_meta["shop_id"])
        branch = Branch.objects.select_for_update().get(pk=lease_meta["branch_id"])
        lease = MallLease.objects.select_for_update().get(pk=lease_meta["id"])

        if lease.status != expected_from:
            raise inv_services.ConflictError(
                f"Lease cannot execute '{action}' from status '{lease.status}'."
            )
        if mall.status != MallStatus.ACTIVE:
            raise inv_services.ConflictError("Mall must be ACTIVE to activate a lease.")
        if shop.status != ShopStatus.ACTIVE or branch.status != BranchStatus.ACTIVE:
            raise inv_services.ConflictError("Shop and Branch must both be ACTIVE to activate a lease.")
        if unit.mall_id != mall.id or lease.unit_id != unit.id:
            raise ValidationError({"unit_id": "Lease unit must belong to the same mall."})
        if branch.shop_id != shop.id:
            raise ValidationError({"branch_id": "Lease branch must belong to the specified shop."})
        if unit.status != MallUnitStatus.VACANT:
            raise inv_services.ConflictError(f"Mall unit is not VACANT (currently '{unit.status}').")

        if MallLease.objects.select_for_update().filter(unit=unit, status=MallLeaseStatus.ACTIVE).exists():
            raise inv_services.ConflictError("Mall unit already has an active lease.")
        if (
            MallLease.objects.select_for_update()
            .filter(branch=branch, status=MallLeaseStatus.ACTIVE)
            .exclude(mall=mall)
            .exists()
        ):
            raise inv_services.ConflictError(
                "One physical Branch may hold active leases in only one Mall at a time."
            )

        now = timezone.now()
        lease.status = MallLeaseStatus.ACTIVE
        if lease.start_date is None:
            lease.start_date = timezone.localdate()
        if not lease.directory_name_snapshot:
            lease.directory_name_snapshot = shop.name
        if action == "approve":
            lease.approved_by_mall_at = now
        else:
            lease.approved_by_shop_at = now

        try:
            with transaction.atomic():
                lease.save()
        except IntegrityError as exc:
            raise _map_lease_integrity_error(exc)

        unit.status = MallUnitStatus.OCCUPIED
        unit.save(update_fields=["status", "updated_at"])

        # Reject any other competing pending requests on the newly occupied unit
        competing = list(
            MallLease.objects.filter(
                unit=unit,
                status__in=[MallLeaseStatus.REQUESTED, MallLeaseStatus.INVITED],
            )
            .exclude(pk=lease.pk)
            .select_related("mall", "unit", "shop", "shop__organization", "branch")
        )
        if competing:
            MallLease.objects.filter(pk__in=[c.id for c in competing]).update(
                status=MallLeaseStatus.REJECTED,
                termination_reason="Unit occupied by another active lease.",
                updated_at=now,
            )
            for comp in competing:
                comp.status = MallLeaseStatus.REJECTED

        # Refresh relations for serializer
        lease.mall = mall
        lease.unit = unit
        lease.shop = shop
        lease.branch = branch
        payload_out = serialize_lease_dict(lease)
        claim_id = claim.id
        MallOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
        )

    target_side = "SHOP" if action == "approve" else "MALL"
    notif_events.notify_lease_event(
        lease=lease,
        event="APPROVED",
        target_side=target_side,
        operation_id=claim_id,
    )
    if competing:
        notif_events.notify_competing_leases_auto_rejected(
            competing_leases=competing,
            operation_id=claim_id,
        )
    return payload_out, status.HTTP_200_OK



def approve_shop_lease_request(mall_id, lease_id, actor, *, raw_header_key=None, body_key=None, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="leasing")
    lease_meta = MallLease.objects.filter(pk=lease_id, mall_id=mall_id).values(
        "id", "mall_id", "unit_id", "shop_id", "branch_id"
    ).first()
    if lease_meta is None:
        raise Http404("Lease not found in this mall.")

    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_mall_request_hash(
        MallOperationScope.MALL, mall_id, MallOperationType.LEASE_APPROVE, "approve_lease", lease_id, {}
    )
    return _activate_lease_under_claim(
        scope_type=MallOperationScope.MALL,
        scope_id=mall_id,
        lease_meta=lease_meta,
        op_type=MallOperationType.LEASE_APPROVE,
        action="approve",
        actor=actor,
        key=key,
        req_hash=req_hash,
    )


def accept_mall_lease_invitation(shop_id, lease_id, actor, *, raw_header_key=None, body_key=None, request=None):
    _authorize_shop_manager_read_only(request, shop_id, actor, manager_required=True)
    lease_meta = MallLease.objects.filter(pk=lease_id, shop_id=shop_id).values(
        "id", "mall_id", "unit_id", "shop_id", "branch_id"
    ).first()
    if lease_meta is None:
        raise Http404("Lease invitation not found in this shop.")

    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_mall_request_hash(
        MallOperationScope.SHOP, shop_id, MallOperationType.LEASE_ACCEPT, "accept_lease", lease_id, {}
    )
    return _activate_lease_under_claim(
        scope_type=MallOperationScope.SHOP,
        scope_id=shop_id,
        lease_meta=lease_meta,
        op_type=MallOperationType.LEASE_ACCEPT,
        action="accept",
        actor=actor,
        key=key,
        req_hash=req_hash,
    )


def reject_pending_lease(
    *,
    scope_type: str,
    scope_id,
    lease_id,
    actor,
    reason: str = "",
    raw_header_key=None,
    body_key=None,
    request=None,
):
    if scope_type == MallOperationScope.MALL:
        _authorize_mall_actor_read_only(request, scope_id, actor, require_role="leasing")
        lease_meta = MallLease.objects.filter(pk=lease_id, mall_id=scope_id).values(
            "id", "mall_id", "unit_id", "shop_id", "branch_id"
        ).first()
    else:
        _authorize_shop_manager_read_only(request, scope_id, actor, manager_required=True)
        lease_meta = MallLease.objects.filter(pk=lease_id, shop_id=scope_id).values(
            "id", "mall_id", "unit_id", "shop_id", "branch_id"
        ).first()

    if lease_meta is None:
        raise Http404("Lease not found.")

    norm_reason = (reason or "").strip()[:255]
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_mall_request_hash(
        scope_type, scope_id, MallOperationType.LEASE_REJECT, "reject_lease", lease_id, {"reason": norm_reason}
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_mall_operation(
            scope_type=scope_type,
            scope_id=scope_id,
            op_type=MallOperationType.LEASE_REJECT,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mall = Mall.objects.select_for_update().get(pk=lease_meta["mall_id"])
        unit = MallUnit.objects.select_for_update().select_related("floor").get(pk=lease_meta["unit_id"])
        shop = Shop.objects.select_for_update().get(pk=lease_meta["shop_id"])
        branch = Branch.objects.select_for_update().get(pk=lease_meta["branch_id"])
        lease = MallLease.objects.select_for_update().get(pk=lease_meta["id"])

        if lease.status not in (MallLeaseStatus.REQUESTED, MallLeaseStatus.INVITED):
            raise inv_services.ConflictError(
                f"Only pending REQUESTED or INVITED leases can be rejected/cancelled (currently '{lease.status}')."
            )

        if scope_type == MallOperationScope.MALL:
            next_status = (
                MallLeaseStatus.REJECTED if lease.status == MallLeaseStatus.REQUESTED else MallLeaseStatus.CANCELLED
            )
        else:
            next_status = (
                MallLeaseStatus.REJECTED if lease.status == MallLeaseStatus.INVITED else MallLeaseStatus.CANCELLED
            )

        lease.status = next_status
        lease.termination_reason = norm_reason
        lease.save(update_fields=["status", "termination_reason", "updated_at"])

        lease.mall = mall
        lease.unit = unit
        lease.shop = shop
        lease.branch = branch
        payload_out = serialize_lease_dict(lease)
        claim_id = claim.id
        MallOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
        )

    notif_events.notify_lease_event(
        lease=lease,
        event="REJECTED",
        target_side="SHOP" if scope_type == MallOperationScope.MALL else "MALL",
        operation_id=claim_id,
    )
    return payload_out, status.HTTP_200_OK



def terminate_or_vacate_lease(
    *,
    scope_type: str,
    scope_id,
    lease_id,
    actor,
    reason: str = "",
    raw_header_key=None,
    body_key=None,
    request=None,
):
    if scope_type == MallOperationScope.MALL:
        _authorize_mall_actor_read_only(request, scope_id, actor, require_role="leasing")
        lease_meta = MallLease.objects.filter(pk=lease_id, mall_id=scope_id).values(
            "id", "mall_id", "unit_id", "shop_id", "branch_id"
        ).first()
    else:
        _authorize_shop_manager_read_only(request, scope_id, actor, manager_required=True)
        lease_meta = MallLease.objects.filter(pk=lease_id, shop_id=scope_id).values(
            "id", "mall_id", "unit_id", "shop_id", "branch_id"
        ).first()

    if lease_meta is None:
        raise Http404("Lease not found.")

    norm_reason = (reason or "").strip()[:255] or (
        "Terminated by mall administration." if scope_type == MallOperationScope.MALL else "Vacated by shop tenant."
    )
    key = inv_services.resolve_idempotency_key(raw_header_key, body_key)
    req_hash = _compute_mall_request_hash(
        scope_type, scope_id, MallOperationType.LEASE_TERMINATE, "terminate_lease", lease_id, {"reason": norm_reason}
    )

    with transaction.atomic():
        claim, replay_p, replay_s = _claim_or_replay_mall_operation(
            scope_type=scope_type,
            scope_id=scope_id,
            op_type=MallOperationType.LEASE_TERMINATE,
            key=key,
            req_hash=req_hash,
            actor=actor,
        )
        if claim is None:
            return replay_p, replay_s

        mall = Mall.objects.select_for_update().get(pk=lease_meta["mall_id"])
        unit = MallUnit.objects.select_for_update().select_related("floor").get(pk=lease_meta["unit_id"])
        shop = Shop.objects.select_for_update().get(pk=lease_meta["shop_id"])
        branch = Branch.objects.select_for_update().get(pk=lease_meta["branch_id"])
        lease = MallLease.objects.select_for_update().get(pk=lease_meta["id"])

        if lease.status != MallLeaseStatus.ACTIVE:
            raise inv_services.ConflictError(
                f"Only ACTIVE leases can be terminated/vacated (currently '{lease.status}')."
            )

        now = timezone.now()
        lease.status = MallLeaseStatus.TERMINATED
        lease.terminated_at = now
        lease.termination_reason = norm_reason
        if lease.end_date is None:
            today = timezone.localdate()
            if lease.start_date is None or today >= lease.start_date:
                lease.end_date = today
        lease.save(update_fields=["status", "terminated_at", "termination_reason", "end_date", "updated_at"])

        # Release unit to VACANT only if no other ACTIVE lease occupies it
        has_other_active = (
            MallLease.objects.select_for_update()
            .filter(unit=unit, status=MallLeaseStatus.ACTIVE)
            .exclude(pk=lease.pk)
            .exists()
        )
        if not has_other_active and unit.status == MallUnitStatus.OCCUPIED:
            unit.status = MallUnitStatus.VACANT
            unit.save(update_fields=["status", "updated_at"])

        lease.mall = mall
        lease.unit = unit
        lease.shop = shop
        lease.branch = branch
        payload_out = serialize_lease_dict(lease)
        claim_id = claim.id
        MallOperation.objects.filter(pk=claim.pk, is_finalized=False).update(
            is_finalized=True,
            response_status=status.HTTP_200_OK,
            response_payload=payload_out,
        )

    notif_events.notify_lease_event(
        lease=lease,
        event="TERMINATED",
        target_side="SHOP" if scope_type == MallOperationScope.MALL else "MALL",
        operation_id=claim_id,
    )
    return payload_out, status.HTTP_200_OK


# =============================================================================
# MALL MEMBERSHIP MANAGEMENT (STRICT ANTI-ESCALATION & ORG ISOLATION)
# =============================================================================


def serialize_mall_member_dict(member: MallMembership) -> dict:
    org_mem = member.organization_membership
    user = org_mem.user
    return {
        "id": str(member.id),
        "mall_id": str(member.mall_id),
        "organization_membership_id": str(member.organization_membership_id),
        "user_id": str(user.id),
        "email": user.email,
        "first_name": user.first_name,
        "last_name": user.last_name,
        "organization_role": org_mem.role,
        "role": member.role,
        "status": member.status,
        "created_at": member.created_at.isoformat(),
        "updated_at": member.updated_at.isoformat(),
    }


def list_mall_members(mall_id, actor, *, request=None):
    mall = _authorize_mall_actor_read_only(request, mall_id, actor, require_role=None)
    org_mem, mall_mem = resolve_mall_access(request, mall) if request else (
        OrganizationMembership.objects.filter(
            organization_id=mall.organization_id, user=actor, status=MembershipStatus.ACTIVE, organization__is_active=True
        ).first(),
        None,
    )
    if request is None and org_mem:
        mall_mem = MallMembership.objects.filter(
            mall=mall, organization_membership=org_mem, status=MallMembershipStatus.ACTIVE
        ).first()

    is_admin = bool(
        (org_mem and org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN))
        or (mall_mem and mall_mem.role == MallRole.MALL_ADMIN)
    )
    qs = MallMembership.objects.filter(mall=mall).select_related("organization_membership__user").order_by("created_at", "id")
    if not is_admin:
        qs = qs.filter(status=MallMembershipStatus.ACTIVE, organization_membership__status=MembershipStatus.ACTIVE)
    return qs


def add_mall_member(mall_id, actor, validated_data: dict, *, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="admin")
    target_org_mem_id = validated_data["organization_membership_id"]
    role = validated_data.get("role", MallRole.MALL_STAFF)

    with transaction.atomic():
        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status == MallStatus.SUSPENDED:
            raise PermissionDenied("Suspended malls cannot modify memberships.")

        org_memberships = list(
            OrganizationMembership.objects.select_for_update()
            .filter(organization_id=mall.organization_id)
            .select_related("user")
            .order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        mall_memberships = list(
            MallMembership.objects.select_for_update()
            .filter(mall=mall)
            .select_related("organization_membership__user")
            .order_by("id")
        )
        caller_mall_mem = next(
            (m for m in mall_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )

        is_org_privileged = bool(caller_org_mem and caller_org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN))
        is_mall_admin = bool(
            caller_mall_mem
            and caller_mall_mem.status == MallMembershipStatus.ACTIVE
            and caller_mall_mem.role == MallRole.MALL_ADMIN
        )
        if not is_org_privileged and not is_mall_admin:
            raise PermissionDenied("Only Mall Administrators or Organization Owners/Admins can manage mall members.")

        target_org_mem = next((m for m in org_memberships if str(m.id) == str(target_org_mem_id)), None)
        if target_org_mem is None:
            raise ValidationError(
                {"organization_membership_id": "Organization membership must belong to the same organization as the mall."}
            )
        if target_org_mem.status != MembershipStatus.ACTIVE:
            raise ValidationError(
                {"organization_membership_id": "Target organization membership must be ACTIVE."}
            )

        # Prevent users from assigning themselves elevated mall roles or non-org-admins from assigning MALL_ADMIN
        if target_org_mem.user_id == actor.id and role in (MallRole.MALL_ADMIN, MallRole.LEASING_MANAGER):
            if not (caller_org_mem and caller_org_mem.role == OrganizationRole.OWNER):
                raise PermissionDenied("Users cannot assign themselves elevated mall roles.")

        if role == MallRole.MALL_ADMIN and not is_org_privileged:
            raise PermissionDenied("Only Organization Owners or Administrators can assign Mall Administrators.")

        existing = next(
            (m for m in mall_memberships if m.organization_membership_id == target_org_mem.id),
            None,
        )
        if existing is not None:
            if existing.status != MallMembershipStatus.REMOVED:
                raise inv_services.ConflictError("User already holds a membership in this mall.")
            existing.role = role
            existing.status = MallMembershipStatus.ACTIVE
            existing.save(update_fields=["role", "status", "updated_at"])
            return existing

        return MallMembership.objects.create(
            mall=mall,
            organization_membership=target_org_mem,
            role=role,
            status=MallMembershipStatus.ACTIVE,
        )


def update_mall_member(mall_id, member_id, actor, validated_data: dict, *, request=None):
    _authorize_mall_actor_read_only(request, mall_id, actor, require_role="admin")

    with transaction.atomic():
        mall = Mall.objects.select_for_update().get(pk=mall_id)
        if mall.status == MallStatus.SUSPENDED:
            raise PermissionDenied("Suspended malls cannot modify memberships.")

        org_memberships = list(
            OrganizationMembership.objects.select_for_update()
            .filter(organization_id=mall.organization_id)
            .select_related("user")
            .order_by("id")
        )
        active_org_ids = {m.id for m in org_memberships if m.status == MembershipStatus.ACTIVE}
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        mall_memberships = list(
            MallMembership.objects.select_for_update()
            .filter(mall=mall)
            .select_related("organization_membership__user")
            .order_by("id")
        )
        caller_mall_mem = next(
            (m for m in mall_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )

        target_mem = next((m for m in mall_memberships if str(m.id) == str(member_id)), None)
        if target_mem is None:
            raise Http404("Mall membership not found.")

        is_org_privileged = bool(caller_org_mem and caller_org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN))
        is_mall_admin = bool(
            caller_mall_mem
            and caller_mall_mem.status == MallMembershipStatus.ACTIVE
            and caller_mall_mem.role == MallRole.MALL_ADMIN
        )
        if not is_org_privileged and not is_mall_admin:
            raise PermissionDenied("Only Mall Administrators or Organization Owners/Admins can update mall members.")

        new_role = validated_data.get("role", target_mem.role)
        new_status = validated_data.get("status", target_mem.status)

        # Prevent self-escalation cleanly
        role_rank = {
            MallRole.MALL_VIEWER: 1,
            MallRole.MALL_STAFF: 2,
            MallRole.LEASING_MANAGER: 3,
            MallRole.MALL_ADMIN: 4,
        }
        if target_mem.organization_membership.user_id == actor.id and role_rank.get(new_role, 0) > role_rank.get(target_mem.role, 0):
            raise PermissionDenied("Users cannot escalate their own mall role.")

        if not is_org_privileged and (target_mem.role == MallRole.MALL_ADMIN or new_role == MallRole.MALL_ADMIN):
            raise PermissionDenied("Only Organization Owners or Administrators can modify or assign Mall Administrators.")

        if new_status == MallMembershipStatus.ACTIVE and target_mem.organization_membership_id not in active_org_ids:
            raise ValidationError({"status": "Cannot activate mall membership while organization membership is inactive."})

        # Protect last active MALL_ADMIN unless an active Org OWNER exists
        has_active_org_owner = any(m.status == MembershipStatus.ACTIVE and m.role == OrganizationRole.OWNER for m in org_memberships)
        if (
            target_mem.role == MallRole.MALL_ADMIN
            and target_mem.status == MallMembershipStatus.ACTIVE
            and (new_role != MallRole.MALL_ADMIN or new_status != MallMembershipStatus.ACTIVE)
            and not has_active_org_owner
        ):
            other_admins = [
                m
                for m in mall_memberships
                if m.id != target_mem.id
                and m.role == MallRole.MALL_ADMIN
                and m.status == MallMembershipStatus.ACTIVE
                and m.organization_membership_id in active_org_ids
            ]
            if not other_admins:
                raise ValidationError("Cannot demote or suspend the last active Mall Administrator.")

        target_mem.role = new_role
        target_mem.status = new_status
        target_mem.save(update_fields=["role", "status", "updated_at"])
        return target_mem


# =============================================================================
# PUBLIC MALL DIRECTORY QUERIES & PRIVACY-SAFE SERIALIZATION (NO N+1)
# =============================================================================


def public_malls_queryset():
    return (
        Mall.objects.filter(
            status=MallStatus.ACTIVE,
            is_public_directory_enabled=True,
            organization__is_active=True,
        )
        .annotate(
            active_store_count=Count(
                "leases__shop_id",
                filter=Q(
                    leases__status=MallLeaseStatus.ACTIVE,
                    leases__unit__status=MallUnitStatus.OCCUPIED,
                    leases__shop__status=ShopStatus.ACTIVE,
                    leases__shop__organization__is_active=True,
                    leases__branch__status=BranchStatus.ACTIVE,
                ),
                distinct=True,
            ),
            floors_count=Count("floors", filter=Q(floors__is_active=True), distinct=True),
        )
        .order_by("name", "id")
    )


def serialize_public_mall_summary(
    mall: Mall,
    *,
    floors_count: int | None = None,
    active_store_count: int | None = None,
) -> dict:
    resolved_floors_count = (
        floors_count
        if floors_count is not None
        else getattr(mall, "floors_count", None)
    )
    if resolved_floors_count is None:
        resolved_floors_count = mall.floors.filter(is_active=True).count()
    resolved_store_count = (
        active_store_count
        if active_store_count is not None
        else getattr(mall, "active_store_count", 0)
    )
    return {
        "name": mall.name,
        "slug": mall.slug,
        "description": mall.description,
        "address_line1": mall.address_line1,
        "address_line2": mall.address_line2,
        "city": mall.city,
        "state": mall.state,
        "postal_code": mall.postal_code,
        "country": mall.country,
        "operating_hours": mall.operating_hours,
        "floors_count": resolved_floors_count,
        "active_store_count": resolved_store_count,
    }


def get_public_mall_detail_payload(mall_slug: str) -> dict:
    mall = (
        Mall.objects.filter(
            slug=mall_slug,
            status=MallStatus.ACTIVE,
            is_public_directory_enabled=True,
            organization__is_active=True,
        )
        .prefetch_related(
            Prefetch(
                "floors",
                queryset=MallFloor.objects.filter(is_active=True).order_by("level_order", "code"),
            ),
        )
        .first()
    )
    if mall is None:
        raise Http404("Mall directory entry not found.")

    active_leases = list(
        MallLease.objects.filter(
            mall=mall,
            status=MallLeaseStatus.ACTIVE,
            unit__status=MallUnitStatus.OCCUPIED,
            shop__status=ShopStatus.ACTIVE,
            shop__organization__is_active=True,
            branch__status=BranchStatus.ACTIVE,
        )
        .select_related(
            "unit__floor",
            "shop",
            "shop__marketplace_settings",
            "shop__marketplace_settings__default_fulfillment_branch",
            "branch",
        )
        .order_by("unit__floor__level_order", "unit__unit_number")
    )

    # Group occupied units cleanly by (shop_id, branch_id) for multi-unit stores; zero private SaaS fields
    stores_map = {}
    for ls in active_leases:
        key = (ls.shop_id, ls.branch_id)
        entry = stores_map.get(key)
        shop = ls.shop
        # Verify marketplace eligibility only when shop is marketplace-enabled AND this leased branch
        # is its active fulfillment branch (exact match with ?mall_slug= filtering, zero N+1 queries).
        mkt_slug = None
        if shop.is_marketplace_enabled:
            settings_obj = getattr(shop, "marketplace_settings", None)
            if settings_obj and settings_obj.default_fulfillment_branch_id:
                eff_br = settings_obj.default_fulfillment_branch
                if (
                    eff_br
                    and eff_br.id == ls.branch_id
                    and eff_br.shop_id == shop.id
                    and eff_br.status == BranchStatus.ACTIVE
                ):
                    mkt_slug = shop.slug
            elif ls.branch.is_primary:
                mkt_slug = shop.slug

        if entry is None:
            entry = {
                "display_name": ls.directory_name_snapshot or shop.name,
                "shop_type": shop.shop_type,
                "branch_name": ls.branch.name,
                "floor_code": ls.unit.floor.code,
                "floor_name": ls.unit.floor.name,
                "units": [],
                "is_marketplace_enabled": bool(mkt_slug),
                "marketplace_shop_slug": mkt_slug,
            }
            stores_map[key] = entry
        entry["units"].append(
            {
                "unit_number": ls.unit.unit_number,
                "zone_label": ls.unit.zone_label,
                "floor_code": ls.unit.floor.code,
                "floor_name": ls.unit.floor.name,
            }
        )

    floors_data = [
        {
            "code": fl.code,
            "name": fl.name,
            "level_order": fl.level_order,
        }
        for fl in mall.floors.all()
    ]
    stores_list = list(stores_map.values())
    return {
        **serialize_public_mall_summary(
            mall,
            floors_count=len(floors_data),
            active_store_count=len(stores_list),
        ),
        "floors": floors_data,
        "directory_stores": stores_list,
    }
