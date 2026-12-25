# SPDX-License-Identifier: AGPL-3.0-or-later
"""The collected static files in Chromium. Run with `mise run test-browser`.

Every other browser test loads the single modules, as development does.
"""

import tempfile
from urllib.parse import urlsplit

from django.core.management import call_command
from django.test import override_settings
from django_static_bundle.asgi import wrap
from model_bakery import baker
from playwright.sync_api import expect

from sikio import playback
from sikio.models import Entry
from tests.test_browser_library import WIDE, LibraryBrowserTestCase
from tests.utils import evaluate_settings, give_states


class BundleBrowserTest(LibraryBrowserTestCase):
    static_handler = staticmethod(wrap)

    @classmethod
    def setUpClass(cls):
        static_root = cls.enterClassContext(tempfile.TemporaryDirectory())
        storages = evaluate_settings()["STORAGES"]
        cls.enterClassContext(override_settings(STATIC_ROOT=static_root, STORAGES=storages))
        call_command("collectstatic", interactive=False, verbosity=0)
        super().setUpClass()

    def test_a_page_loads_one_script_of_its_own_and_works(self):
        entry, _other = baker.make(Entry, feed=self.feed, duration=3600, _quantity=2)
        give_states()
        requested = []
        self.page.on("request", lambda request: requested.append(urlsplit(request.url).path))
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        # list.mjs loads the first row's detail, and live.mjs passes on the stream's events.
        expect(self.page.locator("#item-detail h2")).to_be_visible()

        self.wait_for_stream(self.user.pk)
        count = self.page.locator("#view-inbox-count")
        expect(count).to_have_text("2")

        playback.mark(self.user, entry.pk, "heard")
        expect(count).to_have_text("1")
        self.assertEqual([path for path in requested if path.endswith(".mjs")], [])

        (script,) = [path for path in requested if path.startswith("/static/js/")]
        self.assertRegex(script, r"^/static/js/app\.[0-9a-f]{12}\.js$")
