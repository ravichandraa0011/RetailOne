import uuid
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from rest_framework import status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError


class ShopConflictError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "Operation conflicts with current shop or lease state."
    default_code = "shop_conflict"

from apps.organizations.models import (
    MembershipStatus,
    Organization,
    OrganizationMembership,
    OrganizationRole,
)
from .models import (
    AssignmentStatus,
    BRANCH_ROLE_LEVEL,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    BranchStatus,
    SHOP_ROLE_LEVEL,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)


def _get_active_org_membership_locked(org_id, user_id):
    """Fetch and lock an active OrganizationMembership for the user within locked org."""
    return (
        OrganizationMembership.objects.select_for_update()
        .filter(
            organization_id=org_id,
            user_id=user_id,
            status=MembershipStatus.ACTIVE,
        )
        .first()
    )


def _get_locked_shop_memberships(shop_id):
    """Lock all ShopMembership rows for a shop in deterministic ID order."""
    return list(
        ShopMembership.objects.select_for_update()
        .filter(shop_id=shop_id)
        .select_related("organization_membership__user")
        .order_by("id")
    )


def _get_locked_shop_branches(shop_id):
    """Lock all Branch rows for a shop in deterministic ID order."""
    return list(
        Branch.objects.select_for_update()
        .filter(shop_id=shop_id)
        .order_by("id")
    )


def _resolve_shop_and_org_ids(shop_id):
    """Unlocked pre-lookup strictly to obtain (org_id, shop_id) for top-down locking."""
    row = Shop.objects.filter(pk=shop_id).values("id", "organization_id").first()
    if not row:
        raise ValidationError({"shop": "Shop not found."})
    return row["organization_id"], row["id"]


def _require_not_suspended(shop):
    if shop.status == ShopStatus.SUSPENDED:
        raise PermissionDenied(
            "This shop is suspended by platform administration and cannot be modified or activated by shop or organization users."
        )


def _require_operational_shop(shop):
    _require_not_suspended(shop)
    if shop.status == ShopStatus.INACTIVE:
        raise PermissionDenied(
            "This shop is inactive. Reactivate the shop before performing operational modifications."
        )


def _has_eligible_active_shop_owner(locked_memberships, active_org_member_ids):
    return any(
        m.role == ShopRole.SHOP_OWNER
        and m.status == AssignmentStatus.ACTIVE
        and m.organization_membership_id in active_org_member_ids
        for m in locked_memberships
    )


def _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem):
    if caller_org_mem and caller_org_mem.role == OrganizationRole.OWNER:
        return
    if caller_shop_mem and caller_shop_mem.role == ShopRole.SHOP_OWNER and caller_shop_mem.status == AssignmentStatus.ACTIVE:
        return
    raise PermissionDenied("Only an Organization Owner or active Shop Owner can perform this action.")


def _can_manage_shop_details(caller_org_mem, caller_shop_mem):
    if caller_org_mem and caller_org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return True
    if caller_shop_mem and caller_shop_mem.status == AssignmentStatus.ACTIVE:
        if caller_shop_mem.role == ShopRole.SHOP_OWNER:
            return True
        if caller_shop_mem.role == ShopRole.SHOP_MANAGER and caller_shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
            return True
    return False


def _can_manage_branches(caller_org_mem, caller_shop_mem):
    if caller_org_mem and caller_org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return True
    if caller_shop_mem and caller_shop_mem.status == AssignmentStatus.ACTIVE:
        if caller_shop_mem.role == ShopRole.SHOP_OWNER:
            return True
        if caller_shop_mem.role == ShopRole.SHOP_MANAGER and caller_shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
            return True
    return False


def _allocate_and_create_shop(org, shop_fields):
    """
    Create Shop in PENDING_SETUP with PostgreSQL-safe nested savepoint retry loop
    to handle concurrent global slug collisions without poisoning the outer transaction.
    """
    base_slug = (slugify(shop_fields["name"]) or "shop")[:230]
    existing = set(Shop.objects.filter(slug__startswith=base_slug).values_list("slug", flat=True))
    candidate = base_slug
    counter = 1
    while candidate in existing:
        candidate = f"{base_slug}-{counter}"
        counter += 1

    for attempt in range(10):
        try:
            with transaction.atomic():
                return Shop.objects.create(
                    organization=org,
                    slug=candidate,
                    status=ShopStatus.PENDING_SETUP,
                    **shop_fields,
                )
        except IntegrityError as exc:
            err_msg = str(exc).lower()
            if "unique_shop_code_per_org" in err_msg:
                raise ValidationError({"code": "A shop with this code already exists in this organization."})
            if "unique_shop_name_per_org" in err_msg:
                raise ValidationError({"name": "A shop with this name already exists in this organization."})
            if "slug" in err_msg or "shops_shop_slug_key" in err_msg:
                if attempt < 5:
                    candidate = f"{base_slug}-{counter}"
                    counter += 1
                else:
                    candidate = f"{base_slug[:220]}-{uuid.uuid4().hex[:8]}"
                continue
            raise ValidationError("Unable to create shop due to database constraint violation.")

    raise ValidationError("Unable to allocate a unique shop slug after multiple attempts.")


