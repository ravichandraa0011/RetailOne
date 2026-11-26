from rest_framework import permissions


class IsActiveAuthenticated(permissions.BasePermission):
    """
    Requires an authenticated, active user account.
    Rejects unauthenticated requests (401) and deactivated accounts (403).
    """

    def has_permission(self, request, view):
        user = getattr(request, "user", None)
        return bool(user and user.is_authenticated and user.is_active)
