import importlib.util
import os
from django.core.exceptions import ImproperlyConfigured
from .base import *

DEBUG = False

# Enforce required production secret key, hosts, and database credentials
if not SECRET_KEY or SECRET_KEY in ('insecure-dev-key-change-in-production', 'replace_with_a_secure_random_key_in_production'):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set to a secure, unique key in production.")

if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be at least 50 characters long in production.")

if not ALLOWED_HOSTS or ALLOWED_HOSTS == ['*']:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must be explicitly defined for production.")

if not DATABASES['default'].get('PASSWORD'):
    raise ImproperlyConfigured("POSTGRES_PASSWORD must be configured for production deployments.")

# Reverse-Proxy & Static File Serving (WhiteNoise when installed in production image)
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
SECURE_REDIRECT_EXEMPT = [r'^api/health/$']

if importlib.util.find_spec('whitenoise') is not None:
    MIDDLEWARE = [
        MIDDLEWARE[0],
        'whitenoise.middleware.WhiteNoiseMiddleware',
        *MIDDLEWARE[1:],
    ]
    STORAGES = {
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
    }

# Security Headers and Cookie Hardening
SECURE_BROWSER_XSS_FILTER = True
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
AUTH_REFRESH_COOKIE_SECURE = True
SECURE_SSL_REDIRECT = os.getenv('SECURE_SSL_REDIRECT', 'True').lower() in ('true', '1', 't')
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
