# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run db_worker and the periodic task scheduler in one process.

The scheduler runs as a thread next to db_worker and enqueues due schedules.
With another task backend, db_worker cannot run, so django-periodic-tasks' run_scheduler runs.
`mise run debugserver` runs this next to `manage.py serve`.
"""

import os
import threading
from importlib import import_module

import djclick as click
from django.conf import settings
from django.core.management import call_command
from django.tasks import DEFAULT_TASK_BACKEND_ALIAS, task_backends
from django_periodic_tasks.conf import get_scheduler_class
from django_tasks_db import DatabaseBackend

base = import_module("..base", __package__)

# django.utils.autoreload.DJANGO_AUTORELOAD_ENV, which django-types does not declare.
# The reloader sets it to "true" in the child process.
DJANGO_AUTORELOAD_ENV = "RUN_MAIN"


@base.command()
def main():
    backend = task_backends[DEFAULT_TASK_BACKEND_ALIAS]
    if not isinstance(backend, DatabaseBackend):
        click.echo(f"No worker: the default task backend is {type(backend).__name__}.")
        call_command("run_scheduler")
        return
    # db_worker's own default. The reloading process only watches files and runs this
    # command again in a child process, which runs the tasks and the scheduler.
    reload = settings.DEBUG
    if reload and os.environ.get(DJANGO_AUTORELOAD_ENV) != "true":
        call_command("db_worker", reload=reload)
        return
    # 15 seconds is django-periodic-tasks' own default.
    interval = getattr(settings, "PERIODIC_TASKS_SCHEDULER_INTERVAL", 15)
    scheduler = get_scheduler_class()(interval=interval)
    # A thread of our own: the scheduler protocol has no join().
    thread = threading.Thread(target=scheduler.run, name="periodic-task-scheduler", daemon=True)
    thread.start()
    try:
        call_command("db_worker", reload=reload)
    finally:
        scheduler.stop()
        # Lets a running tick finish.
        thread.join()
