from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.organizations.models import OrganizationRole
from apps.shops.models import AssignmentStatus, BranchAccessScope, Shop, ShopRole
from apps.shops.permissions import CanAccessShop, resolve_shop_access


class CanReadShopPayments(permissions.BasePermission):
    """Shop-scoped read permission for payments, allocations, refunds, settlements, and ledger entries."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        return CanAccessShop().has_permission(request, view)


class CanManageShopPayments(permissions.BasePermission):
    """
    Requires Org Owner/Admin, Shop Owner, or Shop-Wide Manager (ALL_BRANCHES)
    for onboarding, settlement generation, and high-privilege shop payment ops.
    """

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        shop_id = view.kwargs.get("shop_id")
        if not shop_id:
            return False
        shop = get_object_or_404(Shop, pk=shop_id)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False
        if org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN):
            return True
        if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
            return False
        return bool(
            shop_mem.role == ShopRole.SHOP_OWNER
            or (shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES)
        )


__all__ = [
    "CanReadShopPayments",
    "CanManageShopPayments",
]
