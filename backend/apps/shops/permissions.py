from django.http import Http404
from rest_framework import permissions

from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from .models import (
    AssignmentStatus,
    BRANCH_ROLE_LEVEL,
    Branch,
    BranchAccessScope,
    BranchAssignment,
    BranchRole,
    SHOP_ROLE_LEVEL,
    Shop,
    ShopMembership,
    ShopRole,
    ShopStatus,
)


def _check_tampered_headers(request, shop):
    """Reject requests whose optional context headers contradict the resolved shop/organization."""
    org_header = request.headers.get("X-Organization-ID")
    if org_header and str(org_header) != str(shop.organization_id):
        return False
    shop_header = request.headers.get("X-Shop-ID")
    if shop_header and str(shop_header) != str(shop.id):
        return False
    return True


def resolve_shop_access(request, shop):
    """
    Read-only server-side resolution of OrganizationMembership and ShopMembership.
    Zero locks acquired here (safe before entering services.py transactions).
    """
    user = request.user
    if not user or not user.is_authenticated or not user.is_active:
        return None, None

    if not _check_tampered_headers(request, shop):
        return None, None

    org_mem = (
        OrganizationMembership.objects.filter(
            organization_id=shop.organization_id,
            user=user,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        .select_related("organization")
        .first()
    )
    if not org_mem:
        return None, None

    shop_mem = ShopMembership.objects.filter(
        shop=shop,
        organization_membership=org_mem,
        status=AssignmentStatus.ACTIVE,
    ).first()

    request.organization = org_mem.organization
    request.org_membership = org_mem
    request.shop = shop
    request.shop_membership = shop_mem
    return org_mem, shop_mem


def get_effective_branch_role(org_mem, shop_mem, branch):
    """
    Returns effective branch permission tier respecting:
    BranchRole NEVER grants permissions exceeding ShopMembership ceiling.
    """
    if org_mem.role == OrganizationRole.OWNER:
        return BranchRole.BRANCH_MANAGER, True
    if org_mem.role == OrganizationRole.ADMIN:
        return BranchRole.BRANCH_MANAGER, True

    if not shop_mem or shop_mem.status != AssignmentStatus.ACTIVE:
        return None, False

    if shop_mem.role == ShopRole.SHOP_OWNER or (
        shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES
    ):
        return BranchRole.BRANCH_MANAGER, True

    if shop_mem.scope == BranchAccessScope.ALL_BRANCHES:
        capped = BranchRole.BRANCH_STAFF if shop_mem.role == ShopRole.SHOP_STAFF else BranchRole.BRANCH_VIEWER
        return capped, False

    # Scope is ASSIGNED_BRANCHES -> requires active BranchAssignment
    assignment = BranchAssignment.objects.filter(
        branch=branch,
        shop_membership=shop_mem,
        status=AssignmentStatus.ACTIVE,
    ).first()
    if not assignment:
        return None, False

    shop_level = SHOP_ROLE_LEVEL.get(shop_mem.role, 0)
    branch_level = BRANCH_ROLE_LEVEL.get(assignment.role, 0)
    effective_level = min(shop_level, branch_level)

    for role_name, lvl in BRANCH_ROLE_LEVEL.items():
        if lvl == effective_level:
            return role_name, False
    return None, False


class CanAccessShop(permissions.BasePermission):
    """
    Allows authorized tenant members to read shop details.
    Blocks non-owners from INACTIVE/SUSPENDED shops and blocks operational staff during PENDING_SETUP.
    """

    def has_permission(self, request, view):
        shop_id = view.kwargs.get("shop_id") or view.kwargs.get("pk")
        if not shop_id:
            return False

        shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
        if not shop:
            raise Http404("Shop not found.")

        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        is_org_owner_or_admin = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
        if not is_org_owner_or_admin and not shop_mem:
            return False

        if shop.status in [ShopStatus.INACTIVE, ShopStatus.SUSPENDED]:
            is_owner = org_mem.role == OrganizationRole.OWNER or (
                shop_mem and shop_mem.role == ShopRole.SHOP_OWNER
            )
            return bool(is_owner or org_mem.role == OrganizationRole.ADMIN)

        if shop.status == ShopStatus.PENDING_SETUP:
            if is_org_owner_or_admin:
                return True
            if shop_mem.role == ShopRole.SHOP_OWNER:
                return True
            return (
                shop_mem.role == ShopRole.SHOP_MANAGER
                and shop_mem.scope == BranchAccessScope.ALL_BRANCHES
            )

        return True


class CanManageShop(permissions.BasePermission):
    """
    Allows shop management writes for Org OWNER/ADMIN, SHOP_OWNER, and ALL_BRANCHES SHOP_MANAGER.
    Blocks all tenant writes when shop is SUSPENDED, and blocks operational writes when INACTIVE.
    """

    def has_permission(self, request, view):
        shop_id = view.kwargs.get("shop_id") or view.kwargs.get("pk")
        if not shop_id:
            return False

        shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
        if not shop:
            raise Http404("Shop not found.")

        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False

        if org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]:
            return True

        return bool(
            shop_mem
            and (
                shop_mem.role == ShopRole.SHOP_OWNER
                or (shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES)
            )
        )


