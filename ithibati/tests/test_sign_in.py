# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from ithibati.tests.test_backend import enrol


class SignInTest(TestCase):
    def setUp(self):
        self.user = baker.make(get_user_model())
        self.authenticator = enrol(self.user)

    def options(self) -> dict:
        response = self.client.post(reverse("ithibati:authentication_options"))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def verify(self, credential, **extra):
        return self.client.post(
            reverse("ithibati:authentication"),
            json.dumps({"credential": credential, **extra}),
            content_type="application/json",
        )

    def test_the_login_page_offers_passkeys_in_autofill(self):
        page = self.client.get(reverse("ithibati:login"))
        self.assertContains(page, 'autocomplete="username webauthn"')
        self.assertContains(page, "data-passkey-sign-in")

    def test_addressed_accounts_sign_in_with_an_address_field(self):
        addressed = {**settings.ITHIBATI, "IDENTIFIER": "email"}
        with self.settings(ITHIBATI=addressed):
            for name in ("ithibati:login", "ithibati:invite"):
                with self.subTest(page=name):
                    page = self.client.get(reverse(name))
                    self.assertContains(page, "Email address")
                    self.assertContains(page, 'type="email"')
                    self.assertNotContains(page, "Username")
        self.assertContains(self.client.get(reverse("ithibati:login")), "Username")

    def test_options_ask_for_any_passkey_of_this_site(self):
        options = self.options()
        self.assertEqual(options["rpId"], "testserver")
        self.assertEqual(options["allowCredentials"], [])
        self.assertEqual(options["userVerification"], "preferred")
        self.assertTrue(options["challenge"])

    def test_a_valid_passkey_signs_in(self):
        response = self.verify(self.authenticator.get(self.options()))
        self.assertEqual(response.json(), {"redirect": "/"})
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))

    def test_the_next_page_is_followed_on_this_site_only(self):
        response = self.verify(self.authenticator.get(self.options()), next="/queue")
        self.assertEqual(response.json(), {"redirect": "/queue"})
        response = self.verify(self.authenticator.get(self.options()), next="https://evil.example/")
        self.assertEqual(response.json(), {"redirect": "/"})

    def test_a_challenge_is_used_once(self):
        credential = self.authenticator.get(self.options())
        self.assertEqual(self.verify(credential).status_code, 200)
        self.client.logout()
        self.assertEqual(self.verify(credential).status_code, 400)

    def test_an_expired_challenge_is_refused(self):
        credential = self.authenticator.get(self.options())
        later = timezone.now() + timedelta(minutes=6)
        with mock.patch("ithibati.views.timezone.now", return_value=later):
            response = self.verify(credential)
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_no_challenge_no_sign_in(self):
        self.options()
        self.client.session.flush()
        credential = self.authenticator.get({"challenge": "AAAA"})
        self.assertEqual(self.verify(credential).status_code, 400)

    def test_a_failed_assertion_signs_nobody_in(self):
        options = self.options()
        self.authenticator.origin = "https://phishing.example"
        response = self.verify(self.authenticator.get(options))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "passkey_refused"})
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_sign_out(self):
        self.verify(self.authenticator.get(self.options()))
        self.client.post(reverse("ithibati:logout"))
        self.assertNotIn(SESSION_KEY, self.client.session)
