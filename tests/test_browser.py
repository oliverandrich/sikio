# SPDX-License-Identifier: AGPL-3.0-or-later
"""Passkey flows in Chromium with a virtual authenticator. Run with `mise run test-browser`."""

import base64
import io
import os

from cryptography.hazmat.primitives import serialization
from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.test import override_settings, tag
from model_bakery import baker
from playwright.sync_api import sync_playwright

from ithibati.models import Passkey, RecoveryCode
from ithibati.tests.test_backend import enrol
from sikio.models import User

AUTHENTICATOR = {
    "protocol": "ctap2",
    "transport": "internal",
    "hasResidentKey": True,
    "hasUserVerification": True,
    "isUserVerified": True,
    # Confirms every ceremony at once, as a person touching the sensor would.
    "automaticPresenceSimulation": True,
}


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@tag("browser")
class PasskeyBrowserTest(StaticLiveServerTestCase):
    host = "localhost"  # WebAuthn needs a secure context; localhost is one without TLS.

    @classmethod
    def setUpClass(cls):
        # Playwright's sync API runs an event loop, which Django would take for async code.
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        super().setUpClass()
        cls.origin = override_settings(
            ITHIBATI={**settings.ITHIBATI, "ORIGIN": cls.live_server_url}
        )
        cls.origin.enable()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.origin.disable()
        super().tearDownClass()
        del os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()
        self.page.set_default_timeout(10_000)
        self.page_errors = []
        self.page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        self.cdp = self.context.new_cdp_session(self.page)
        self.cdp.send("WebAuthn.enable")
        self.authenticator_id = self.cdp.send(
            "WebAuthn.addVirtualAuthenticator", {"options": AUTHENTICATOR}
        )["authenticatorId"]

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.page_errors, [])

    def url(self, path: str) -> str:
        return f"{self.live_server_url}{path}"

    def holds_passkey_of(self, user) -> None:
        """Puts a passkey of `user` into the browser's authenticator."""
        authenticator = enrol(user)
        key = authenticator.key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        credential = {
            "credentialId": b64(authenticator.credential_id),
            "isResidentCredential": True,
            "rpId": "localhost",
            "privateKey": b64(key),
            "userHandle": b64(authenticator.user_handle),
            "signCount": 0,
        }
        self.cdp.send(
            "WebAuthn.addCredential",
            {"authenticatorId": self.authenticator_id, "credential": credential},
        )

    def signed_in(self) -> bool:
        # The player dock renders for a signed-in account only.
        return self.page.locator("#player-dock").count() == 1

    def test_claim_register_and_sign_in_again(self):
        out = io.StringIO()
        call_command("claim", stdout=out)
        self.page.goto(out.getvalue().strip())
        self.assertNotIn("#", self.page.url)
        self.page.fill("#username", " Chief ")
        self.page.click("[data-passkey-form] button")
        self.page.wait_for_selector("[data-registered]:not([hidden])")
        self.assertEqual(self.page.locator("[data-recovery-codes] li").count(), 12)
        self.page.click("[data-continue]")
        self.page.wait_for_url(self.url("/"))
        self.assertTrue(self.signed_in())
        self.assertTrue(User.objects.get(username="chief").is_administrator)

        self.page.evaluate(
            """() => fetch('/logout/', {method: 'POST',
                headers: {'X-CSRFToken': document.cookie.match(/csrftoken=([^;]+)/)[1]}})"""
        )
        # Autofill offers the new passkey, and the authenticator confirms it at once.
        self.page.goto(self.url("/login/"))
        self.page.wait_for_url(self.url("/"))
        self.assertTrue(self.signed_in())

    def test_sign_in_with_the_button_where_autofill_is_missing(self):
        self.holds_passkey_of(baker.make(User))
        self.page.add_init_script(
            "PublicKeyCredential.isConditionalMediationAvailable = async () => false"
        )
        self.page.goto(self.url("/login/"))
        self.assertFalse(self.signed_in())
        self.page.click("[data-passkey-button]")
        self.page.wait_for_url(self.url("/"))
        self.assertTrue(self.signed_in())

    def test_sign_in_with_a_recovery_code(self):
        code = RecoveryCode.replace_for(baker.make(User))[0]
        self.page.goto(self.url("/login/"))
        self.page.click("a[href='/recover/']")
        self.page.fill("input[name=code]", code.upper())
        self.page.click("form button")
        self.page.wait_for_url(self.url("/"))
        self.assertTrue(self.signed_in())

    def test_add_a_passkey_after_a_confirmation(self):
        user = baker.make(User)
        self.holds_passkey_of(user)
        self.page.goto(self.url("/login/"))
        self.page.wait_for_url(self.url("/"))
        self.page.goto(self.url("/account/passkeys/"))
        self.page.click("[data-passkey-add] button")
        self.page.wait_for_url("**/account/confirm/**")
        self.page.click("[data-passkey-sign-in] button")
        self.page.wait_for_url(self.url("/account/passkeys/"))
        # A second device: an authenticator without the account's passkey.
        self.cdp.send(
            "WebAuthn.removeVirtualAuthenticator", {"authenticatorId": self.authenticator_id}
        )
        self.cdp.send("WebAuthn.addVirtualAuthenticator", {"options": AUTHENTICATOR})
        self.page.click("[data-passkey-add] button")
        # A locator, not wait_for_function: the CSP forbids the eval behind a string expression.
        self.page.locator("input[name=label]").nth(1).wait_for()
        self.assertEqual(Passkey.objects.filter(user=user).count(), 2)

    def test_the_admin_asks_for_a_confirmation(self):
        self.holds_passkey_of(baker.make(User, is_staff=True, is_superuser=True))
        self.page.goto(self.url("/login/"))
        self.page.wait_for_url(self.url("/"))
        self.page.goto(self.url("/admin/"))
        self.page.wait_for_url("**/account/confirm/**")
        self.page.click("[data-passkey-sign-in] button")
        self.page.wait_for_url(self.url("/admin/"))
        self.assertIn("Site administration", self.page.title())
