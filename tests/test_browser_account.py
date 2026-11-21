# SPDX-License-Identifier: AGPL-3.0-or-later
from django.urls import reverse
from playwright.sync_api import expect

from sikio.models import User
from tests.test_browser_library import WIDE, LibraryBrowserTestCase


class SettingsBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(WIDE)

    def stored(self) -> User:
        return User.objects.get(pk=self.user.pk)

    def test_the_menu_leads_to_the_settings_and_a_change_saves_at_once(self):
        self.page.goto(self.url("/inbox/"))
        self.page.click("#user-menu summary")
        self.page.click("#menu-settings")
        expect(self.page).to_have_url(self.url("/account/settings/"))
        self.page.select_option("#settings-start", "inbox")
        expect(self.page.locator("#settings-saved")).to_have_text("Saved.")
        self.assertEqual(self.stored().start_view, "inbox")
        with self.page.expect_response(lambda response: response.request.method == "POST"):
            self.page.click("#settings-play_on")
        self.assertFalse(self.stored().play_on)

    def test_a_new_language_shows_the_page_in_it(self):
        self.page.goto(self.url("/account/settings/"))
        self.page.select_option("#settings-locale", "de")
        expect(self.page.locator("h1")).to_have_text("Einstellungen")
        expect(self.page.locator("#settings-locale")).to_have_value("de")

    def test_account_pages_sit_beside_the_sidebar(self):
        self.page.goto(self.url(reverse("ithibati:passkeys")))
        sidebar = self.page.locator("#sidebar").bounding_box()
        content = self.page.locator("#member-content").bounding_box()
        assert sidebar and content
        self.assertLess(sidebar["x"] + sidebar["width"], content["x"] + 1)
        expect(self.page.locator("#member-content h1")).to_be_visible()