def create_shop(organization_id, actor, validated_data, owner_membership_id=None):
    """
    Authoritative shop creation service.
    ALWAYS creates the shop in PENDING_SETUP; never transitions to ACTIVE directly.
    Lock hierarchy: 1 (Organization) -> 2 (OrganizationMembership).
    """
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=organization_id)
        if not org.is_active:
            raise ValidationError("Cannot create a shop inside an inactive organization.")

        org_memberships = list(
            OrganizationMembership.objects.select_for_update()
            .filter(organization=org)
            .order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        if not caller_org_mem or caller_org_mem.role not in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
            raise PermissionDenied("Only Organization Owners or Administrators can create shops.")

        code = validated_data["code"].strip().upper()
        name = validated_data["name"].strip()

        if Shop.objects.filter(organization=org, code=code).exists():
            raise ValidationError({"code": "A shop with this code already exists in this organization."})
        if Shop.objects.filter(organization=org, name=name).exists():
            raise ValidationError({"name": "A shop with this name already exists in this organization."})

        from apps.subscriptions import services as sub_services
        sub_services.enforce_shop_quota_locked(org)

        owner_org_mem = None
        if caller_org_mem.role == OrganizationRole.OWNER:
            if owner_membership_id:
                owner_org_mem = next(
                    (
                        m
                        for m in org_memberships
                        if str(m.id) == str(owner_membership_id) and m.status == MembershipStatus.ACTIVE
                    ),
                    None,
                )
                if not owner_org_mem:
                    raise ValidationError(
                        {"owner_membership_id": "Selected owner must be an active member of this organization."}
                    )
            else:
                owner_org_mem = caller_org_mem
        else:
            # Organization ADMIN cannot become SHOP_OWNER and cannot silently pick an arbitrary owner
            if owner_membership_id:
                owner_org_mem = next(
                    (
                        m
                        for m in org_memberships
                        if str(m.id) == str(owner_membership_id)
                        and m.status == MembershipStatus.ACTIVE
                        and m.role == OrganizationRole.OWNER
                    ),
                    None,
                )
                if not owner_org_mem:
                    raise ValidationError(
                        {
                            "owner_membership_id": (
                                "Organization Administrators must select an eligible active Organization Owner as Shop Owner."
                            )
                        }
                    )

        shop_fields = {
            "name": name,
            "code": code,
            "shop_type": validated_data.get("shop_type", Shop._meta.get_field("shop_type").default),
            "description": validated_data.get("description", ""),
            "contact_email": validated_data.get("contact_email", ""),
            "contact_phone": validated_data.get("contact_phone", ""),
            "tax_identifier": validated_data.get("tax_identifier", ""),
            "currency": validated_data.get("currency", "INR"),
            "timezone": validated_data.get("timezone", "Asia/Kolkata"),
            "is_marketplace_enabled": validated_data.get("is_marketplace_enabled", False),
        }

        shop = _allocate_and_create_shop(org, shop_fields)

        if owner_org_mem:
            ShopMembership.objects.create(
                shop=shop,
                organization_membership=owner_org_mem,
                role=ShopRole.SHOP_OWNER,
                scope=BranchAccessScope.ALL_BRANCHES,
                status=AssignmentStatus.ACTIVE,
            )

        if not owner_org_mem or caller_org_mem.id != owner_org_mem.id:
            ShopMembership.objects.create(
                shop=shop,
                organization_membership=caller_org_mem,
                role=ShopRole.SHOP_MANAGER,
                scope=BranchAccessScope.ALL_BRANCHES,
                status=AssignmentStatus.ACTIVE,
            )

        return shop


def assign_shop_owner(shop_id, actor, target_org_membership_id):
    """
    Assign a SHOP_OWNER on a shop (remains in current status; does not auto-activate).
    Lock hierarchy: 1 -> 2 -> 3 -> 4.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Organization is inactive.")

        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_not_suspended(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem)

        target_org_mem = next(
            (
                m
                for m in org_memberships
                if str(m.id) == str(target_org_membership_id) and m.status == MembershipStatus.ACTIVE
            ),
            None,
        )
        if not target_org_mem:
            raise ValidationError(
                {"organization_membership_id": "Target user must hold an active membership in this organization."}
            )

        existing = next(
            (m for m in shop_memberships if m.organization_membership_id == target_org_mem.id),
            None,
        )
        if existing:
            existing.role = ShopRole.SHOP_OWNER
            existing.scope = BranchAccessScope.ALL_BRANCHES
            existing.status = AssignmentStatus.ACTIVE
            existing.save(update_fields=["role", "scope", "status", "updated_at"])
            return existing

        return ShopMembership.objects.create(
            shop=shop,
            organization_membership=target_org_mem,
            role=ShopRole.SHOP_OWNER,
            scope=BranchAccessScope.ALL_BRANCHES,
            status=AssignmentStatus.ACTIVE,
        )


def _activate_shop_locked(shop, org, org_memberships, shop_memberships, branches):
    """Shared invariant verification for transitioning PENDING_SETUP -> ACTIVE under locks."""
    if not org.is_active:
        raise ValidationError("Cannot activate a shop belonging to an inactive organization.")
    _require_not_suspended(shop)
    if shop.status != ShopStatus.PENDING_SETUP:
        raise ValidationError("Only shops in PENDING_SETUP status can be activated via activate_shop.")

    active_org_ids = {m.id for m in org_memberships if m.status == MembershipStatus.ACTIVE}
    if not _has_eligible_active_shop_owner(shop_memberships, active_org_ids):
        raise ValidationError("Shop cannot be activated without at least one eligible active Shop Owner.")

    active_branches = [b for b in branches if b.status == BranchStatus.ACTIVE]
    primary_branches = [b for b in active_branches if b.is_primary]
    if len(active_branches) < 1 or len(primary_branches) != 1:
        raise ValidationError(
            "Shop cannot be activated without at least one ACTIVE branch and exactly one ACTIVE primary branch."
        )

    shop.status = ShopStatus.ACTIVE
    shop.save(update_fields=["status", "updated_at"])
    return shop


def activate_shop(shop_id, actor):
    """
    Sole normal service that transitions a shop from PENDING_SETUP to ACTIVE.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        _require_not_suspended(shop)
        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem)

        return _activate_shop_locked(shop, org, org_memberships, shop_memberships, branches)


