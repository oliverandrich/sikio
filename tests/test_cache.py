# SPDX-License-Identifier: AGPL-3.0-or-later
from django.core.cache import cache
from django.core.management.sql import emit_pre_migrate_signal
from django.db import connection
from django.test import SimpleTestCase, TestCase

from tests.utils import evaluate_settings


class CacheSettingTest(SimpleTestCase):
    def test_database_cache_by_default(self):
        default = evaluate_settings()["CACHES"]["default"]
        self.assertEqual(default["BACKEND"], "django.core.cache.backends.db.DatabaseCache")
        self.assertEqual(default["LOCATION"], "django_cache")
        self.assertEqual(default["OPTIONS"], {"MAX_ENTRIES": 10000})

    def test_cache_url_selects_the_cache(self):
        default = evaluate_settings(CACHE_URL="locmem://")["CACHES"]["default"]
        self.assertEqual(default["BACKEND"], "django.core.cache.backends.locmem.LocMemCache")


def _persistence() -> str | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT relpersistence FROM pg_class WHERE relname = 'django_cache'")
        row = cursor.fetchone()
    return row[0] if row else None


class CacheTableTest(TestCase):
    def test_migrate_creates_an_unlogged_table(self):
        # The test database is built by migrate.
        self.assertEqual(_persistence(), "u")

    def test_pre_migrate_creates_a_missing_table(self):
        # Data migrations may use the cache, so the table must exist before the first one runs.
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE django_cache")
        emit_pre_migrate_signal(verbosity=0, interactive=False, db="default")
        self.assertEqual(_persistence(), "u")

    def test_pre_migrate_makes_a_logged_table_unlogged(self):
        with connection.cursor() as cursor:
            cursor.execute("ALTER TABLE django_cache SET LOGGED")
        emit_pre_migrate_signal(verbosity=0, interactive=False, db="default")
        self.assertEqual(_persistence(), "u")

    def test_cache_stores_entries_in_the_table(self):
        cache.set("greeting", "hello")
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM django_cache WHERE cache_key LIKE %s", ["%greeting"])
            self.assertIsNotNone(cursor.fetchone())
        self.assertEqual(cache.get("greeting"), "hello")
