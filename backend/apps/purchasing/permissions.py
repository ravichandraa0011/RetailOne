from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.inventory.permissions import is_shop_wide_inventory_manager
from apps.organizations.models import OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    BranchAssignment,
    BranchRole,
    Shop,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import resolve_shop_access


def _get_target_shop(view):
    if hasattr(view, "_resolved_shop") and view._resolved_shop is not None:
        return view._resolved_shop
    shop_id = view.kwargs.get("shop_id")
    shop = get_object_or_404(Shop, pk=shop_id)
    view._resolved_shop = shop
    return shop


def _has_any_branch_manager_assignment(shop, org_mem, shop_mem):
    if is_shop_wide_inventory_manager(org_mem, shop_mem):
        return True
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE or shop_mem.role != ShopRole.SHOP_MANAGER:
        return False
    return BranchAssignment.objects.filter(
        shop_membership=shop_mem,
        status=AssignmentStatus.ACTIVE,
        role=BranchRole.BRANCH_MANAGER,
        branch__shop=shop,
    ).exists()


def _check_purchasing_read_status(shop, org_mem, shop_mem):
    if shop.status == ShopStatus.SUSPENDED:
        return False
    if shop.status == ShopStatus.INACTIVE:
        return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (
            shop_mem is not None and shop_mem.role == ShopRole.SHOP_OWNER
        )
    if shop.status == ShopStatus.PENDING_SETUP:
        return is_shop_wide_inventory_manager(org_mem, shop_mem)
    return org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN] or (shop_mem is not None)


class CanAccessPurchasing(permissions.BasePermission):
    """Read-only access for suppliers, purchase orders, and purchase receipts."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        return _check_purchasing_read_status(shop, org_mem, shop_mem)


class CanManageSuppliers(permissions.BasePermission):
    """Shop-wide managers only (`Org OWNER/ADMIN`, `SHOP_OWNER`, `ALL_BRANCHES SHOP_MANAGER`)."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        return is_shop_wide_inventory_manager(org_mem, shop_mem)


class CanManagePurchaseOrders(permissions.BasePermission):
    """
    Allows PO create/edit/submit/cancel/receive on ACTIVE shops for Shop-Wide Managers
    and active BRANCH_MANAGERs (branch ownership & approval ceiling enforced in services).
    Strictly denies STAFF and VIEWER roles.
    """

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status != ShopStatus.ACTIVE:
            return False
        return _has_any_branch_manager_assignment(shop, org_mem, shop_mem)


class CanApprovePurchaseOrders(permissions.BasePermission):
    """PO approve and close-short transitions restricted strictly to Shop-Wide Managers on ACTIVE shops."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status != ShopStatus.ACTIVE:
            return False
        return is_shop_wide_inventory_manager(org_mem, shop_mem)
