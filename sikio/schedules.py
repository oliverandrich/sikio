# SPDX-License-Identifier: AGPL-3.0-or-later
"""The default schedules of the project's tasks. `migrate` creates any that are missing.

They are database schedules, so the admin may edit or disable them.
django-periodic-tasks makes code-defined schedules read-only in the admin.
A deleted schedule returns with the next `migrate`; disable it instead.
"""

from django.apps import apps as global_apps
from django.apps.registry import Apps
from django.conf import settings
from django.db import router
from django.db.models import Q
from django_periodic_tasks.cron import compute_next_run_at
from django_periodic_tasks.models import ScheduledTask

from sikio import tasks

# Each task and its cron expression, in TIME_ZONE.
DEFAULT_SCHEDULES = [
    (tasks.prune_task_results, "0 3 * * *"),
    (tasks.fail_stale_tasks, "*/15 * * * *"),
    (tasks.prune_stream_events, "17 * * * *"),
    (tasks.prune_extension_grants, "29 * * * *"),
    (tasks.prune_account_links, "41 * * * *"),
    (tasks.sync_hub, "23 * * * *"),
    (tasks.prune_pictures, "17 3 * * *"),
    # sikio.E002 refuses a FEED_POLL_MINUTES below this interval.
    (tasks.claim_due_feeds, "*/5 * * * *"),
]


def create_default_schedules(
    using: str, apps: Apps = global_apps, **_signal_kwargs: object
) -> None:
    """Create each default schedule unless its task has one. A post_migrate receiver.

    `apps` holds the migrated state, so the model matches the table. A historical model
    skips ScheduledTask.save(), so next_run_at is computed here.
    """

    if not router.allow_migrate_model(using, ScheduledTask):
        return

    # `migrate django_periodic_tasks zero` leaves no model in the migrated state.
    try:
        model = apps.get_model(ScheduledTask._meta.label)
    except LookupError:
        return

    objects = model._default_manager.using(using)
    for task, cron_expression in DEFAULT_SCHEDULES:
        task_path = task.module_path

        # Any schedule of the task counts, so a renamed or a second schedule adds no default.
        # The name is unique, and a schedule of another task may hold it.
        if objects.filter(Q(task_path=task_path) | Q(name=task_path)).exists():
            continue

        objects.create(
            name=task_path,
            task_path=task_path,
            cron_expression=cron_expression,
            timezone=settings.TIME_ZONE,
            source=ScheduledTask.Source.DATABASE,
            next_run_at=compute_next_run_at(cron_expression, settings.TIME_ZONE),
        )
