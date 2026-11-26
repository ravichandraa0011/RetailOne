from .base import *

DEBUG = True

REST_FRAMEWORK['DEFAULT_RENDERER_CLASSES'] = [
    'rest_framework.renderers.JSONRenderer',
    'rest_framework.renderers.BrowsableAPIRenderer',
]

ALLOWED_HOSTS = ['*']

# Local HTTP development serves React on http://localhost:5173 cleanly with explicit CORS origins
AUTH_REFRESH_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