def deactivate_shop(shop_id, actor):
    """
    Deactivate a shop atomically, transitioning all ACTIVE branches to INACTIVE
    and clearing is_primary=False on all branches.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_not_suspended(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem)

        if shop.status == ShopStatus.INACTIVE:
            raise ValidationError("Shop is already inactive.")

        from apps.malls.models import MallLease, MallLeaseStatus
        if MallLease.objects.select_for_update().filter(shop=shop, status=MallLeaseStatus.ACTIVE).exists():
            raise ShopConflictError(
                "Cannot deactivate shop while active mall leases exist. Terminate or vacate active leases first."
            )

        shop.status = ShopStatus.INACTIVE
        shop.save(update_fields=["status", "updated_at"])

        for branch in branches:
            changed = False
            if branch.is_primary:
                branch.is_primary = False
                changed = True
            if branch.status == BranchStatus.ACTIVE:
                branch.status = BranchStatus.INACTIVE
                changed = True
            if changed:
                branch.save(update_fields=["is_primary", "status", "updated_at"])

        # Assert post-conditions
        if any(b.status == BranchStatus.ACTIVE or b.is_primary for b in branches):
            raise ValidationError("Deactivated shop cannot retain active or primary branches.")

        return shop


def reactivate_shop(shop_id, actor, primary_branch_id=None):
    """
    Reopen an INACTIVE shop to PENDING_SETUP without bulk-reactivating branches.
    If primary_branch_id is provided, reactivates only that single branch as primary
    and delegates to activate_shop() inside the same atomic transaction.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Cannot reactivate a shop belonging to an inactive organization.")

        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_not_suspended(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem)

        if shop.status != ShopStatus.INACTIVE:
            raise ValidationError("Only INACTIVE shops can be reactivated.")

        from apps.subscriptions import services as sub_services
        sub_services.enforce_shop_quota_locked(org)

        shop.status = ShopStatus.PENDING_SETUP
        shop.save(update_fields=["status", "updated_at"])

        if primary_branch_id:
            target_branch = next((b for b in branches if str(b.id) == str(primary_branch_id)), None)
            if not target_branch:
                raise ValidationError({"primary_branch_id": "Branch does not belong to this shop."})
            if target_branch.status == BranchStatus.INACTIVE:
                sub_services.enforce_branch_quota_locked(org)
            target_branch.status = BranchStatus.ACTIVE
            target_branch.is_primary = True
            target_branch.save(update_fields=["status", "is_primary", "updated_at"])
            return _activate_shop_locked(shop, org, org_memberships, shop_memberships, branches)

        return shop


def platform_suspend_shop(shop_id, actor):
    """
    Platform-enforced suspension. Strictly restricted to active platform admins/superusers.
    Lock hierarchy: 1 -> 3 -> 5.
    """
    from apps.platform_admin.permissions import resolve_platform_operator
    from apps.platform_admin.models import PlatformOperatorRole

    allowed, role = resolve_platform_operator(actor)
    if not allowed or role != PlatformOperatorRole.PLATFORM_ADMIN:
        raise PermissionDenied("Only platform administration can enforce a shop suspension.")
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        Organization.objects.select_for_update().get(pk=org_id)
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        branches = _get_locked_shop_branches(shop.id)

        shop.status = ShopStatus.SUSPENDED
        shop.save(update_fields=["status", "updated_at"])

        for branch in branches:
            if branch.is_primary or branch.status == BranchStatus.ACTIVE:
                branch.is_primary = False
                if branch.status == BranchStatus.ACTIVE:
                    branch.status = BranchStatus.INACTIVE
                branch.save(update_fields=["is_primary", "status", "updated_at"])
        return shop


def platform_unsuspend_shop(shop_id, actor, *, target_status=ShopStatus.PENDING_SETUP):
    """
    Platform-admin clearance lifting SUSPENDED -> PENDING_SETUP or INACTIVE.
    Strictly restricted to active platform admins/superusers; shop/org owners cannot invoke this.
    Never sets ShopStatus.ACTIVE directly while branches are inactive.
    Lock hierarchy: 1 -> 3 -> 5.
    """
    from apps.platform_admin.permissions import resolve_platform_operator
    from apps.platform_admin.models import PlatformOperatorRole

    allowed, role = resolve_platform_operator(actor)
    if not allowed or role != PlatformOperatorRole.PLATFORM_ADMIN:
        raise PermissionDenied("Only platform administration can lift a platform suspension.")
    if target_status not in (ShopStatus.PENDING_SETUP, ShopStatus.INACTIVE):
        raise ValidationError("Reinstating a suspended shop can only transition to PENDING_SETUP or INACTIVE.")
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Cannot reinstate a shop while its organization is inactive.")
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        branches = _get_locked_shop_branches(shop.id)

        if shop.status != ShopStatus.SUSPENDED:
            raise ValidationError("Shop is not suspended.")

        for branch in branches:
            if branch.is_primary or branch.status == BranchStatus.ACTIVE:
                branch.is_primary = False
                if branch.status == BranchStatus.ACTIVE:
                    branch.status = BranchStatus.INACTIVE
                branch.save(update_fields=["is_primary", "status", "updated_at"])

        shop.status = target_status
        shop.save(update_fields=["status", "updated_at"])
        return shop


