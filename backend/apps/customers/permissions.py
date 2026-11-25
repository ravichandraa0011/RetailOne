from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.inventory.permissions import is_shop_wide_inventory_manager
from apps.organizations.models import OrganizationRole
from apps.shops.models import Shop, ShopRole, ShopStatus
from apps.shops.permissions import resolve_shop_access

from .services import has_customer_manager_access, has_customer_operator_access


def _get_target_shop(view):
    if hasattr(view, "_resolved_shop") and view._resolved_shop is not None:
        return view._resolved_shop
    shop_id = view.kwargs.get("shop_id")
    shop = get_object_or_404(Shop, pk=shop_id)
    view._resolved_shop = shop
    return shop


class CanAccessShopCustomers(permissions.BasePermission):
    """Read-only customer directory and branch-scoped history access."""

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


class CanOperateShopCustomers(permissions.BasePermission):
    """Create/edit customer directory profiles on ACTIVE shops for BRANCH_STAFF+."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem or shop.status != ShopStatus.ACTIVE:
            return False
        return has_customer_operator_access(shop, org_mem, shop_mem)


class CanManageShopCustomers(permissions.BasePermission):
    """Deactivate/reactivate customer profiles restricted to BRANCH_MANAGER+ or Shop-Wide Manager on ACTIVE shops."""

    def has_permission(self, request, view):
        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem or shop.status != ShopStatus.ACTIVE:
            return False
        return has_customer_manager_access(shop, org_mem, shop_mem)
