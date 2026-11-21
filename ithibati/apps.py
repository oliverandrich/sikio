# SPDX-License-Identifier: AGPL-3.0-or-later
from django.apps import AppConfig
from django.core import checks
from django.contrib.admin import apps as admin_apps


class IthibatiConfig(AppConfig):
    default = True
    name = "ithibati"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from ithibati.checks import check_mail  # noqa: PLC0415

        checks.register(check_mail)


class AdminConfig(admin_apps.AdminConfig):
    """Lists in INSTALLED_APPS in place of django.contrib.admin, so admin.site is ithibati's."""

    # Inherited True would make it a second default config of the ithibati package.
    default = False
    default_site = "ithibati.admin.AdminSite"
