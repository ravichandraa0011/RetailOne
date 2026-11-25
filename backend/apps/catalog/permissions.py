from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.organizations.models import OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    BranchAccessScope,
    Shop,
    ShopRole,
    ShopStatus,
)
from apps.shops.permissions import resolve_shop_access


def is_catalog_manager(org_mem, shop_mem):
    """
    Catalog managers are Org Owners, Org Admins, Shop Owners,
    and Shop Managers with ALL_BRANCHES scope.
    BRANCH_MANAGER (ASSIGNED_BRANCHES), SHOP_STAFF, and SHOP_VIEWER are excluded.
    """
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


def _get_target_shop(view):
    if hasattr(view, "_resolved_shop") and view._resolved_shop is not None:
        return view._resolved_shop
    shop_id = view.kwargs.get("shop_id")
    shop = get_object_or_404(Shop, pk=shop_id)
    view._resolved_shop = shop
    return shop


class CanAccessCatalog(permissions.BasePermission):
    """
    Read-only catalog access.
    - Never grants access to SUSPENDED shops.
    - Catalog managers can read catalog across ACTIVE, PENDING_SETUP, and INACTIVE shops.
    - Active SHOP_STAFF, SHOP_VIEWER, and BRANCH_MANAGER can read ACTIVE catalog items
      only when the Shop itself is ACTIVE.
    """

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status == ShopStatus.SUSPENDED:
            return False
        if is_catalog_manager(org_mem, shop_mem):
            return True
        if shop_mem and shop_mem.status == AssignmentStatus.ACTIVE and shop.status == ShopStatus.ACTIVE:
            return True
        return False


class CanManageCatalog(permissions.BasePermission):
    """
    Write access for Categories, Products, and Variants/SKUs.
    Restricted to Catalog Managers on non-SUSPENDED, non-INACTIVE shops.
    """

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        return is_catalog_manager(org_mem, shop_mem)


class CanManageProductImages(permissions.BasePermission):
    """
    Write access for Product Images (upload, metadata, reorder, set primary, delete).
    - Allowed for Catalog Managers (non-archived products inside ACTIVE/PENDING_SETUP shops).
    - Allowed for active SHOP_STAFF strictly inside ACTIVE shops (service/view enforces ACTIVE product).
    - Explicitly denied for BRANCH_MANAGER (ASSIGNED_BRANCHES) and SHOP_VIEWER.
    """

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False
        if is_catalog_manager(org_mem, shop_mem):
            return True
        if (
            shop.status == ShopStatus.ACTIVE
            and shop_mem
            and shop_mem.status == AssignmentStatus.ACTIVE
            and shop_mem.role == ShopRole.SHOP_STAFF
        ):
            return True
        return False
