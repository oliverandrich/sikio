# SPDX-License-Identifier: AGPL-3.0-or-later
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from model_bakery import baker
from test_plus.test import TestCase

from sikio.models import User

SOURCE = "https://code.example/sikio"


@override_settings(SOURCE_URL=SOURCE)
@patch("sikio.__version__", "7.8.9")
class AboutTest(TestCase):
    def sign_in(self) -> None:
        self.client.force_login(baker.make(User, username="alice"))

    def test_the_page_offers_the_source_and_the_legal_notices(self):
        # AGPL section 13 asks for the source, section 5 for copyright, warranty and license.
        for signed_in in (False, True):
            with self.subTest(signed_in=signed_in):
                if signed_in:
                    self.sign_in()

                page = self.client.get("/about/")

                self.assertContains(page, f'href="{SOURCE}"', count=1)
                self.assertContains(page, "Copyright")
                self.assertContains(page, "without any warranty")
                self.assertContains(page, 'href="https://www.gnu.org/licenses/agpl-3.0.html"')

    def test_only_an_account_sees_the_version(self):
        self.assertNotContains(self.client.get("/about/"), "7.8.9")
        self.sign_in()
        self.assertContains(self.client.get("/about/"), "7.8.9")

    def test_the_account_menu_leads_there(self):
        self.sign_in()
        page = self.get("/inbox/").content.decode()
        self.assertRegex(page, r'id="menu-about"\s+href="/about/"')
        self.assertNotIn(SOURCE, page)

    def test_the_home_leads_there(self):
        self.sign_in()
        page = self.get("/library/").content.decode()
        self.assertRegex(page, r'id="home-about"\s+href="/about/"')
        self.assertNotIn(SOURCE, page)

    def test_pages_without_an_account_lead_there_too(self):
        for path in ("/login/", "/nowhere/"):
            with self.subTest(path.strip("/")):
                page = self.client.get(path)
                self.assertContains(page, 'href="/about/"', status_code=page.status_code)
                self.assertNotContains(page, SOURCE, status_code=page.status_code)

    def test_without_an_account_the_page_leads_back(self):
        # An installed app shows no browser buttons, and the plain layout has none of its own.
        self.assertContains(self.client.get("/about/"), 'id="about-back"')
        self.sign_in()
        self.assertNotContains(self.client.get("/about/"), 'id="about-back"')

    def test_an_invitation_shows_no_link_away_from_its_recovery_codes(self):
        # The page shows the codes once, after the passkey; a click would lose them.
        page = self.client.get(reverse("ithibati:invite"))
        self.assertContains(page, "data-recovery-codes")
        self.assertNotContains(page, 'href="/about/"')
