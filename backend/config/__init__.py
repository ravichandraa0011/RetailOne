try:
    from .celery import app as celery_app
    __all__ = ('celery_app',)
except ImportError:
    # Celery not installed in local environment yet; deferred to Celery activation phase
    pass
