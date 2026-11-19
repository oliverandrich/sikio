# SPDX-License-Identifier: AGPL-3.0-or-later
from django.core.files.storage import FileSystemStorage, default_storage
from django.test import SimpleTestCase

from sikio.checks import check_site_url
from tests.utils import PACKAGE, evaluate_settings


class StoragesTest(SimpleTestCase):
    def test_default_storage_is_configured(self):
        # Setting STORAGES replaces Django's defaults, so "default" must be listed explicitly.
        self.assertIsInstance(default_storage, FileSystemStorage)


class DatabaseSettingTest(SimpleTestCase):
    def test_local_postgresql_by_default(self):
        database = evaluate_settings()["DATABASES"]["default"]
        self.assertEqual(database["ENGINE"], "django.db.backends.postgresql")
        self.assertEqual(database["NAME"], PACKAGE)

    def test_database_url_selects_the_database(self):
        url = "postgres://app:secret@db.example.com:5433/shop"
        database = evaluate_settings(DATABASE_URL=url)["DATABASES"]["default"]
        self.assertEqual(
            (database["HOST"], database["PORT"], database["NAME"], database["USER"]),
            ("db.example.com", 5433, "shop", "app"),
        )

    def test_connection_pool_by_default(self):
        database = evaluate_settings()["DATABASES"]["default"]
        self.assertEqual(database["OPTIONS"]["pool"], {"min_size": 1, "max_size": 10})

    def test_pool_size_comes_from_the_environment(self):
        environ = {"DATABASE_POOL_MIN_SIZE": "2", "DATABASE_POOL_MAX_SIZE": "20"}
        database = evaluate_settings(**environ)["DATABASES"]["default"]
        self.assertEqual(database["OPTIONS"]["pool"], {"min_size": 2, "max_size": 20})

    def test_database_pool_turns_the_pool_off(self):
        # PgBouncer in transaction mode needs Django's pool off.
        database = evaluate_settings(DATABASE_POOL="false")["DATABASES"]["default"]
        self.assertNotIn("pool", database.get("OPTIONS", {}))


class EventsSettingTest(SimpleTestCase):
    def test_retention_defaults_to_a_day(self):
        self.assertEqual(evaluate_settings()["PG_SSE"]["RETENTION_HOURS"], 24)

    def test_retention_comes_from_the_environment(self):
        pg_sse = evaluate_settings(EVENTS_RETENTION_HOURS="72")["PG_SSE"]
        self.assertEqual(pg_sse["RETENTION_HOURS"], 72)


class TailwindSettingTest(SimpleTestCase):
    def test_daisyui_is_off(self):
        self.assertIs(evaluate_settings()["TAILWIND_CLI_USE_DAISY_UI"], False)


class SiteUrlSettingTest(SimpleTestCase):
    def test_debug_defaults_to_the_local_server(self):
        self.assertEqual(evaluate_settings(DEBUG="true")["SITE_URL"], "http://localhost:8000")

    def test_comes_from_the_environment_without_a_trailing_slash(self):
        site_url = evaluate_settings(DEBUG="false", SITE_URL="https://sikio.example/")["SITE_URL"]
        self.assertEqual(site_url, "https://sikio.example")


class SiteUrlCheckTest(SimpleTestCase):
    def errors(self, site_url, *, debug=False):
        with self.settings(SITE_URL=site_url, DEBUG=debug):
            return [error.id for error in check_site_url(None)]

    def test_an_https_origin_passes(self):
        self.assertEqual(self.errors("https://sikio.example"), [])

    def test_is_required_outside_debug(self):
        # WebAuthn binds every passkey to this origin, so a guess would lock accounts out.
        self.assertEqual(self.errors(""), ["sikio.E001"])

    def test_must_be_https_outside_debug(self):
        self.assertEqual(self.errors("http://sikio.example"), ["sikio.E001"])

    def test_must_be_an_origin_without_a_path(self):
        self.assertEqual(self.errors("https://sikio.example/app"), ["sikio.E001"])

    def test_debug_accepts_plain_http(self):
        self.assertEqual(self.errors("http://localhost:8000", debug=True), [])
