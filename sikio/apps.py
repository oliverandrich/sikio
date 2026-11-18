# SPDX-License-Identifier: AGPL-3.0-or-later
from importlib import import_module

from django.apps import AppConfig
from django.core import checks
from django.db.models.signals import post_migrate


class ProjectConfig(AppConfig):
    name = "sikio"

    def ready(self) -> None:
        import_module(f"{self.name}.scheduler_lock").install()
        checks.register(import_module(f"{self.name}.checks").check_site_url)
        log_config = import_module(f"{self.name}.log_config")
        log_config.configure()
        log_config.connect()
        cache = import_module(f"{self.name}.cache")
        post_migrate.connect(cache.create_cache_tables, sender=self)
