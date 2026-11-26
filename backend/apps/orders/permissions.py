from rest_framework import permissions

from apps.organizations.models import OrganizationRole
from apps.shops.models import (
    AssignmentStatus,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    ShopRole,
)
from apps.shops.permissions import CanAccessShop


def get_seller_permitted_branch_ids(shop, org_mem, shop_mem):
    """Return all branch IDs in `shop` visible to the caller, respecting ASSIGNED_BRANCHES scope."""
    if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
        return list(Branch.objects.filter(shop=shop).values_list("id", flat=True))
    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return []
    if shop_mem.role == ShopRole.SHOP_OWNER or shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        return list(Branch.objects.filter(shop=shop).values_list("id", flat=True))
    return list(
        BranchAssignment.objects.filter(
            shop_membership=shop_mem,
            branch__shop=shop,
            status=AssignmentStatus.ACTIVE,
        ).values_list("branch_id", flat=True)
    )


class CanReadShopOrders(permissions.BasePermission):
    """Shop-scoped read permission for ShopOrder lists and details (branch-scoped for restricted staff)."""

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False
        return CanAccessShop().has_permission(request, view)


__all__ = [
    "CanReadShopOrders",
    "get_seller_permitted_branch_ids",
]
