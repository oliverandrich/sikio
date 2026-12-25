# SPDX-License-Identifier: AGPL-3.0-or-later
"""Passkey flows in Chromium with a virtual authenticator. Run with `mise run test-browser`."""

import base64
import io

from cryptography.hazmat.primitives import serialization
from django.conf import settings
from django.core.management import call_command
from django.test import override_settings
from model_bakery import baker
from playwright.sync_api import expect

from ithibati.models import Passkey, RecoveryCode, digest
from ithibati.testing import enrol
from sikio.models import User
from tests.browser import BrowserTestCase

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


class PasskeyBrowserTest(BrowserTestCase):
    host = "localhost"  # WebAuthn needs a secure context; localhost is one without TLS.

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.origin = override_settings(
            ITHIBATI={**settings.ITHIBATI, "ORIGIN": cls.live_server_url}
        )
        cls.origin.enable()

    @classmethod
    def tearDownClass(cls):
        cls.origin.disable()
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        self.cdp = self.context.new_cdp_session(self.page)
        self.cdp.send("WebAuthn.enable")
        self.authenticator_id = self.cdp.send(
            "WebAuthn.addVirtualAuthenticator", {"options": AUTHENTICATOR}
        )["authenticatorId"]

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
        # Continue stays locked until the codes are copied.
        self.assertEqual(self.page.get_attribute("[data-continue]", "aria-disabled"), "true")
        self.assertEqual(
            self.page.eval_on_selector("[data-continue]", "a => getComputedStyle(a).opacity"),
            "0.5",
        )

        self.context.grant_permissions(["clipboard-read", "clipboard-write"])
        self.page.click("[data-copy-codes]")
        self.page.locator("[data-continue]:not([aria-disabled])").wait_for()
        codes = self.page.locator("[data-recovery-codes] li").all_inner_texts()
        self.assertEqual(self.page.evaluate("navigator.clipboard.readText()"), "\n".join(codes))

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

    def test_the_sign_in_button_is_dimmed_until_the_autofill_options_arrive(self):
        held = []
        self.page.route("**/auth/authentication/options/", held.append)
        with self.page.expect_request("**/auth/authentication/options/"):
            self.page.goto(self.url("/login/"))

        button = self.page.locator("[data-passkey-button]")
        expect(button).to_be_disabled()
        expect(button).to_have_css("opacity", "0.5")

        held[0].continue_()
        expect(button).to_be_enabled(timeout=2_000)
        expect(button).to_have_css("opacity", "1")

    def test_the_buttons_are_disabled_until_the_script_runs(self):
        self.page.route("**/*.mjs", lambda route: route.abort())
        self.page.goto(self.url("/login/"))
        expect(self.page.locator("[data-passkey-button]")).to_be_disabled()

        self.sign_in(baker.make(User))
        self.page.goto(self.url("/account/confirm/"))
        expect(self.page.locator("[data-passkey-button]")).to_be_disabled()

    def test_the_recovery_link_keeps_the_page_to_return_to(self):
        code = RecoveryCode.replace_for(baker.make(User))[0]
        self.page.goto(self.url("/login/?next=/account/settings/"))
        self.page.click("a[href^='/recover/']")
        self.page.fill("input[name=code]", code)
        self.page.click("form button")
        self.page.wait_for_url(self.url("/account/settings/"))

    def test_deleting_a_passkey_asks_for_a_confirmation(self):
        user = baker.make(User)
        enrol(user)
        self.holds_passkey_of(user)
        self.sign_in(user)
        delete = self.page.locator("form[action*='/account/passkeys/'][action$='/delete/'] button")

        self.page.goto(self.url("/account/passkeys/"))
        delete.first.click()
        self.page.wait_for_url("**/account/confirm/**")
        self.assertEqual(Passkey.objects.filter(user=user).count(), 2)

        self.page.click("[data-passkey-sign-in] button")
        self.page.wait_for_url(self.url("/account/passkeys/"))
        delete.first.click()
        expect(delete).to_have_count(1)
        self.assertEqual(Passkey.objects.filter(user=user).count(), 1)

    def test_the_last_recovery_code_shows_new_codes_before_continuing(self):
        user = baker.make(User)
        code = RecoveryCode.replace_for(user)[0]
        RecoveryCode.objects.filter(user=user).exclude(code_hash=digest(code)).delete()

        self.page.goto(self.url("/recover/"))
        self.page.fill("input[name=code]", code)
        self.page.click("form button")
        self.page.wait_for_selector("[data-codes]")
        self.assertEqual(self.page.locator("[data-codes] li").count(), 12)

        # Playwright waits for an enabled element; force clicks the locked link anyway.
        self.page.click("[data-continue]", force=True)
        self.assertEqual(self.page.url, self.url("/recover/"))

        self.page.click("[data-codes-saved] button")
        self.page.click("[data-continue]")
        self.page.wait_for_url(self.url("/"))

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

        # A session without a confirmation; a passkey sign-in would count as one.
        self.sign_in(user)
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

    def test_the_admin_opens_after_a_passkey_sign_in(self):
        self.holds_passkey_of(baker.make(User, is_staff=True, is_superuser=True))
        self.page.goto(self.url("/login/"))
        self.page.wait_for_url(self.url("/"))
        self.page.goto(self.url("/admin/"))
        self.assertEqual(self.page.title(), "Sikio administration")

    def test_the_admin_asks_for_a_confirmation(self):
        admin = baker.make(User, is_staff=True, is_superuser=True)
        self.holds_passkey_of(admin)
        self.sign_in(admin)
        self.page.goto(self.url("/admin/"))
        self.page.wait_for_url("**/account/confirm/**")
        self.page.click("[data-passkey-sign-in] button")
        self.page.wait_for_url(self.url("/admin/"))

        self.assertEqual(self.page.title(), "Sikio administration")
