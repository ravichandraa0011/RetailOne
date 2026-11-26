import uuid

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.inventory.permissions import get_permitted_branch_ids, is_shop_wide_inventory_manager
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
from apps.shops.permissions import resolve_shop_access


def parse_uuid_param(raw_value, field_name: str) -> uuid.UUID:
    """Validate and parse a UUID query parameter cleanly into 400 ValidationError on malformed input."""
    try:
        return uuid.UUID(str(raw_value).strip())
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({field_name: f"Invalid UUID value for '{field_name}'."})


def _get_target_shop(view) -> Shop:
    if hasattr(view, "_resolved_shop") and view._resolved_shop is not None:
        return view._resolved_shop
    shop_id = view.kwargs.get("shop_id")
    shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
    if not shop:
        raise Http404("Shop not found.")
    view._resolved_shop = shop
    return shop


class CanAccessShopAnalytics(permissions.BasePermission):
    """
    Read-only access control for Shop operational & omnichannel analytics.
    Enforces organization/shop membership, shop lifecycle visibility, and active scope.
    """

    def has_permission(self, request, view):
        if request.method not in permissions.SAFE_METHODS:
            return False

        shop = _get_target_shop(view)
        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        is_org_owner_or_admin = org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
        if not is_org_owner_or_admin and not shop_mem:
            return False

        if shop.status in (ShopStatus.INACTIVE, ShopStatus.SUSPENDED):
            return bool(
                is_org_owner_or_admin
                or (shop_mem is not None and shop_mem.role == ShopRole.SHOP_OWNER)
            )

        if shop.status == ShopStatus.PENDING_SETUP:
            return is_shop_wide_inventory_manager(org_mem, shop_mem)

        return True


def resolve_shop_analytics_scope(request, shop: Shop, *, branch_param: str | None = None) -> dict:
    """
    Resolve effective permitted branch UUIDs and sensitive financial-cost visibility
    (cost prices, stock cost valuation, purchasing spend) for the authenticated caller.
    """
    org_mem = request.org_membership
    shop_mem = request.shop_membership

    permitted_branch_ids = get_permitted_branch_ids(shop, org_mem, shop_mem)
    selected_branch = None

    if branch_param:
        branch_uuid = parse_uuid_param(branch_param, "branch")
        selected_branch = get_object_or_404(Branch, pk=branch_uuid, shop=shop)
        if branch_uuid not in permitted_branch_ids:
            raise PermissionDenied("You do not have access to this branch's analytics.")
        effective_branch_ids = [branch_uuid]
    else:
        effective_branch_ids = list(permitted_branch_ids)

    is_shop_wide = is_shop_wide_inventory_manager(org_mem, shop_mem)
    if is_shop_wide:
        can_view_cost_data = True
    elif (
        shop_mem is not None
        and shop_mem.status == AssignmentStatus.ACTIVE
        and shop_mem.role == ShopRole.SHOP_MANAGER
        and shop_mem.scope == BranchAccessScope.ASSIGNED_BRANCHES
        and effective_branch_ids
    ):
        manager_branch_ids = set(
            BranchAssignment.objects.filter(
                shop_membership=shop_mem,
                status=AssignmentStatus.ACTIVE,
                role=BranchRole.BRANCH_MANAGER,
                branch_id__in=effective_branch_ids,
            ).values_list("branch_id", flat=True)
        )
        can_view_cost_data = set(effective_branch_ids).issubset(manager_branch_ids)
    else:
        can_view_cost_data = False

    return {
        "is_shop_wide": is_shop_wide,
        "permitted_branch_ids": permitted_branch_ids,
        "effective_branch_ids": effective_branch_ids,
        "selected_branch": selected_branch,
        "can_view_cost_data": can_view_cost_data,
    }
