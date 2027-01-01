# SPDX-License-Identifier: AGPL-3.0-or-later
"""Database cache tables, created before migrations run and made UNLOGGED."""

from django.core.cache import caches
from django.core.cache.backends.db import BaseDatabaseCache
from django.core.management import call_command
from django.db import connections, router


def create_cache_tables(using: str, **kwargs: object) -> None:
    """A pre_migrate receiver: data migrations may read or write the cache."""

    call_command("createcachetable", database=using, verbosity=0)
    connection = connections[using]

    # The same selection createcachetable makes: subclasses of DatabaseCache, router included.
    tables = [
        cache._table  # ty: ignore[missing-attribute]
        for cache in caches.all()
        if isinstance(cache, BaseDatabaseCache)
        and router.allow_migrate_model(using, cache.cache_model_class)
    ]
    with connection.cursor() as cursor:
        for table in tables:
            # to_regclass resolves the name as the cache backend's quoted identifier does.
            name = connection.ops.quote_name(table)
            cursor.execute(
                "SELECT relpersistence FROM pg_class WHERE oid = to_regclass(%s)", [name]
            )
            row = cursor.fetchone()

            # A cache holds nothing that must survive a crash. UNLOGGED skips the WAL on writes.
            # Standbys hold no UNLOGGED data, so a read replica cannot serve the cache.
            if row and row[0] != "u":
                cursor.execute(f"ALTER TABLE {name} SET UNLOGGED")
