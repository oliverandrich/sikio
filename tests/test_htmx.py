# SPDX-License-Identifier: AGPL-3.0-or-later
import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import Client, TestCase, override_settings

VENDORED = ("vendor/htmx/htmx.min.js", "vendor/htmx/ext/hx-sse.min.js")


@override_settings(ROOT_URLCONF="tests.urls")
class HtmxTest(TestCase):
    def test_pages_load_the_vendored_scripts(self):
        response = self.client.get("/login/")
        for path in VENDORED:
            # Not deferred: htmx must start after the extension registered; see base.html.
            self.assertContains(response, f'<script src="{settings.STATIC_URL}{path}"></script>')

    def test_vendored_files_are_static_files(self):
        for path in VENDORED:
            self.assertIsNotNone(finders.find(path), path)

    def test_vendored_version_is_htmx_4(self):
        version = (Path(settings.BASE_DIR) / "assets/vendor/htmx/VERSION").read_text().strip()
        self.assertTrue(version.startswith("4."), version)

    def test_the_page_names_an_icon(self):
        # Without one, browsers request /favicon.ico and log a 404 on every page.
        response = self.client.get("/")
        self.assertContains(response, f'href="{settings.STATIC_URL}images/favicon.svg"')
        self.assertIsNotNone(finders.find("images/favicon.svg"))

    def test_body_boosts_links_for_all_descendants(self):
        # htmx 4 passes attributes to descendants only with the :inherited suffix.
        self.assertContains(self.client.get("/login/"), 'hx-boost:inherited="target:')

    def test_csrf_header_follows_the_cookie(self):
        # A token fixed in the page goes stale when login() rotates it; the cookie does not.
        # The token comes from assets/js/csrf.mjs; see csrf.test.mjs.
        path = finders.find("js/app.js")
        assert path is not None, "js/app.js is not a static file"
        script = Path(str(path)).read_text()
        self.assertIn('document.addEventListener("htmx:config:request", sendToken);', script)

    def test_fallback_csrf_token_sits_in_a_meta_tag(self):
        # The script reads it from there before Django has set the cookie.
        self.assertContains(self.client.get("/login/"), '<meta name="csrf-token" content="')

    def test_fallback_csrf_token_passes_the_csrf_check(self):
        client = Client(enforce_csrf_checks=True)
        page = client.get("/login/").content.decode()

        # Django renders a masked CSRF token as 64 alphanumeric characters.
        token = re.search(r'"([A-Za-z0-9]{64})"', page)
        assert token is not None, "base.html renders no fallback CSRF token"

        # 405 comes from the view, so CsrfViewMiddleware let the request through.
        response = client.post("/", headers={"X-CSRFToken": token[1]})

        self.assertEqual(response.status_code, 405)