def update_shop_details(shop_id, actor, validated_data):
    """
    Update allowed shop details respecting immutability, suspension, and role restrictions.
    Lock hierarchy: 1 -> 2 -> 3 -> 4.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )

        if not _can_manage_shop_details(caller_org_mem, caller_shop_mem):
            raise PermissionDenied("You do not have permission to update shop details.")

        is_owner_tier = (caller_org_mem and caller_org_mem.role == OrganizationRole.OWNER) or (
            caller_shop_mem and caller_shop_mem.role == ShopRole.SHOP_OWNER and caller_shop_mem.status == AssignmentStatus.ACTIVE
        )

        if "is_marketplace_enabled" in validated_data and not is_owner_tier:
            raise PermissionDenied("Only an Organization Owner or Shop Owner can modify marketplace opt-in settings.")

        new_name = validated_data.get("name")
        if new_name and new_name.strip() != shop.name:
            if Shop.objects.filter(organization=org, name=new_name.strip()).exclude(pk=shop.pk).exists():
                raise ValidationError({"name": "A shop with this name already exists in this organization."})
            shop.name = new_name.strip()

        for field in [
            "shop_type",
            "description",
            "contact_email",
            "contact_phone",
            "tax_identifier",
            "currency",
            "timezone",
            "is_marketplace_enabled",
        ]:
            if field in validated_data:
                setattr(shop, field, validated_data[field])

        shop.save()
        return shop


def transfer_shop_ownership(shop_id, actor, target_org_membership_id, demote_current_owner=False):
    """
    Transfer or share SHOP_OWNER role safely under locks.
    Lock hierarchy: 1 -> 2 -> 3 -> 4.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_not_suspended(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        _assert_caller_is_org_owner_or_shop_owner(caller_org_mem, caller_shop_mem)

        target_org_mem = next(
            (
                m
                for m in org_memberships
                if str(m.id) == str(target_org_membership_id) and m.status == MembershipStatus.ACTIVE
            ),
            None,
        )
        if not target_org_mem:
            raise ValidationError(
                {"target_organization_membership_id": "Target user must hold an active membership in this organization."}
            )

        target_shop_mem = next(
            (m for m in shop_memberships if m.organization_membership_id == target_org_mem.id),
            None,
        )
        if target_shop_mem:
            target_shop_mem.role = ShopRole.SHOP_OWNER
            target_shop_mem.scope = BranchAccessScope.ALL_BRANCHES
            target_shop_mem.status = AssignmentStatus.ACTIVE
            target_shop_mem.save(update_fields=["role", "scope", "status", "updated_at"])
        else:
            target_shop_mem = ShopMembership.objects.create(
                shop=shop,
                organization_membership=target_org_mem,
                role=ShopRole.SHOP_OWNER,
                scope=BranchAccessScope.ALL_BRANCHES,
                status=AssignmentStatus.ACTIVE,
            )

        if demote_current_owner and caller_shop_mem and caller_shop_mem.id != target_shop_mem.id:
            if caller_shop_mem.role == ShopRole.SHOP_OWNER:
                caller_shop_mem.role = ShopRole.SHOP_MANAGER
                caller_shop_mem.save(update_fields=["role", "updated_at"])

        return target_shop_mem


def assign_shop_member(shop_id, actor, target_org_membership_id, role, scope=None):
    """
    Assign (or reactivate removed) active OrganizationMembership onto a Shop.
    Lock hierarchy: 1 -> 2 -> 3 -> 4.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )

        # Tier authorization
        is_owner_tier = (caller_org_mem and caller_org_mem.role == OrganizationRole.OWNER) or (
            caller_shop_mem and caller_shop_mem.role == ShopRole.SHOP_OWNER and caller_shop_mem.status == AssignmentStatus.ACTIVE
        )
        is_org_admin = caller_org_mem and caller_org_mem.role == OrganizationRole.ADMIN
        is_shop_manager = (
            caller_shop_mem
            and caller_shop_mem.role == ShopRole.SHOP_MANAGER
            and caller_shop_mem.scope == BranchAccessScope.ALL_BRANCHES
            and caller_shop_mem.status == AssignmentStatus.ACTIVE
        )

        if is_owner_tier:
            pass
        elif is_org_admin:
            if role == ShopRole.SHOP_OWNER:
                raise PermissionDenied("Organization Administrators cannot assign Shop Owners.")
        elif is_shop_manager:
            if role in [ShopRole.SHOP_OWNER, ShopRole.SHOP_MANAGER]:
                raise PermissionDenied("Shop Managers can only assign Shop Staff or Shop Viewers.")
        else:
            raise PermissionDenied("You do not have permission to assign shop members.")

        target_org_mem = next(
            (
                m
                for m in org_memberships
                if str(m.id) == str(target_org_membership_id) and m.status == MembershipStatus.ACTIVE
            ),
            None,
        )
        if not target_org_mem:
            raise ValidationError(
                {"organization_membership_id": "Target user must hold an active membership in this organization."}
            )

        if role == ShopRole.SHOP_OWNER:
            resolved_scope = BranchAccessScope.ALL_BRANCHES
        elif scope is not None:
            resolved_scope = scope
        elif role == ShopRole.SHOP_MANAGER:
            resolved_scope = BranchAccessScope.ALL_BRANCHES
        else:
            resolved_scope = BranchAccessScope.ASSIGNED_BRANCHES

        existing = next(
            (m for m in shop_memberships if m.organization_membership_id == target_org_mem.id),
            None,
        )
        if existing:
            if existing.status != AssignmentStatus.REMOVED:
                raise ValidationError({"organization_membership_id": "User is already a member of this shop."})
            # Reactivate previously removed shop membership cleanly; branch assignments remain untouched/removed
            existing.role = role
            existing.scope = resolved_scope
            existing.status = AssignmentStatus.ACTIVE
            existing.save(update_fields=["role", "scope", "status", "updated_at"])
            return existing

        return ShopMembership.objects.create(
            shop=shop,
            organization_membership=target_org_mem,
            role=role,
            scope=resolved_scope,
            status=AssignmentStatus.ACTIVE,
        )


def update_shop_member(shop_id, member_id, actor, data):
    """
    Update shop member role, scope, or status with tier escalation and last-owner guards.
    Lock hierarchy: 1 -> 2 -> 3 -> 4.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        active_org_ids = {m.id for m in org_memberships if m.status == MembershipStatus.ACTIVE}
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        target_mem = next((m for m in shop_memberships if str(m.id) == str(member_id)), None)
        if not target_mem:
            raise ValidationError({"member_id": "Shop membership not found."})

        new_role = data.get("role", target_mem.role)
        new_scope = data.get("scope", target_mem.scope)
        new_status = data.get("status", target_mem.status)

        is_owner_tier = (caller_org_mem and caller_org_mem.role == OrganizationRole.OWNER) or (
            caller_shop_mem and caller_shop_mem.role == ShopRole.SHOP_OWNER and caller_shop_mem.status == AssignmentStatus.ACTIVE
        )
        is_org_admin = caller_org_mem and caller_org_mem.role == OrganizationRole.ADMIN
        is_shop_manager = (
            caller_shop_mem
            and caller_shop_mem.role == ShopRole.SHOP_MANAGER
            and caller_shop_mem.scope == BranchAccessScope.ALL_BRANCHES
            and caller_shop_mem.status == AssignmentStatus.ACTIVE
        )

        if is_owner_tier:
            pass
        elif is_org_admin:
            if target_mem.role == ShopRole.SHOP_OWNER or new_role == ShopRole.SHOP_OWNER:
                raise PermissionDenied("Organization Administrators cannot modify or promote Shop Owners.")
        elif is_shop_manager:
            if target_mem.role in [ShopRole.SHOP_OWNER, ShopRole.SHOP_MANAGER] or new_role in [
                ShopRole.SHOP_OWNER,
                ShopRole.SHOP_MANAGER,
            ]:
                raise PermissionDenied("Shop Managers can only manage Shop Staff and Shop Viewers.")
        else:
            raise PermissionDenied("You do not have permission to update shop members.")

        if new_role == ShopRole.SHOP_OWNER and new_scope != BranchAccessScope.ALL_BRANCHES:
            raise ValidationError({"scope": "Shop Owners must retain ALL_BRANCHES scope."})

        # Last-owner protection
        if target_mem.role == ShopRole.SHOP_OWNER and target_mem.status == AssignmentStatus.ACTIVE:
            if new_role != ShopRole.SHOP_OWNER or new_status != AssignmentStatus.ACTIVE:
                remaining_owners = [
                    m
                    for m in shop_memberships
                    if m.id != target_mem.id
                    and m.role == ShopRole.SHOP_OWNER
                    and m.status == AssignmentStatus.ACTIVE
                    and m.organization_membership_id in active_org_ids
                ]
                if not remaining_owners:
                    raise ValidationError("Cannot demote, suspend, or remove the last active Shop Owner.")

        # Lock branches (5) then branch assignments (6) in canonical order to keep roles consistent
        _get_locked_shop_branches(shop.id)
        locked_assignments = list(
            BranchAssignment.objects.select_for_update()
            .filter(shop_membership=target_mem)
            .exclude(status=AssignmentStatus.REMOVED)
            .order_by("id")
        )

        target_mem.role = new_role
        target_mem.scope = new_scope
        target_mem.status = new_status
        target_mem.save(update_fields=["role", "scope", "status", "updated_at"])

        max_level = SHOP_ROLE_LEVEL.get(new_role, 1)
        max_branch_role = (
            BranchRole.BRANCH_MANAGER
            if max_level >= 3
            else (BranchRole.BRANCH_STAFF if max_level == 2 else BranchRole.BRANCH_VIEWER)
        )
        for ba in locked_assignments:
            ba_changed = []
            if new_status == AssignmentStatus.REMOVED and ba.status != AssignmentStatus.REMOVED:
                ba.status = AssignmentStatus.REMOVED
                ba_changed.append("status")
            if BRANCH_ROLE_LEVEL.get(ba.role, 0) > max_level:
                ba.role = max_branch_role
                ba_changed.append("role")
            if ba_changed:
                ba_changed.append("updated_at")
                ba.save(update_fields=ba_changed)

        return target_mem


def remove_shop_member(shop_id, member_id, actor):
    """Soft-remove a shop member while protecting the last active Shop Owner."""
    return update_shop_member(shop_id, member_id, actor, {"status": AssignmentStatus.REMOVED})


def create_branch(shop_id, actor, validated_data):
    """
    Create a branch under a shop maintaining the primary-branch invariant.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_not_suspended(shop)
        if shop.status == ShopStatus.INACTIVE:
            raise ValidationError("Cannot create branches inside an inactive shop.")

        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        if not _can_manage_branches(caller_org_mem, caller_shop_mem):
            raise PermissionDenied("You do not have permission to create branches for this shop.")

        code = validated_data["code"].strip().upper()
        name = validated_data["name"].strip()

        if any(b.code == code for b in branches):
            raise ValidationError({"code": "A branch with this code already exists in this shop."})
        if any(b.name == name for b in branches):
            raise ValidationError({"name": "A branch with this name already exists in this shop."})

        req_status = validated_data.get("status", BranchStatus.ACTIVE)
        req_is_primary = validated_data.get("is_primary", False)

        if req_status != BranchStatus.ACTIVE and req_is_primary:
            raise ValidationError({"is_primary": "Only an ACTIVE branch can be designated as primary."})

        if req_status != BranchStatus.INACTIVE:
            from apps.subscriptions import services as sub_services
            sub_services.enforce_branch_quota_locked(org)

        has_active_primary = any(b.status == BranchStatus.ACTIVE and b.is_primary for b in branches)

        if req_status == BranchStatus.ACTIVE:
            if not has_active_primary:
                req_is_primary = True
            elif req_is_primary:
                for b in branches:
                    if b.is_primary:
                        b.is_primary = False
                        b.save(update_fields=["is_primary", "updated_at"])

        return Branch.objects.create(
            shop=shop,
            name=name,
            code=code,
            is_primary=req_is_primary,
            status=req_status,
            phone_number=validated_data.get("phone_number", ""),
            email=validated_data.get("email", ""),
            address_line1=validated_data.get("address_line1", ""),
            address_line2=validated_data.get("address_line2", ""),
            city=validated_data.get("city", ""),
            state=validated_data.get("state", ""),
            postal_code=validated_data.get("postal_code", ""),
            country=validated_data.get("country", "India"),
        )


def set_primary_branch(shop_id, branch_id, actor):
    """
    Atomically promote an ACTIVE branch to is_primary=True.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise ValidationError("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        if not _can_manage_branches(caller_org_mem, caller_shop_mem):
            raise PermissionDenied("Only Shop Admins or Managers can designate the primary branch.")

        target = next((b for b in branches if str(b.id) == str(branch_id)), None)
        if not target:
            raise ValidationError({"branch_id": "Branch does not belong to this shop."})
        if target.status != BranchStatus.ACTIVE:
            raise ValidationError("Only an ACTIVE branch can be designated as primary.")

        if target.is_primary:
            return target

        for b in branches:
            if b.is_primary and b.id != target.id:
                b.is_primary = False
                b.save(update_fields=["is_primary", "updated_at"])

        target.is_primary = True
        target.save(update_fields=["is_primary", "updated_at"])
        return target


def update_branch(shop_id, branch_id, actor, validated_data):
    """
    Update branch metadata or status while enforcing primary branch and BranchManager bounds.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5 -> 6.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)
        target = next((b for b in branches if str(b.id) == str(branch_id)), None)
        if not target:
            raise ValidationError({"branch_id": "Branch does not belong to this shop."})

        branch_assignments = list(
            BranchAssignment.objects.select_for_update()
            .filter(branch=target)
            .order_by("id")
        )

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        is_shop_branch_admin = _can_manage_branches(caller_org_mem, caller_shop_mem)

        is_branch_mgr = False
        if not is_shop_branch_admin and caller_shop_mem and caller_shop_mem.status == AssignmentStatus.ACTIVE:
            if SHOP_ROLE_LEVEL.get(caller_shop_mem.role, 0) >= SHOP_ROLE_LEVEL[ShopRole.SHOP_MANAGER]:
                is_branch_mgr = any(
                    ba.shop_membership_id == caller_shop_mem.id
                    and ba.status == AssignmentStatus.ACTIVE
                    and ba.role == BranchRole.BRANCH_MANAGER
                    for ba in branch_assignments
                )

        if not is_shop_branch_admin and not is_branch_mgr:
            raise PermissionDenied("You do not have permission to update this branch.")

        new_status = validated_data.get("status", target.status)
        if not is_shop_branch_admin:
            # BranchManager restrictions
            if "name" in validated_data and validated_data["name"].strip() != target.name:
                raise PermissionDenied("Branch Managers cannot rename a branch.")
            if new_status == BranchStatus.INACTIVE or target.status == BranchStatus.INACTIVE:
                raise PermissionDenied("Branch Managers cannot deactivate or reactivate an INACTIVE branch.")

        if shop.status == ShopStatus.INACTIVE and new_status == BranchStatus.ACTIVE:
            raise ValidationError("Cannot activate a branch while its parent shop is INACTIVE.")

        if target.status == BranchStatus.INACTIVE and new_status != BranchStatus.INACTIVE:
            from apps.subscriptions import services as sub_services
            sub_services.enforce_branch_quota_locked(org)

        # Handle status transitions for primary branch invariant and active mall leases
        if target.status != BranchStatus.INACTIVE and new_status == BranchStatus.INACTIVE:
            from apps.malls.models import MallLease, MallLeaseStatus
            if MallLease.objects.select_for_update().filter(branch=target, status=MallLeaseStatus.ACTIVE).exists():
                raise ShopConflictError(
                    "Cannot deactivate branch while active mall leases exist. Terminate or vacate active leases first."
                )
        if target.status == BranchStatus.ACTIVE and new_status != BranchStatus.ACTIVE:
            if target.is_primary:
                other_active = [b for b in branches if b.id != target.id and b.status == BranchStatus.ACTIVE]
                if other_active:
                    raise ValidationError(
                        "Promote another ACTIVE branch to primary before moving this branch out of ACTIVE status."
                    )
                if shop.status == ShopStatus.ACTIVE:
                    raise ValidationError(
                        "Cannot deactivate or place the sole ACTIVE branch into maintenance while the shop is ACTIVE."
                    )
                target.is_primary = False
        elif target.status != BranchStatus.ACTIVE and new_status == BranchStatus.ACTIVE:
            has_other_primary = any(b.id != target.id and b.status == BranchStatus.ACTIVE and b.is_primary for b in branches)
            if not has_other_primary:
                target.is_primary = True

        if "name" in validated_data and is_shop_branch_admin:
            new_name = validated_data["name"].strip()
            if any(b.id != target.id and b.name == new_name for b in branches):
                raise ValidationError({"name": "A branch with this name already exists in this shop."})
            target.name = new_name

        for field in [
            "phone_number",
            "email",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
        ]:
            if field in validated_data:
                setattr(target, field, validated_data[field])

        target.status = new_status
        target.save()
        return target


def deactivate_branch(shop_id, branch_id, actor):
    """Deactivate a branch (requires shop-level branch permission)."""
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        if not _can_manage_branches(caller_org_mem, caller_shop_mem):
            raise PermissionDenied("Only Shop Administrators or Managers can deactivate branches.")

        target = next((b for b in branches if str(b.id) == str(branch_id)), None)
        if not target:
            raise ValidationError({"branch_id": "Branch does not belong to this shop."})

        from apps.malls.models import MallLease, MallLeaseStatus
        if MallLease.objects.select_for_update().filter(branch=target, status=MallLeaseStatus.ACTIVE).exists():
            raise ShopConflictError(
                "Cannot deactivate branch while active mall leases exist. Terminate or vacate active leases first."
            )

        if target.is_primary:
            other_active = [b for b in branches if b.id != target.id and b.status == BranchStatus.ACTIVE]
            if other_active:
                raise ValidationError(
                    "Promote another ACTIVE branch to primary before deactivating this branch."
                )
            if shop.status == ShopStatus.ACTIVE:
                raise ValidationError("Cannot deactivate the sole ACTIVE primary branch of an ACTIVE shop.")
            target.is_primary = False

        target.status = BranchStatus.INACTIVE
        target.save(update_fields=["status", "is_primary", "updated_at"])
        return target


def reactivate_branch(shop_id, branch_id, actor):
    """Reactivate an INACTIVE/MAINTENANCE branch cleanly."""
    return update_branch(shop_id, branch_id, actor, {"status": BranchStatus.ACTIVE})


def assign_branch_staff(shop_id, branch_id, actor, shop_membership_id, role):
    """
    Assign a ShopMembership to a specific Branch strictly respecting BranchRole <= ShopRole.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5 -> 6.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        active_org_ids = {m.id for m in org_memberships if m.status == MembershipStatus.ACTIVE}
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        branch = next((b for b in branches if str(b.id) == str(branch_id)), None)
        if not branch:
            raise ValidationError({"branch_id": "Branch does not belong to this shop."})

        branch_assignments = list(
            BranchAssignment.objects.select_for_update()
            .filter(branch=branch)
            .order_by("id")
        )

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        is_shop_branch_admin = _can_manage_branches(caller_org_mem, caller_shop_mem)

        is_branch_mgr = False
        if not is_shop_branch_admin and caller_shop_mem and caller_shop_mem.status == AssignmentStatus.ACTIVE:
            if SHOP_ROLE_LEVEL.get(caller_shop_mem.role, 0) >= SHOP_ROLE_LEVEL[ShopRole.SHOP_MANAGER]:
                is_branch_mgr = any(
                    ba.shop_membership_id == caller_shop_mem.id
                    and ba.status == AssignmentStatus.ACTIVE
                    and ba.role == BranchRole.BRANCH_MANAGER
                    for ba in branch_assignments
                )

        if not is_shop_branch_admin and not is_branch_mgr:
            raise PermissionDenied("You do not have permission to assign staff to this branch.")

        if is_branch_mgr and not is_shop_branch_admin and role == BranchRole.BRANCH_MANAGER:
            raise PermissionDenied("Branch Managers can only assign BRANCH_STAFF or BRANCH_VIEWER roles.")

        target_shop_mem = next(
            (m for m in shop_memberships if str(m.id) == str(shop_membership_id)),
            None,
        )
        if not target_shop_mem:
            raise ValidationError(
                {"shop_membership_id": "Target membership does not belong to this shop."}
            )
        if (
            target_shop_mem.status != AssignmentStatus.ACTIVE
            or target_shop_mem.organization_membership_id not in active_org_ids
        ):
            raise ValidationError(
                {"shop_membership_id": "Target member must hold both active Organization and Shop memberships."}
            )

        if BRANCH_ROLE_LEVEL.get(role, 0) > SHOP_ROLE_LEVEL.get(target_shop_mem.role, 0):
            raise ValidationError(
                {"role": "Branch role cannot exceed the member's ShopMembership role ceiling."}
            )

        existing = next(
            (ba for ba in branch_assignments if ba.shop_membership_id == target_shop_mem.id),
            None,
        )
        if existing:
            if existing.status != AssignmentStatus.REMOVED:
                raise ValidationError({"shop_membership_id": "Staff member is already assigned to this branch."})
            existing.role = role
            existing.status = AssignmentStatus.ACTIVE
            existing.save(update_fields=["role", "status", "updated_at"])
            return existing

        return BranchAssignment.objects.create(
            branch=branch,
            shop_membership=target_shop_mem,
            role=role,
            status=AssignmentStatus.ACTIVE,
        )


def update_branch_staff(shop_id, branch_id, assignment_id, actor, data):
    """
    Update or remove branch staff assignment cleanly under locks.
    Lock hierarchy: 1 -> 2 -> 3 -> 4 -> 5 -> 6.
    """
    org_id, _ = _resolve_shop_and_org_ids(shop_id)
    with transaction.atomic():
        org = Organization.objects.select_for_update().get(pk=org_id)
        if not org.is_active:
            raise PermissionDenied("Organization is inactive.")
        org_memberships = list(
            OrganizationMembership.objects.select_for_update().filter(organization=org).order_by("id")
        )
        caller_org_mem = next(
            (m for m in org_memberships if m.user_id == actor.id and m.status == MembershipStatus.ACTIVE),
            None,
        )
        shop = Shop.objects.select_for_update().get(pk=shop_id)
        _require_operational_shop(shop)
        shop_memberships = _get_locked_shop_memberships(shop.id)
        branches = _get_locked_shop_branches(shop.id)

        branch = next((b for b in branches if str(b.id) == str(branch_id)), None)
        if not branch:
            raise ValidationError({"branch_id": "Branch does not belong to this shop."})

        branch_assignments = list(
            BranchAssignment.objects.select_for_update()
            .filter(branch=branch)
            .order_by("id")
        )
        target_assignment = next((ba for ba in branch_assignments if str(ba.id) == str(assignment_id)), None)
        if not target_assignment:
            raise ValidationError({"assignment_id": "Branch assignment not found for this branch."})

        caller_shop_mem = next(
            (m for m in shop_memberships if caller_org_mem and m.organization_membership_id == caller_org_mem.id),
            None,
        )
        is_shop_branch_admin = _can_manage_branches(caller_org_mem, caller_shop_mem)

        is_branch_mgr = False
        if not is_shop_branch_admin and caller_shop_mem and caller_shop_mem.status == AssignmentStatus.ACTIVE:
            if SHOP_ROLE_LEVEL.get(caller_shop_mem.role, 0) >= SHOP_ROLE_LEVEL[ShopRole.SHOP_MANAGER]:
                is_branch_mgr = any(
                    ba.shop_membership_id == caller_shop_mem.id
                    and ba.status == AssignmentStatus.ACTIVE
                    and ba.role == BranchRole.BRANCH_MANAGER
                    for ba in branch_assignments
                )

        if not is_shop_branch_admin and not is_branch_mgr:
            raise PermissionDenied("You do not have permission to modify assignments for this branch.")

        new_role = data.get("role", target_assignment.role)
        new_status = data.get("status", target_assignment.status)

        if is_branch_mgr and not is_shop_branch_admin:
            if target_assignment.role == BranchRole.BRANCH_MANAGER or new_role == BranchRole.BRANCH_MANAGER:
                raise PermissionDenied("Branch Managers cannot assign or modify Branch Manager roles.")

        target_shop_mem = next(
            (m for m in shop_memberships if m.id == target_assignment.shop_membership_id),
            None,
        )
        if target_shop_mem and BRANCH_ROLE_LEVEL.get(new_role, 0) > SHOP_ROLE_LEVEL.get(target_shop_mem.role, 0):
            raise ValidationError(
                {"role": "Branch role cannot exceed the member's ShopMembership role ceiling."}
            )

        target_assignment.role = new_role
        target_assignment.status = new_status
        target_assignment.save(update_fields=["role", "status", "updated_at"])
        return target_assignment


def remove_branch_staff(shop_id, branch_id, assignment_id, actor):
    """Soft-remove a branch assignment."""
    return update_branch_staff(shop_id, branch_id, assignment_id, actor, {"status": AssignmentStatus.REMOVED})


def validate_org_member_deactivation_locked(organization, org_membership):
    """
    Called by apps.organizations inside an atomic transaction where Organization (1) and
    OrganizationMembership (2) are ALREADY locked. Locks Shop (3) and ShopMembership (4)
    in canonical order to prevent orphaning any active Shop of its sole SHOP_OWNER.
    """
    candidate_shop_ids = list(
        ShopMembership.objects.filter(
            organization_membership=org_membership,
            role=ShopRole.SHOP_OWNER,
            status=AssignmentStatus.ACTIVE,
        )
        .values_list("shop_id", flat=True)
        .distinct()
    )
    if not candidate_shop_ids:
        return

    locked_shops = list(
        Shop.objects.select_for_update()
        .filter(id__in=candidate_shop_ids, organization=organization)
        .order_by("id")
    )
    for shop in locked_shops:
        if shop.status == ShopStatus.ACTIVE:
            locked_shop_members = list(
                ShopMembership.objects.select_for_update()
                .filter(shop=shop, role=ShopRole.SHOP_OWNER, status=AssignmentStatus.ACTIVE)
                .select_related("organization_membership")
                .order_by("id")
            )
            other_active_owners = [
                m
                for m in locked_shop_members
                if m.organization_membership_id != org_membership.id
                and m.organization_membership.status == MembershipStatus.ACTIVE
            ]
            if not other_active_owners:
                raise ValidationError(
                    f"Cannot suspend or remove this organization member while they are the sole active Shop Owner of active shop '{shop.name}'. Transfer shop ownership first."
                )
