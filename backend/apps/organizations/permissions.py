from rest_framework import permissions
from .models import OrganizationMembership, OrganizationRole, MembershipStatus


def get_active_membership(user, organization_id):
    """
    Server-side database verification of active organization membership.
    Never trusts client headers or claims alone.
    """
    if not user or not user.is_authenticated:
        return None

    return OrganizationMembership.objects.filter(
        organization_id=organization_id,
        user=user,
        status=MembershipStatus.ACTIVE,
        organization__is_active=True,
    ).select_related('organization').first()


def _resolve_authorized_org_id(request, view):
    path_org_id = view.kwargs.get('organization_id') or view.kwargs.get('pk')
    header_org_id = request.headers.get('X-Organization-ID')
    if path_org_id and header_org_id and str(path_org_id).strip().lower() != str(header_org_id).strip().lower():
        return None
    return path_org_id or header_org_id


class IsOrganizationMember(permissions.BasePermission):
    """
    Permission allowing access only to active members of the organization.
    """
    def has_permission(self, request, view):
        org_id = _resolve_authorized_org_id(request, view)
        if not org_id:
            return False

        membership = get_active_membership(request.user, org_id)
        if not membership:
            return False

        request.organization = membership.organization
        request.membership = membership
        return True


class IsOrganizationAdmin(permissions.BasePermission):
    """
    Permission allowing access to Organization Owners and Admins.
    """
    def has_permission(self, request, view):
        org_id = _resolve_authorized_org_id(request, view)
        if not org_id:
            return False

        membership = get_active_membership(request.user, org_id)
        if not membership:
            return False

        request.organization = membership.organization
        request.membership = membership
        return membership.role in [OrganizationRole.OWNER, OrganizationRole.ADMIN]


class IsOrganizationOwner(permissions.BasePermission):
    """
    Permission allowing access only to Organization Owners.
    """
    def has_permission(self, request, view):
        org_id = _resolve_authorized_org_id(request, view)
        if not org_id:
            return False

        membership = get_active_membership(request.user, org_id)
        if not membership:
            return False

        request.organization = membership.organization
        request.membership = membership
        return membership.role == OrganizationRole.OWNER
