# SPDX-License-Identifier: AGPL-3.0-or-later
from django.conf import settings
from django.test import override_settings, tag
from playwright.sync_api import expect

from ithibati.models import Invitation
from tests.browser import BrowserTestCase


@tag("browser")
class AddressedSignInBrowserTest(BrowserTestCase):
    @override_settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"})
    def test_the_sign_in_field_takes_an_address(self):
        self.page.goto(self.url("/login/"))
        field = self.page.locator("#username")
        expect(self.page.locator("label[for=username]")).to_have_text("Email address")
        self.assertEqual(field.evaluate("input => input.type"), "email")
        self.assertEqual(field.get_attribute("autocomplete"), "email webauthn")
        self.assertTrue(field.evaluate("input => input.labels.length === 1"))

    @override_settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"})
    def test_an_addressed_invitation_shows_its_address_locked(self):
        _invitation, token = Invitation.issue(identifier="ada@example.org")
        self.page.goto(self.url(f"/invite/#{token}"))
        field = self.page.locator("#username")
        expect(field).to_have_value("ada@example.org")
        self.assertTrue(field.evaluate("input => input.readOnly"))


@tag("browser")
@override_settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"})
class AddressLinkBrowserTest(BrowserTestCase):
    def test_the_link_names_the_new_address_and_a_press_takes_it(self):
        from django.core import mail
        from model_bakery import baker

        from ithibati import address
        from sikio.models import User

        ada = baker.make(User, username="ada@example.org")
        address.request(ada, "ada@new.example")
        link = mail.outbox[-1].body.split("https://testserver")[1].split()[0]
        self.sign_in(ada)
        self.page.goto(self.url(link))
        self.assertNotIn("#", self.page.url)
        expect(self.page.locator("#address-confirm")).to_contain_text("ada@new.example")
        token = self.page.locator("#address-confirm [name=token]").input_value()
        self.assertTrue(token)
        self.page.locator("#address-confirm button").click()
        expect(self.page.locator("#address-changed")).to_contain_text("ada@new.example")
        stored = self.page.evaluate("sessionStorage.getItem('ithibati.address')")
        self.assertIsNone(stored)
        ada.refresh_from_db()
        self.assertEqual(ada.username, "ada@new.example")
