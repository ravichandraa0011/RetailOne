from django.urls import path
from .views import (
    CsrfTokenView,
    RegisterView,
    LoginView,
    CookieTokenRefreshView,
    CurrentUserView,
    PasswordChangeView,
    LogoutView,
)

urlpatterns = [
    path('csrf/', CsrfTokenView.as_view(), name='auth-csrf'),
    path('register/', RegisterView.as_view(), name='auth-register'),
    path('login/', LoginView.as_view(), name='auth-login'),
    path('refresh/', CookieTokenRefreshView.as_view(), name='auth-refresh'),
    path('me/', CurrentUserView.as_view(), name='auth-me'),
    path('password/change/', PasswordChangeView.as_view(), name='auth-password-change'),
    path('logout/', LogoutView.as_view(), name='auth-logout'),
]
