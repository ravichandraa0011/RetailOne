from rest_framework import permissions

from .models import PlatformOperator, PlatformOperatorRole


def resolve_platform_operator(user, *, request=None) -> tuple[bool, str | None]:
    """
    Server-side authorization check for platform governance.
    Completely independent of tenant organization/shop/mall memberships and client headers.
    Returns `(is_authorized, effective_role)`.

    Rules:
    - User must be authenticated and active (`user.is_active=True`).
    - If a `PlatformOperator` row exists for `user`, its `is_active` flag is authoritative
      (deactivating `PlatformOperator.is_active=False` immediately blocks access, even for superusers).
    - Active `is_superuser=True` without a deactivated `PlatformOperator` record is treated as `PLATFORM_ADMIN`.
    - `is_staff=True` alone does NOT grant platform API access without explicit `PlatformOperator` or `is_superuser`.
    """
    if not user or not getattr(user, "is_authenticated", False) or not getattr(user, "is_active", False):
        return False, None

    if request is not None and hasattr(request, "_platform_operator_resolved"):
        cached_uid, cached_res = getattr(request, "_platform_operator_resolved")
        if cached_uid == user.id:
            return cached_res

    op = PlatformOperator.objects.filter(user_id=user.id).order_by().first()
    if op is not None:
        res = (bool(op.is_active), op.role if op.is_active else None)
    elif getattr(user, "is_superuser", False):
        res = (True, PlatformOperatorRole.PLATFORM_ADMIN)
    else:
        res = (False, None)

    if request is not None:
        request._platform_operator_resolved = (user.id, res)
    return res


class IsPlatformOperator(permissions.BasePermission):
    """Allows read/compliance operations for any active authorized PlatformOperator or superuser."""

    def has_permission(self, request, view):
        allowed, role = resolve_platform_operator(request.user, request=request)
        if not allowed:
            return False
        request.platform_role = role
        return True


class IsPlatformAdmin(permissions.BasePermission):
    """Restricts tenant suspension/reinstatement mutations to active PLATFORM_ADMIN operators."""

    def has_permission(self, request, view):
        allowed, role = resolve_platform_operator(request.user, request=request)
        if not allowed or role != PlatformOperatorRole.PLATFORM_ADMIN:
            return False
        request.platform_role = role
        return True