class IsShopOrOrgOwner(permissions.BasePermission):
    """
    Allows high-privilege governance operations (activate, deactivate, reactivate, transfer ownership)
    strictly for active Organization OWNER or active SHOP_OWNER.
    Blocks tenant access when shop is SUSPENDED.
    """

    def has_permission(self, request, view):
        shop_id = view.kwargs.get("shop_id") or view.kwargs.get("pk")
        if not shop_id:
            return False

        shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
        if not shop:
            raise Http404("Shop not found.")

        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        if shop.status == ShopStatus.SUSPENDED:
            return False

        if org_mem.role == OrganizationRole.OWNER:
            return True

        return bool(shop_mem and shop_mem.role == ShopRole.SHOP_OWNER)


class CanAccessBranch(permissions.BasePermission):
    """
    Allows read access to a specific Branch scoped cleanly to Shop and BranchAssignment.
    """

    def has_permission(self, request, view):
        shop_id = view.kwargs.get("shop_id")
        branch_id = view.kwargs.get("branch_id")
        if not shop_id or not branch_id:
            return False

        shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
        if not shop:
            raise Http404("Shop not found.")

        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        is_org_owner_or_admin = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
        if not is_org_owner_or_admin and not shop_mem:
            return False

        branch = Branch.objects.filter(pk=branch_id, shop_id=shop.id).first()
        if not branch:
            raise Http404("Branch not found in this shop.")

        effective_role, _ = get_effective_branch_role(org_mem, shop_mem, branch)
        if not effective_role:
            return False

        if shop.status in [ShopStatus.INACTIVE, ShopStatus.SUSPENDED]:
            if not is_org_owner_or_admin and shop_mem.role != ShopRole.SHOP_OWNER:
                return False

        if shop.status == ShopStatus.PENDING_SETUP:
            is_shop_wide_mgr = shop_mem and (
                shop_mem.role == ShopRole.SHOP_OWNER
                or (shop_mem.role == ShopRole.SHOP_MANAGER and shop_mem.scope == BranchAccessScope.ALL_BRANCHES)
            )
            if not is_org_owner_or_admin and not is_shop_wide_mgr:
                return False

        request.branch = branch
        request.effective_branch_role = effective_role
        return True


class CanManageBranch(permissions.BasePermission):
    """
    Allows branch writes for Org OWNER/ADMIN, SHOP_OWNER, SHOP_MANAGER (ALL_BRANCHES),
    or assigned BRANCH_MANAGER (backed by SHOP_MANAGER+ ceiling).
    """

    def has_permission(self, request, view):
        shop_id = view.kwargs.get("shop_id")
        branch_id = view.kwargs.get("branch_id")
        if not shop_id or not branch_id:
            return False

        shop = Shop.objects.filter(pk=shop_id).select_related("organization").first()
        if not shop:
            raise Http404("Shop not found.")

        org_mem, shop_mem = resolve_shop_access(request, shop)
        if not org_mem:
            return False

        if shop.status in [ShopStatus.SUSPENDED, ShopStatus.INACTIVE]:
            return False

        is_org_owner_or_admin = org_mem.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]
        if not is_org_owner_or_admin and not shop_mem:
            return False

        branch = Branch.objects.filter(pk=branch_id, shop_id=shop.id).first()
        if not branch:
            raise Http404("Branch not found in this shop.")

        effective_role, _ = get_effective_branch_role(org_mem, shop_mem, branch)
        if effective_role != BranchRole.BRANCH_MANAGER:
            return False

        request.branch = branch
        request.effective_branch_role = effective_role
        return True
