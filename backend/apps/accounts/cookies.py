from django.conf import settings
from rest_framework import exceptions
from rest_framework.authentication import CSRFCheck


def get_refresh_cookie_max_age() -> int:
    """Return refresh-token cookie lifetime in seconds aligned with SimpleJWT."""
    lifetime = settings.SIMPLE_JWT['REFRESH_TOKEN_LIFETIME']
    return max(0, int(lifetime.total_seconds()))


def set_refresh_cookie(response, refresh_token: str) -> None:
    """Attach the JWT refresh token as a strictly scoped HttpOnly cookie."""
    response.set_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=get_refresh_cookie_max_age(),
        path=settings.AUTH_REFRESH_COOKIE_PATH,
        domain=settings.AUTH_REFRESH_COOKIE_DOMAIN,
        secure=settings.AUTH_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def clear_refresh_cookie(response) -> None:
    """Expire the HttpOnly refresh cookie using the exact attributes it was set with."""
    response.set_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        value='',
        max_age=0,
        expires='Thu, 01 Jan 1970 00:00:00 GMT',
        path=settings.AUTH_REFRESH_COOKIE_PATH,
        domain=settings.AUTH_REFRESH_COOKIE_DOMAIN,
        secure=settings.AUTH_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.AUTH_REFRESH_COOKIE_SAMESITE,
    )


def enforce_csrf(request) -> None:
    """Validate Django CSRF origin and token rules for cookie-authenticated DRF views."""
    check = CSRFCheck(lambda req: None)
    check.process_request(request)
    reason = check.process_view(request, None, (), {})
    if reason:
        raise exceptions.PermissionDenied(f'CSRF Failed: {reason}')
