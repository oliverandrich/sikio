# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from model_bakery import baker

from sikio import extensions
from sikio.models import ExtensionGrant, ExtensionToken, User

from tests.utils import CHROME, FIREFOX, TAB, VERIFIER, challenge


class RequestFormTest(TestCase):
    def test_only_an_extensions_own_redirect_uri_passes(self):
        for uri, passes in (
            (FIREFOX, True),
            (CHROME, True),
            (FIREFOX + "callback/x_y-z", True),
            (TAB, False),
            ("https://example.org/", False),
            (FIREFOX.replace("https", "http"), False),
            ("https://" + "a1" * 19 + ".extensions.allizom.org/", False),
            ("https://" + "q" * 32 + ".chromiumapp.org/", False),
            (CHROME + "?next=https://example.org", False),
            (FIREFOX + "@example.org/", False),
            (None, False),
        ):
            with self.subTest(uri=uri):
                self.assertEqual(extensions.is_redirect_uri(uri), passes)

    def test_sikios_own_page_passes_only_where_the_connect_page_was_requested(self):
        for uri, passes in (
            (TAB, True),
            (TAB + "/", False),
            (TAB.replace("http", "https"), False),
            (TAB.replace("testserver", "example.org"), False),
        ):
            with self.subTest(uri=uri):
                self.assertEqual(extensions.is_redirect_uri(uri, own=TAB), passes)

    def test_a_challenge_has_the_form_of_a_sha256_digest(self):
        self.assertTrue(extensions.is_challenge(challenge()))
        for value in (challenge()[:-1], challenge() + "=", "+" * 43, None):
            with self.subTest(value=value):
                self.assertFalse(extensions.is_challenge(value))

    def test_a_label_is_the_clients_name_trimmed_and_capped(self):
        self.assertEqual(extensions.label("  Sikio for Firefox "), "Sikio for Firefox")
        self.assertEqual(len(extensions.label("x" * 300)), 100)
        self.assertEqual(extensions.label("  "), "Browser extension")
        self.assertEqual(extensions.label(None), "Browser extension")


class ExchangeTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def authorize(self, uri: str = FIREFOX) -> str:
        return extensions.authorize(self.alice, uri, challenge(), "Sikio for Firefox")

    def test_a_code_and_its_verifier_give_a_token_once(self):
        code = self.authorize()
        token = extensions.exchange(code, VERIFIER, FIREFOX)
        assert token
        self.assertEqual(extensions.authenticate(token), self.alice)
        self.assertIsNone(extensions.exchange(code, VERIFIER, FIREFOX))

        connected = ExtensionToken.objects.get()
        self.assertEqual(connected.label, "Sikio for Firefox")
        # The database holds digests only.
        self.assertNotIn(token.encode(), bytes(connected.token_digest))

    def test_a_wrong_verifier_spends_the_code(self):
        code = self.authorize()
        self.assertIsNone(extensions.exchange(code, "w" * 64, FIREFOX))
        self.assertIsNone(extensions.exchange(code, VERIFIER, FIREFOX))
        self.assertFalse(ExtensionToken.objects.exists())

    def test_another_redirect_uri_or_an_old_code_gives_nothing(self):
        self.assertIsNone(extensions.exchange(self.authorize(), VERIFIER, CHROME))

        code = self.authorize()
        later = timezone.now() + timedelta(seconds=61)
        with mock.patch.object(timezone, "now", return_value=later):
            self.assertIsNone(extensions.exchange(code, VERIFIER, FIREFOX))

        self.assertIsNone(extensions.exchange("unknown", VERIFIER, FIREFOX))

    def test_authorize_refuses_what_the_page_refuses(self):
        with self.assertRaises(ValueError):
            extensions.authorize(self.alice, "https://example.org/", challenge(), None)
        with self.assertRaises(ValueError):
            extensions.authorize(self.alice, FIREFOX, "short", None)

    def test_the_hourly_task_deletes_expired_codes(self):
        from sikio import tasks

        self.authorize()
        tasks.prune_extension_grants.call()
        self.assertTrue(ExtensionGrant.objects.exists())

        later = timezone.now() + timedelta(seconds=61)
        with mock.patch.object(timezone, "now", return_value=later):
            tasks.prune_extension_grants.call()
        self.assertFalse(ExtensionGrant.objects.exists())


class TokenTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)
        code = extensions.authorize(self.alice, FIREFOX, challenge(), None)
        token = extensions.exchange(code, VERIFIER, FIREFOX)
        assert token
        self.token = token

    def test_the_last_use_is_written_at_most_once_an_hour(self):
        extensions.authenticate(self.token)
        first = ExtensionToken.objects.get().last_used_at
        assert first
        with mock.patch.object(timezone, "now", return_value=first + timedelta(minutes=59)):
            extensions.authenticate(self.token)
        self.assertEqual(ExtensionToken.objects.get().last_used_at, first)

        later = first + timedelta(minutes=61)
        with mock.patch.object(timezone, "now", return_value=later):
            extensions.authenticate(self.token)
        self.assertEqual(ExtensionToken.objects.get().last_used_at, later)

    def test_a_disconnected_extension_and_an_unknown_token_authenticate_nobody(self):
        self.assertEqual(extensions.authenticate(self.token), self.alice)
        ExtensionToken.objects.all().delete()
        self.assertIsNone(extensions.authenticate(self.token))
        self.assertIsNone(extensions.authenticate("unknown"))

    def test_an_inactive_account_authenticates_nobody(self):
        User.objects.filter(pk=self.alice.pk).update(is_active=False)
        self.assertIsNone(extensions.authenticate(self.token))
