# SPDX-License-Identifier: AGPL-3.0-or-later
"""The base of the browser tests, which run in Chromium with `mise run test-browser`."""

import os
import time
from typing import Any, ClassVar

from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import tag
from django.urls import reverse
from playwright.sync_api import Request, sync_playwright

from tests.asgi_server import AsgiLiveServerThread


@tag("browser")
class BrowserTestCase(StaticLiveServerTestCase):
    """One Chromium page per test; an uncaught page error fails the test.

    The live server runs the project over ASGI, as granian does in production.
    """

    server_thread_class = AsgiLiveServerThread
    static_handler = ASGIStaticFilesHandler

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
        # Requests in flight besides the event stream, which stays open; see settle().
        self.pending = set()
        self.stream = self.url(reverse("pg_sse:stream"))
        # Not window.live: an element's id names a global, which #live would answer.
        self.page.add_init_script(
            "document.addEventListener('htmx:sse:after:connection',"
            " () => (window.streaming = true))"
        )
        self.page.on("request", self._sent)
        self.page.on("requestfinished", self._ended)
        self.page.on("requestfailed", self._ended)

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.page_errors, [])

    def wait_for_stream(self) -> None:
        """Waits until the page's event stream is open; a change before it would go unseen."""
        self.page.wait_for_function("() => window.streaming")

    def _sent(self, request: Request) -> None:
        if not request.url.startswith(self.stream):
            self.pending.add(request)

    def _ended(self, request: Request) -> None:
        self.pending.discard(request)

    def settle(self, quiet: float = 0.1) -> None:
        """Waits until no request has been in flight for `quiet` seconds.

        Playwright's "networkidle" never comes while the page's event stream is open.
        """
        deadline = time.monotonic() + 10
        idle_since = None
        while True:
            now = time.monotonic()
            self.assertLess(now, deadline, "requests stayed in flight")
            if self.pending:
                idle_since = None
            elif idle_since is None:
                idle_since = now
            elif now - idle_since >= quiet:
                return
            self.page.wait_for_timeout(50)

    def url(self, path: str) -> str:
        return f"{self.live_server_url}{path}"
