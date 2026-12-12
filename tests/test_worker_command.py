# SPDX-License-Identifier: AGPL-3.0-or-later
import io
import os
import tempfile
from contextlib import redirect_stdout
from importlib import import_module
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from tests.utils import PACKAGE

worker = import_module(f"{PACKAGE}.management.commands.worker")

IMMEDIATE = {"default": {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}}
DATABASE = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}


class WorkerCommandTest(SimpleTestCase):
    def setUp(self):
        base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(BASE_DIR=base_dir))
        self.calls = mock.Mock()
        self.enterContext(mock.patch.object(worker, "call_command", self.calls.call_command))
        scheduler_class = self.enterContext(mock.patch.object(worker, "get_scheduler_class"))
        scheduler_class.return_value.return_value = self.calls.scheduler

    def calls_without_the_thread(self) -> list[str]:
        # scheduler.run runs in a thread, so its position among the calls varies.
        return [str(call) for call in self.calls.mock_calls if call[0] != "scheduler.run"]

    @override_settings(TASKS=DATABASE)
    def test_runs_the_scheduler_in_a_thread_until_db_worker_ends(self):
        call_command("worker")
        self.calls.scheduler.run.assert_called_once_with()
        expected = [
            mock.call.call_command("db_worker", reload=False),
            mock.call.scheduler.stop(),
        ]
        self.assertEqual(self.calls_without_the_thread(), [str(call) for call in expected])

    @override_settings(TASKS=DATABASE)
    def test_stops_the_scheduler_when_db_worker_fails(self):
        self.calls.call_command.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            call_command("worker")
        self.calls.scheduler.stop.assert_called_once_with()

    @override_settings(TASKS=DATABASE, DEBUG=True)
    def test_the_reloading_process_runs_no_scheduler(self):
        # With DEBUG, db_worker runs this command again in a child process, which runs the tasks.
        with mock.patch.dict(os.environ):
            os.environ.pop(worker.DJANGO_AUTORELOAD_ENV, None)
            call_command("worker")
        self.calls.call_command.assert_called_once_with("db_worker", reload=True)
        self.calls.scheduler.run.assert_not_called()

    @override_settings(TASKS=DATABASE, DEBUG=True)
    def test_the_reloaded_child_runs_the_scheduler(self):
        with mock.patch.dict(os.environ, {worker.DJANGO_AUTORELOAD_ENV: "true"}):
            call_command("worker")
        self.calls.call_command.assert_called_once_with("db_worker", reload=True)
        self.calls.scheduler.run.assert_called_once_with()

    @override_settings(TASKS=IMMEDIATE)
    def test_runs_only_the_scheduler_for_other_backends(self):
        with redirect_stdout(io.StringIO()) as stdout:
            call_command("worker")
        self.calls.call_command.assert_called_once_with("run_scheduler")
        self.assertIn("No worker", stdout.getvalue())
