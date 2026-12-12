# SPDX-License-Identifier: AGPL-3.0-or-later
from importlib import import_module

from django.apps.registry import Apps
from django.core.management import call_command
from django.test import TestCase, override_settings
from django_periodic_tasks.models import ScheduledTask

from tests.utils import PACKAGE

schedules = import_module(f"{PACKAGE}.schedules")
project_tasks = import_module(f"{PACKAGE}.tasks")


class NoMigrations:
    """A database router that allows no migrations."""

    def allow_migrate(self, db: str, app_label: str, **hints: object) -> bool:
        return False


class DefaultSchedulesTest(TestCase):
    """migrate creates the default schedules. The test database is migrated, so they exist here."""

    def schedule(self, task) -> ScheduledTask:
        return ScheduledTask.objects.get(task_path=task.module_path)

    def cron(self, task) -> str:
        return self.schedule(task).cron_expression

    def test_each_task_runs_on_its_schedule(self):
        expected = {
            project_tasks.prune_task_results: "0 3 * * *",
            project_tasks.fail_stale_tasks: "*/15 * * * *",
            project_tasks.prune_stream_events: "17 * * * *",
            project_tasks.prune_extension_grants: "29 * * * *",
            project_tasks.prune_account_links: "41 * * * *",
            project_tasks.sync_hub: "23 * * * *",
            project_tasks.prune_pictures: "17 3 * * *",
            # FEED_POLL_MINUTES may not be shorter; see sikio.E002.
            project_tasks.claim_due_feeds: "*/5 * * * *",
        }
        for task, cron_expression in expected.items():
            with self.subTest(task=task.name):
                self.assertEqual(self.cron(task), cron_expression)

    def test_each_schedule_is_due_next(self):
        # The scheduler enqueues only rows with a next_run_at.
        self.assertFalse(ScheduledTask.objects.filter(next_run_at__isnull=True).exists())

    def test_the_admin_may_edit_them(self):
        # The admin makes code-defined schedules read-only.
        sources = set(ScheduledTask.objects.values_list("source", flat=True))
        self.assertEqual(sources, {ScheduledTask.Source.DATABASE})

    @override_settings(TIME_ZONE="Europe/Berlin")
    def test_a_new_schedule_takes_the_time_zone_setting(self):
        ScheduledTask.objects.all().delete()
        schedules.create_default_schedules(using="default")
        timezones = set(ScheduledTask.objects.values_list("timezone", flat=True))
        self.assertEqual(timezones, {"Europe/Berlin"})

    def test_migrate_keeps_an_edited_schedule(self):
        schedule = self.schedule(project_tasks.prune_task_results)
        schedule.cron_expression = "30 4 * * *"
        schedule.enabled = False
        schedule.save()
        call_command("migrate", verbosity=0)
        schedule.refresh_from_db()
        self.assertEqual(schedule.cron_expression, "30 4 * * *")
        self.assertFalse(schedule.enabled)

    def test_skips_a_database_without_the_schedule_table(self):
        # `migrate django_periodic_tasks zero` leaves no ScheduledTask in post_migrate's apps.
        ScheduledTask.objects.all().delete()
        schedules.create_default_schedules(using="default", apps=Apps())
        self.assertFalse(ScheduledTask.objects.exists())

    def test_skips_a_task_whose_name_another_schedule_holds(self):
        # The name is unique; an insert would fail and stop migrate.
        self.schedule(project_tasks.sync_hub).delete()
        other = self.schedule(project_tasks.prune_pictures)
        other.name = project_tasks.sync_hub.module_path
        other.save()
        schedules.create_default_schedules(using="default")
        self.assertFalse(
            ScheduledTask.objects.filter(task_path=project_tasks.sync_hub.module_path).exists()
        )

    @override_settings(DATABASE_ROUTERS=[f"{__name__}.NoMigrations"])
    def test_skips_a_database_the_router_excludes(self):
        ScheduledTask.objects.all().delete()
        schedules.create_default_schedules(using="default")
        self.assertFalse(ScheduledTask.objects.exists())

    def test_migrate_restores_a_deleted_schedule(self):
        self.schedule(project_tasks.fail_stale_tasks).delete()
        call_command("migrate", verbosity=0)
        self.assertEqual(self.cron(project_tasks.fail_stale_tasks), "*/15 * * * *")
