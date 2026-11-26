from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import permissions

from apps.organizations.models import MembershipStatus, OrganizationMembership, OrganizationRole
from .models import Mall, MallMembership, MallMembershipStatus, MallRole, MallStatus


def _check_tampered_mall_headers(request, mall):
    """Reject requests whose optional context headers contradict the resolved mall/organization."""
    if request is None:
        return True
    org_header = request.headers.get("X-Organization-ID")
    if org_header and str(org_header) != str(mall.organization_id):
        return False
    mall_header = request.headers.get("X-Mall-ID")
    if mall_header and str(mall_header) != str(mall.id):
        return False
    return True


def resolve_mall_access(request, mall):
    """
    Read-only server-side resolution of OrganizationMembership and MallMembership.
    Zero locks acquired here; never trusts JWT/client headers alone.
    """
    user = request.user
    if not user or not user.is_authenticated or not user.is_active:
        return None, None

    if not _check_tampered_mall_headers(request, mall):
        return None, None

    org_mem = (
        OrganizationMembership.objects.filter(
            organization_id=mall.organization_id,
            user=user,
            status=MembershipStatus.ACTIVE,
            organization__is_active=True,
        )
        .select_related("organization")
        .first()
    )
    if not org_mem:
        return None, None

    mall_mem = MallMembership.objects.filter(
        mall=mall,
        organization_membership=org_mem,
        status=MallMembershipStatus.ACTIVE,
    ).first()

    request.organization = org_mem.organization
    request.org_membership = org_mem
    request.mall = mall
    request.mall_membership = mall_mem
    return org_mem, mall_mem


class CanAccessMall(permissions.BasePermission):
    """
    Allows authorized mall organization members to read mall configuration, floors, units, leases, and summary.
    Blocks non-admin staff when mall is INACTIVE/SUSPENDED or PENDING_SETUP.
    """

    def has_permission(self, request, view):
        mall_id = view.kwargs.get("mall_id") or view.kwargs.get("pk")
        if not mall_id:
            return False

        mall = Mall.objects.filter(pk=mall_id).select_related("organization").first()
        if not mall:
            raise Http404("Mall not found.")

        org_mem, mall_mem = resolve_mall_access(request, mall)
        if not org_mem:
            return False

        is_org_privileged = org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN)
        if not is_org_privileged and not mall_mem:
            return False

        if mall.status in (MallStatus.INACTIVE, MallStatus.SUSPENDED):
            return bool(is_org_privileged or (mall_mem and mall_mem.role == MallRole.MALL_ADMIN))

        if mall.status == MallStatus.PENDING_SETUP:
            return bool(
                is_org_privileged
                or (mall_mem and mall_mem.role in (MallRole.MALL_ADMIN, MallRole.LEASING_MANAGER))
            )

        return True


class CanManageMall(permissions.BasePermission):
    """
    Allows Mall configuration updates and floor management strictly for active Org OWNER/ADMIN or MALL_ADMIN.
    Blocks writes on SUSPENDED malls; blocks LEASING_MANAGER, MALL_STAFF, and MALL_VIEWER.
    """

    def has_permission(self, request, view):
        mall_id = view.kwargs.get("mall_id") or view.kwargs.get("pk")
        if not mall_id:
            return False

        mall = Mall.objects.filter(pk=mall_id).select_related("organization").first()
        if not mall:
            raise Http404("Mall not found.")

        org_mem, mall_mem = resolve_mall_access(request, mall)
        if not org_mem or mall.status == MallStatus.SUSPENDED:
            return False

        if org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN):
            return True

        return bool(mall_mem and mall_mem.role == MallRole.MALL_ADMIN)


class CanManageMallLeasing(permissions.BasePermission):
    """
    Allows Mall unit and lease management for active Org OWNER/ADMIN, MALL_ADMIN, and LEASING_MANAGER
    on operational (ACTIVE or PENDING_SETUP for unit creation) malls; blocks MALL_STAFF and MALL_VIEWER.
    """

    def has_permission(self, request, view):
        mall_id = view.kwargs.get("mall_id") or view.kwargs.get("pk")
        if not mall_id:
            return False

        mall = Mall.objects.filter(pk=mall_id).select_related("organization").first()
        if not mall:
            raise Http404("Mall not found.")

        org_mem, mall_mem = resolve_mall_access(request, mall)
        if not org_mem or mall.status in (MallStatus.SUSPENDED, MallStatus.INACTIVE):
            return False

        if org_mem.role in (OrganizationRole.OWNER, OrganizationRole.ADMIN):
            return True

        return bool(mall_mem and mall_mem.role in (MallRole.MALL_ADMIN, MallRole.LEASING_MANAGER))


__all__ = [
    "_check_tampered_mall_headers",
    "resolve_mall_access",
    "CanAccessMall",
    "CanManageMall",
    "CanManageMallLeasing",
]
