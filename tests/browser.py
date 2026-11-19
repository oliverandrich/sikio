# SPDX-License-Identifier: AGPL-3.0-or-later
"""The base of the browser tests, which run in Chromium with `mise run test-browser`."""

import os
from typing import Any, ClassVar

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from playwright.sync_api import sync_playwright


@tag("browser")
class BrowserTestCase(StaticLiveServerTestCase):
    """One Chromium page per test; an uncaught page error fails the test."""

    # Passed to Playwright's new_context(), such as a time zone.
    context_options: ClassVar[dict[str, Any]] = {}

    @classmethod
    def setUpClass(cls):
        # Playwright's sync API runs an event loop, which Django would take for async code.
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()
        del os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]

    def setUp(self):
        self.context = self.browser.new_context(**self.context_options)
        self.page = self.context.new_page()
        self.page.set_default_timeout(10_000)
        self.page_errors = []
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.page_errors, [])

    def url(self, path: str) -> str:
        return f"{self.live_server_url}{path}"
