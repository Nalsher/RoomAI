from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase
from django.urls import reverse


class HealthTests(TestCase):
    def test_anonymous_readiness(self) -> None:
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_read_only(self) -> None:
        self.assertEqual(self.client.post(reverse("health")).status_code, 405)

    def test_database_failure_hides_details(self) -> None:
        with patch("config.urls.connection.cursor", side_effect=OperationalError("private")):
            response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unavailable"})
