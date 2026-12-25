# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sikio's admin site: its name, and its models grouped by task. sikio.apps.AdminConfig loads it."""

from django.utils.translation import gettext_lazy as _

from ithibati import admin

# Each group with its models, in the order the start page and the sidebar show them.
GROUPS = (
    (_("Accounts"), ("sikio.User",)),
    (_("Sources"), ("sikio.Feed", "sikio.Entry", "sikio.BlockedEntry", "sikio.Platforms")),
    (_("Libraries"), ("sikio.Subscription", "sikio.Tag", "sikio.PlaybackState")),
    (
        _("System"),
        (
            "django_periodic_tasks.ScheduledTask",
            "django_periodic_tasks.TaskExecution",
            "django_tasks_database.DBTaskResult",
        ),
    ),
)
# The packages of these models bring no German names.
NAMES = {
    "django_periodic_tasks.ScheduledTask": _("Scheduled tasks"),
    "django_periodic_tasks.TaskExecution": _("Task executions"),
    "django_tasks_database.DBTaskResult": _("Task results"),
}


class AdminSite(admin.AdminSite):
    site_header = site_title = _("Sikio administration")

    def get_app_list(self, request, app_label=None) -> list[dict]:
        """The models in GROUPS; a model no group names comes last, under More."""

        apps = super().get_app_list(request, app_label)
        if app_label is not None:
            return apps

        models = {model["model"]._meta.label: model for app in apps for model in app["models"]}
        for label, name in NAMES.items():
            if label in models:
                models[label]["name"] = name

        groups = [
            (name, [models.pop(label) for label in labels if label in models])
            for name, labels in GROUPS
        ]
        groups.append((_("More"), list(models.values())))

        # The keys app_list.html reads; app_label only builds the ids of the rows.
        return [
            {"name": name, "app_label": f"group-{number}", "models": members}
            for number, (name, members) in enumerate(groups, 1)
            if members
        ]
