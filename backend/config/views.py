import logging
from django.core.cache import cache
from django.db import connection
from django.db.utils import OperationalError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)


class HealthCheckView(APIView):
    """
    Health check endpoint returning application and database connectivity status
    (and cache status when ?check_cache=1 is passed).
    Does not expose database credentials, internal errors, or sensitive infrastructure details.
    """
    authentication_classes = []
    permission_classes = []

    def get(self, request, *args, **kwargs):
        db_healthy = False
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                row = cursor.fetchone()
                if row and row[0] == 1:
                    db_healthy = True
        except (OperationalError, Exception) as exc:
            logger.warning(f"Health check database connectivity check failed: {type(exc).__name__}")
            db_healthy = False

        components = {
            "application": "healthy",
            "database": "connected" if db_healthy else "disconnected",
        }
        cache_healthy = True
        if request.query_params.get("check_cache") in ("1", "true", "yes"):
            try:
                cache.set("retailone:health:probe", "ok", timeout=5)
                cache_healthy = cache.get("retailone:health:probe") == "ok"
            except Exception as exc:
                logger.warning(f"Health check cache check failed: {type(exc).__name__}")
                cache_healthy = False
            components["cache"] = "connected" if cache_healthy else "disconnected"

        overall_healthy = db_healthy and cache_healthy
        payload = {
            "status": "healthy" if overall_healthy else "unhealthy",
            "components": components,
        }

        response_status = status.HTTP_200_OK if overall_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        return Response(payload, status=response_status)
