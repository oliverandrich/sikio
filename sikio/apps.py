# SPDX-License-Identifier: AGPL-3.0-or-later
from django.apps import AppConfig
from django.core.checks import register
from django.db.models.signals import post_migrate, pre_migrate

from ithibati import apps as ithibati_apps


class ProjectConfig(AppConfig):
    # The package this module lives in, whatever the project is called.
    name = __name__.rpartition(".")[0]

    def ready(self) -> None:
        # Here, since the app registry is not ready when this module loads.
        from sikio import cache, checks, log_config, receivers, schedules

        register(checks.check_site_url)
        register(checks.check_feed_settings)
        register(checks.check_source_url)
        register(checks.check_peertube_search_url)
        register(checks.check_mediathek_url)
        register(checks.check_account_identity)
        register(checks.check_secret_key)
        # A deploy check: the worker serves no HTTP and needs no host names.
        register(checks.check_allowed_hosts, deploy=True)

        # Here, not in settings: evaluating the settings again would replace the processor list
        # that cached loggers hold.
        log_config.configure()
        log_config.connect()

        receivers.connect()
        pre_migrate.connect(cache.create_cache_tables, sender=self)
        post_migrate.connect(schedules.create_default_schedules, sender=self)


class AdminConfig(ithibati_apps.AdminConfig):
    """Lists in INSTALLED_APPS in place of django.contrib.admin, so admin.site is Sikio's."""

    default_site = "sikio.admin_site.AdminSite"
