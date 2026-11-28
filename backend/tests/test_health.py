from unittest.mock import patch
from django.test import TestCase
from django.urls import reverse
from django.db.utils import OperationalError
from rest_framework import status


class HealthCheckTests(TestCase):
    """
    Automated verification of the GET /api/health/ endpoint.
    Verifies HTTP 200 on healthy database, and HTTP 503 on database disruption,
    guaranteeing no internal secrets, credentials or stack traces are leaked.
    """

    def setUp(self):
        self.health_url = reverse('health-check')

    def test_health_check_healthy(self):
        """Verify health check returns HTTP 200 with expected JSON when database is reachable."""
        response = self.client.get(self.health_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.json(),
            {
                "status": "healthy",
                "components": {
                    "application": "healthy",
                    "database": "connected",
                },
            },
        )

    def test_health_check_database_unavailable(self):
        """
        Verify health check handles database unavailability gracefully:
        Returns HTTP 503 without leaking credentials, internal tracebacks or system paths.
        """
        with patch('django.db.connection.cursor', side_effect=OperationalError("Connection refused")):
            response = self.client.get(self.health_url)
            self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            data = response.json()
            self.assertEqual(data["status"], "unhealthy")
            self.assertEqual(data["components"]["application"], "healthy")
            self.assertEqual(data["components"]["database"], "disconnected")

            # Guarantee no sensitive details or tracebacks are exposed in response
            response_content = str(response.content)
            self.assertNotIn("Connection refused", response_content)
            self.assertNotIn("password", response_content.lower())
            self.assertNotIn("retailone_user", response_content)
            self.assertNotIn("retailone_db", response_content)

    def test_health_check_with_optional_cache_probe(self):
        """Verify optional ?check_cache=1 query parameter adds cache status without altering default response."""
        response = self.client.get(f"{self.health_url}?check_cache=1")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["status"], "healthy")
        self.assertEqual(data["components"]["database"], "connected")
        self.assertEqual(data["components"]["cache"], "connected")
