import logging
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from django.db import connection
from django.db.utils import OperationalError

logger = logging.getLogger(__name__)


class HealthCheckView(APIView):
    """
    Health check endpoint returning application and database connectivity status.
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

        payload = {
            "status": "healthy" if db_healthy else "unhealthy",
            "components": {
                "application": "healthy",
                "database": "connected" if db_healthy else "disconnected",
            }
        }

        response_status = status.HTTP_200_OK if db_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
        return Response(payload, status=response_status)
