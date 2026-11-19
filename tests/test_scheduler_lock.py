# SPDX-License-Identifier: AGPL-3.0-or-later
import io
from importlib import import_module
from unittest import mock

import psycopg
from crontask import utils
from django.core.management import call_command
from django.db import connection
from django.test import SimpleTestCase, override_settings
from tests.utils import PACKAGE

scheduler_lock = import_module(f"{PACKAGE}.scheduler_lock")
PostgresLock = scheduler_lock.PostgresLock


class PostgresLockTest(SimpleTestCase):
    # Creates the test database these locks connect to.
    databases = {"default"}

    def lock(self):
        return PostgresLock(connection.get_connection_params(), timeout=0.2)

    def test_second_lock_fails_while_the_first_is_held(self):
        with self.lock(), self.assertRaises(utils.LockError), self.lock():
            pass

    def test_lock_is_free_again_after_release(self):
        with self.lock():
            pass
        with self.lock() as lock:
            self.assertTrue(lock.extend())

    def test_extend_fails_once_the_session_is_gone(self):
        with self.lock() as lock:
            lock.connection.close()
            with self.assertRaises(utils.LockNotOwnedError):
                lock.extend()

    def test_connection_is_closed_when_locking_fails(self):
        lock = self.lock()
        failure = psycopg.OperationalError("server closed the connection")
        with mock.patch.object(PostgresLock, "_try_lock", side_effect=failure):
            with self.assertRaises(psycopg.OperationalError):
                lock.__enter__()
        self.assertTrue(lock.connection.closed)

    def test_crontask_reports_a_running_scheduler(self):
        stderr = io.StringIO()
        with self.lock(), mock.patch.object(utils, "lock", self.lock()):
            call_command("crontask", no_task_loading=True, no_heartbeat=True, stderr=stderr)
        self.assertIn("Another scheduler is already running.", stderr.getvalue())


class InstallTest(SimpleTestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(utils, "lock", utils.lock))

    def test_installs_an_advisory_lock(self):
        scheduler_lock.install()
        self.assertIsInstance(utils.lock, PostgresLock)

    @override_settings(CRONTASK={"REDIS_URL": "redis://localhost:6379/0"})
    def test_redis_lock_is_kept(self):
        before = utils.lock
        scheduler_lock.install()
        self.assertIs(utils.lock, before)


class AppConfigTest(SimpleTestCase):
    def test_ready_installs_the_advisory_lock(self):
        self.assertIsInstance(utils.lock, PostgresLock)
