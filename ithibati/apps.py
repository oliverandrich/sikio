# SPDX-License-Identifier: AGPL-3.0-or-later
from django.apps import AppConfig
from django.contrib.admin import apps as admin_apps


class IthibatiConfig(AppConfig):
    default = True
    name = "ithibati"
    default_auto_field = "django.db.models.BigAutoField"


class AdminConfig(admin_apps.AdminConfig):
    """Lists in INSTALLED_APPS in place of django.contrib.admin, so admin.site is ithibati's."""

    # Inherited True would make it a second default config of the ithibati package.
    default = False
    default_site = "ithibati.admin.AdminSite"
