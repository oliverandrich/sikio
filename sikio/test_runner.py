# SPDX-License-Identifier: AGPL-3.0-or-later
import secrets
import tempfile
from pathlib import Path
from unittest import mock

import httpx2
from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.test import runner
from django.test.utils import override_settings
from django_rich.test import RichRunner
from model_bakery import baker

from sikio.feeds import http


def suite_settings() -> override_settings:
    """Settings the whole suite runs under.

    The manifest storage fails every static lookup until `collectstatic` has run.
    A queueing task backend would leave enqueued tasks unrun.
    The runner turns DEBUG off, so SITE_URL must be an HTTPS origin.
    testserver is the host of Django's test client.
    Without a development .env, as in CI, the settings name no picture directory and redirect
    to https; the test client and the live server speak plain HTTP.
    """
    staticfiles = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
    immediate = {"BACKEND": "django.tasks.backends.immediate.ImmediateBackend"}
    return override_settings(
        STORAGES={**settings.STORAGES, "staticfiles": staticfiles},
        TASKS={**settings.TASKS, "default": immediate},
        SITE_URL="https://testserver",
        BAKER_CUSTOM_CLASS="sikio.test_runner.Baker",
        # Picture tests use directories of their own; this one only passes sikio.E003.
        PICTURE_CACHE_DIR=Path(tempfile.gettempdir()) / "sikio-test-pictures",
        SECURE_SSL_REDIRECT=False,
        # Production asks hubs; a development .env turns it off with DEBUG.
        WEBSUB=True,
        ITHIBATI={**settings.ITHIBATI, "ORIGIN": "https://testserver"},
    )


class Baker(baker.Baker):
    """Gives a new account the identifier USERNAME_FIELD names.

    Both identifier fields are nullable, and model_bakery leaves nullable fields empty.
    """

    def make(self, *args, **attrs):
        return super().make(*args, **self._identified(attrs))

    def prepare(self, *args, **attrs):
        return super().prepare(*args, **self._identified(attrs))

    def _identified(self, attrs: dict) -> dict:
        if not issubclass(self.model, AbstractBaseUser):
            return attrs
        field = self.model.USERNAME_FIELD
        if field in attrs:
            return attrs
        name = secrets.token_hex(8)
        return {field: f"{name}@example.org" if field == "email" else name, **attrs}


def _unanswered(request):
    raise AssertionError(f"No feed_server stub answers {request.method} {request.url}")


def _use_suite_settings(*args):
    suite_settings().enable()
    # No test reaches the network. tests.utils.feed_server answers a test's requests instead.
    client = httpx2.Client(transport=httpx2.MockTransport(_unanswered))
    mock.patch.object(http, "client", lambda: client).start()


class ParallelTestSuite(runner.ParallelTestSuite):
    # Spawned workers import the settings afresh, so each one repeats the override.
    process_setup = _use_suite_settings


class TestRunner(RichRunner):
    parallel_test_suite = ParallelTestSuite

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        _use_suite_settings()
