# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import Client, override_settings, tag
from model_bakery import baker
from playwright.sync_api import Route

from sikio import extensions
from sikio.models import User
from tests.browser import BrowserTestCase
from tests.utils import FIREFOX, VERIFIER, connect_url, fragment, query


@tag("browser")
class ConnectBrowserTest(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.user = baker.make(User, username="alice")
        self.sign_in(self.user, confirmed=True)

    def test_connecting_sends_the_window_to_the_extension_with_a_code_for_a_token(self):
        arrived = []

        def extension(route: Route) -> None:
            arrived.append(route.request.url)
            route.fulfill(body="<p>connected</p>", content_type="text/html")

        self.page.route(f"{FIREFOX}**", extension)
        self.page.goto(self.url(connect_url()))
        self.page.click("#extension-connect button")
        self.page.wait_for_url(f"{FIREFOX}**")
        sent = query(arrived[0])
        self.assertEqual(sent["state"], "s1")

        answer = Client().post(
            "/api/v1/token",
            {"code": sent["code"], "code_verifier": VERIFIER, "redirect_uri": FIREFOX},
            content_type="application/json",
        )
        self.assertEqual(extensions.authenticate(answer.json()["token"]), self.user)

    def test_connecting_in_a_tab_leaves_the_code_in_the_fragment_of_sikios_page(self):
        with override_settings(SITE_URL=self.live_server_url):
            tab = self.url("/extension/connected")
            self.page.goto(self.url(connect_url(redirect_uri=tab)))
            self.page.click("#extension-connect button")
            self.page.wait_for_url(f"{tab}#**")

            self.assertEqual(fragment(self.page.url)["state"], "s1")
            self.assertTrue(self.page.get_by_text("You can close this tab.").is_visible())
