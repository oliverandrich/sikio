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
