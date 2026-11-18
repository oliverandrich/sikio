# SPDX-License-Identifier: AGPL-3.0-or-later
from unittest import mock

from django.db import OperationalError
from django.test import TestCase, override_settings

# A container health check connects to the loopback, which is not a public host name.
LOOPBACK = {"host": "127.0.0.1:8000"}


@override_settings(ALLOWED_HOSTS=["sikio.example"])
class LivenessTest(TestCase):
    def test_answers_ok(self):
        response = self.client.get("/health", headers=LOOPBACK)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_is_never_cached(self):
        response = self.client.get("/health", headers=LOOPBACK)
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_reads_neither_database_nor_session(self):
        with self.assertNumQueries(0):
            response = self.client.get("/health", headers=LOOPBACK)
        self.assertNotIn("Vary", response)
        self.assertEqual(response.cookies, {})


@override_settings(ALLOWED_HOSTS=["sikio.example"])
class ReadinessTest(TestCase):
    def test_answers_ok_when_database_and_cache_work(self):
        response = self.client.get("/health/ready", headers=LOOPBACK)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"status": "ok", "checks": {"database": "ok", "cache": "ok"}}
        )
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_answers_503_when_the_database_fails(self):
        with mock.patch("sikio.health.connection.cursor", side_effect=OperationalError):
            response = self.client.get("/health/ready", headers=LOOPBACK)
        self.assertEqual(response.status_code, 503)
        # The default cache is a DatabaseCache, so it fails with the database.
        self.assertEqual(response.json()["status"], "error")
        self.assertEqual(response.json()["checks"]["database"], "error")

    def test_answers_503_when_the_cache_fails(self):
        with mock.patch("sikio.health.cache.set", side_effect=OperationalError):
            response = self.client.get("/health/ready", headers=LOOPBACK)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["cache"], "error")

    def test_answers_503_when_the_cache_keeps_nothing(self):
        with mock.patch("sikio.health.cache.get", return_value=None):
            response = self.client.get("/health/ready", headers=LOOPBACK)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["checks"]["cache"], "error")


class OtherPathsTest(TestCase):
    def test_leaves_other_paths_to_the_rest_of_the_stack(self):
        response = self.client.get("/health/other")
        self.assertEqual(response.status_code, 404)
