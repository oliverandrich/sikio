# SPDX-License-Identifier: AGPL-3.0-or-later
from importlib import import_module

from django.apps import AppConfig
from django.core import checks
from django.db.models.signals import post_migrate, pre_migrate

from ithibati import apps as ithibati_apps


class ProjectConfig(AppConfig):
    # The package this module lives in, whatever the project is called.
    name = __name__.rpartition(".")[0]

    def ready(self) -> None:
        project_checks = import_module(f"{self.name}.checks")
        checks.register(project_checks.check_site_url)
        checks.register(project_checks.check_feed_settings)
        checks.register(project_checks.check_source_url)
        checks.register(project_checks.check_peertube_search_url)
        checks.register(project_checks.check_mediathek_url)
        checks.register(project_checks.check_account_identity)
        checks.register(project_checks.check_secret_key)
        # A deploy check: the worker serves no HTTP and needs no host names.
        checks.register(project_checks.check_allowed_hosts, deploy=True)
        log_config = import_module(f"{self.name}.log_config")
        # Here, not in settings: evaluating the settings again would replace the processor list
        # that cached loggers hold.
        log_config.configure()
        log_config.connect()
        import_module(f"{self.name}.receivers").connect()
        cache = import_module(f"{self.name}.cache")
        pre_migrate.connect(cache.create_cache_tables, sender=self)
        schedules = import_module(f"{self.name}.schedules")
        post_migrate.connect(schedules.create_default_schedules, sender=self)


class AdminConfig(ithibati_apps.AdminConfig):
    """Lists in INSTALLED_APPS in place of django.contrib.admin, so admin.site is Sikio's."""

    default_site = "sikio.admin_site.AdminSite"
