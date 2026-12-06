# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import override_settings
from model_bakery import baker
from test_plus.test import TestCase

from sikio.models import User

SOURCE = "https://code.example/sikio"


@override_settings(SOURCE_URL=SOURCE)
class SourceOfferTest(TestCase):
    def test_member_pages_offer_the_source_in_the_sidebar_and_at_their_end(self):
        self.client.force_login(baker.make(User, username="alice"))
        page = self.get("/inbox/").content.decode()
        self.assertRegex(page, rf'(?s)id="colophon".*?href="{SOURCE}"')
        self.assertRegex(page, rf'(?s)id="page-source".*?href="{SOURCE}"')
        # The member layout offers it itself, without the footer of base.html.
        self.assertEqual(page.count(f'href="{SOURCE}"'), 2)

    def test_pages_without_an_account_offer_it_too(self):
        for path in ("/login/", "/nowhere/"):
            with self.subTest(path.strip("/")):
                page = self.client.get(path)
                self.assertContains(page, f'href="{SOURCE}"', status_code=page.status_code)
