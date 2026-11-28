from django.conf import settings
from django.contrib.auth import get_user_model
from django.middleware.csrf import get_token, rotate_token
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView
from .cookies import clear_refresh_cookie, enforce_csrf, set_refresh_cookie
from .serializers import (
    UserRegisterSerializer,
    UserLoginSerializer,
    UserDetailSerializer,
    UserProfileUpdateSerializer,
    PasswordChangeSerializer,
    LogoutSerializer,
)

User = get_user_model()


class CsrfTokenView(APIView):
    """
    Public endpoint ensuring a CSRF cookie is set and returning the token for allowed origins.
    GET /api/v1/auth/csrf/
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        csrf_token = get_token(request._request)
        return Response({"csrf_token": csrf_token}, status=status.HTTP_200_OK)


class RegisterView(APIView):
    """
    Public registration endpoint.
    POST /api/v1/auth/register/
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = UserRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(
            {
                "message": "User registered successfully.",
                "user": UserDetailSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    """
    Public login endpoint returning an access token in JSON and storing the
    refresh token strictly in an HttpOnly cookie.
    POST /api/v1/auth/login/
    """
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = UserLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        rotate_token(request._request)
        csrf_token = get_token(request._request)

        response = Response(
            {
                "access": data['access'],
                "user": UserDetailSerializer(data['user']).data,
                "csrf_token": csrf_token,
            },
            status=status.HTTP_200_OK,
        )
        set_refresh_cookie(response, data['refresh'])
        return response


class CookieTokenRefreshView(TokenRefreshView):
    """
    CSRF-protected refresh endpoint reading the refresh token from the HttpOnly
    cookie, rotating it when configured, and returning only a new access token.
    POST /api/v1/auth/refresh/
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        enforce_csrf(request)

        raw_refresh = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
        if not raw_refresh:
            return Response(
                {
                    "detail": "Refresh token cookie was not provided.",
                    "code": "token_not_valid",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )

        serializer = self.get_serializer(data={"refresh": raw_refresh})
        try:
            serializer.is_valid(raise_exception=True)
        except (TokenError, User.DoesNotExist, AuthenticationFailed):
            response = Response(
                {
                    "detail": "Token is invalid or expired.",
                    "code": "token_not_valid",
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )
            clear_refresh_cookie(response)
            return response

        validated = serializer.validated_data
        response = Response(
            {"access": validated["access"]},
            status=status.HTTP_200_OK,
        )
        if validated.get("refresh"):
            set_refresh_cookie(response, validated["refresh"])
        return response


class CurrentUserView(APIView):
    """
    Protected endpoint returning profile and active organization memberships of current user.
    GET /api/v1/auth/me/
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        serializer = UserDetailSerializer(request.user)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = UserProfileUpdateSerializer(
            request.user,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(UserDetailSerializer(request.user).data, status=status.HTTP_200_OK)


class PasswordChangeView(APIView):
    """
    Protected endpoint allowing authenticated users to change their password.
    POST /api/v1/auth/password/change/
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        request.user.set_password(serializer.validated_data['new_password'])
        request.user.save(update_fields=['password'])

        raw_refresh = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
        if raw_refresh:
            try:
                token = RefreshToken(raw_refresh)
                if str(token.get('user_id', '')) == str(request.user.id):
                    token.blacklist()
            except TokenError:
                pass

        response = Response({"message": "Password changed successfully."}, status=status.HTTP_200_OK)
        if raw_refresh:
            clear_refresh_cookie(response)
        return response


class LogoutView(APIView):
    """
    Protected, CSRF-validated logout endpoint blacklisting the HttpOnly refresh
    token cookie and clearing it from the client.
    POST /api/v1/auth/logout/
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        enforce_csrf(request)

        raw_refresh = request.COOKIES.get(settings.AUTH_REFRESH_COOKIE_NAME)
        payload = {"refresh": raw_refresh} if raw_refresh is not None else {}
        serializer = LogoutSerializer(data=payload, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()

        response = Response({"message": "Successfully logged out."}, status=status.HTTP_200_OK)
        clear_refresh_cookie(response)
        return response
