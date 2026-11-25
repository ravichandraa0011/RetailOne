from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.organizations.models import OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    Shop,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import get_effective_branch_role, resolve_shop_access


def _get_target_shop(view):
    if hasattr(view, "_resolved_shop") and view._resolved_shop is not None:
        return view._resolved_shop
    shop_id = view.kwargs.get("shop_id")
    shop = get_object_or_404(Shop, pk=shop_id)
    view._resolved_shop = shop
    return shop


def is_shop_wide_inventory_manager(org_mem, shop_mem):
    if not org_mem:
        return False
    if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return True
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return False
    if shop_mem.role == ShopRole.SHOP_OWNER:
        return True
    if shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        return True
    return False


def get_permitted_branch_ids(shop, org_mem, shop_mem):
    """
    Returns list of UUID branch IDs accessible to the caller inside `shop`.
    Org OWNER/ADMIN and ALL_BRANCHES shop members see all branches of `shop`.
    ASSIGNED_BRANCHES members see only branches with an active BranchAssignment.
    """
    if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return list(Branch.objects.filter(shop=shop).values_list("id", flat=True))
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return []
    if shop_mem.scope == BranchAccessScope.ALL_BRANCHES or shop_mem.role == ShopRole.SHOP_OWNER:
        return list(Branch.objects.filter(shop=shop).values_list("id", flat=True))
    return list(
        BranchAssignment.objects.filter(
            shop_membership=shop_mem,
            status=AssignmentStatus.ACTIVE,
            branch__shop=shop,
        ).values_list("branch_id", flat=True)
    )


def _check_shop_read_status(shop, org_mem, shop_mem):
    if shop.status == ShopStatus.SUSPENDED:
        return False
    if shop.status == ShopStatus.INACTIVE:
        return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (
            shop_mem is not None and shop_mem.role == ShopRole.SHOP_OWNER
        )
    if shop.status == ShopStatus.PENDING_SETUP:
        return is_shop_wide_inventory_manager(org_mem, shop_mem)
    return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (shop_mem is not None)


class CanAccessShopInventory(permissions.BasePermission):
    """Read-only shop inventory summary, transfers list, and movement history."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        return _check_shop_read_status(shop, org_mem, shop_mem)


class CanAccessBranchInventory(permissions.BasePermission):
    """Read-only access scoped cleanly to a specific branch."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem or not _check_shop_read_status(shop, org_mem, shop_mem):
            return False
        branch = get_object_or_404(Branch, pk=view.kwargs.get("branch_id"), shop=shop)
        effective_role, _ = get_effective_branch_role(org_mem, shop_mem, branch)
        if not effective_role:
            return False
        request.branch = branch
        return True


class CanManageBranchInventory(permissions.BasePermission):
    """Write access for branch receipts and adjustments (BRANCH_MANAGER+ only; STAFF/VIEWER denied)."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        branch = get_object_or_404(Branch, pk=view.kwargs.get("branch_id"), shop=shop)
        effective_role, is_shop_wide = get_effective_branch_role(org_mem, shop_mem, branch)
        if shop.status == ShopStatus.PENDING_SETUP and not is_shop_wide:
            return False
        if is_shop_wide or effective_role == BranchRole.BRANCH_MANAGER:
            request.branch = branch
            return True
        return False


class CanManageTransfers(permissions.BasePermission):
    """
    Allows transfer create/edit/cancel/dispatch/receive calls for Shop-Wide Managers
    and BRANCH_MANAGERs (branch-level source/destination scope enforced in services).
    Strictly denies SHOP_STAFF, BRANCH_STAFF, SHOP_VIEWER, BRANCH_VIEWER.
    """

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        if is_shop_wide_inventory_manager(org_mem, shop_mem):
            return True
        if shop.status == ShopStatus.PENDING_SETUP:
            return False
        if (
            shop_mem
            and shop_mem.status == AssignmentStatus.ACTIVE
            and shop_mem.role == ShopRole.SHOP_MANAGER
            and BranchAssignment.objects.filter(
                shop_membership=shop_mem,
                status=AssignmentStatus.ACTIVE,
                role=BranchRole.BRANCH_MANAGER,
                branch__shop=shop,
            ).exists()
        ):
            return True
        return False


class CanRecoverTransfers(permissions.BasePermission):
    """Return/Redirect recovery on DISPATCHED transfers restricted to Shop-Wide Managers."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        return is_shop_wide_inventory_manager(org_mem, shop_mem)


class CanReverseMovement(permissions.BasePermission):
    """Movement reversal allowed for Shop-Wide Managers or BRANCH_MANAGERs (branch/type verified in service)."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        if is_shop_wide_inventory_manager(org_mem, shop_mem):
            return True
        if shop.status == ShopStatus.PENDING_SETUP:
            return False
        if (
            shop_mem
            and shop_mem.status == AssignmentStatus.ACTIVE
            and shop_mem.role == ShopRole.SHOP_MANAGER
            and BranchAssignment.objects.filter(
                shop_membership=shop_mem,
                status=AssignmentStatus.ACTIVE,
                role=BranchRole.BRANCH_MANAGER,
                branch__shop=shop,
            ).exists()
        ):
            return True
        return False
