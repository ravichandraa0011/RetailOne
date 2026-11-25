from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.inventory.permissions import is_shop_wide_inventory_manager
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


def _has_any_pos_operator_access(shop, org_mem, shop_mem):
    if is_shop_wide_inventory_manager(org_mem, shop_mem):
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


class CanAccessShopPOS(permissions.BasePermission):
    """Read-only POS sale history, detail, and receipt access scoped per permitted branch."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status == ShopStatus.SUSPENDED:
            return False
        if shop.status == ShopStatus.INACTIVE:
            return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (
                shop_mem is not None and shop_mem.role == ShopRole.SHOP_OWNER
            )
        if shop.status == ShopStatus.PENDING_SETUP:
            return is_shop_wide_inventory_manager(org_mem, shop_mem)
        return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (shop_mem is not None)


class CanOperateShopPOS(permissions.BasePermission):
    """
    Allows POS write endpoints when shop is ACTIVE and caller holds at least BRANCH_STAFF
    somewhere in the shop (branch-level assignment verified in services).
    Denies VIEWERs, PENDING_SETUP, INACTIVE, and SUSPENDED shops.
    """

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status != ShopStatus.ACTIVE:
            return False
        return _has_any_pos_operator_access(shop, org_mem, shop_mem)


class CanLookupBranchPOS(permissions.BasePermission):
    """Read-only branch catalog/stock lookup scoped to a specific branch."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem or shop.status in (ShopStatus.SUSPENDED, ShopStatus.INACTIVE):
            return False
        if shop.status == ShopStatus.PENDING_SETUP and not is_shop_wide_inventory_manager(org_mem, shop_mem):
            return False
        branch = get_object_or_404(Branch, pk=view.kwargs.get("branch_id"), shop=shop)
        effective_role, _ = get_effective_branch_role(org_mem, shop_mem, branch)
        if not effective_role:
            return False
        request.branch = branch
        return True


class CanCheckoutBranchPOS(permissions.BasePermission):
    """Branch-scoped atomic POS checkout restricted to BRANCH_STAFF+ on ACTIVE shop & branch."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem or shop.status != ShopStatus.ACTIVE:
            return False
        branch = get_object_or_404(Branch, pk=view.kwargs.get("branch_id"), shop=shop)
        effective_role, is_shop_wide = get_effective_branch_role(org_mem, shop_mem, branch)
        if is_shop_wide or effective_role in (BranchRole.BRANCH_MANAGER, BranchRole.BRANCH_STAFF):
            request.branch = branch
            return True
        return False
