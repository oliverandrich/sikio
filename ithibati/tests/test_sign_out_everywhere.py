# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from model_bakery import baker

from ithibati.signals import signed_out_everywhere

User = get_user_model()


class SignOutEverywhereTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.client.force_login(self.user)
        self.other_device = Client()
        self.other_device.force_login(self.user)

    def end(self):
        return self.client.post(reverse("ithibati:end_sessions"))

    def test_every_session_of_the_account_ends(self):
        response = self.end()
        self.assertRedirects(response, reverse("ithibati:login"), fetch_redirect_response=False)
        self.assertNotIn(SESSION_KEY, self.client.session)
        on_other_device = self.other_device.get(reverse("ithibati:passkeys"))
        self.assertEqual(on_other_device.status_code, 302)
        self.assertTrue(on_other_device["Location"].startswith(reverse("ithibati:login")))

    def test_other_accounts_stay_signed_in(self):
        stranger = Client()
        stranger.force_login(baker.make(User))
        self.end()
        self.assertEqual(stranger.get(reverse("ithibati:passkeys")).status_code, 200)

    def test_a_signal_names_the_account(self):
        received = []
        signed_out_everywhere.connect(
            lambda sender, user, **kwargs: received.append(user), weak=False, dispatch_uid="t"
        )
        try:
            self.end()
        finally:
            signed_out_everywhere.disconnect(dispatch_uid="t")
        self.assertEqual(received, [self.user])

    def test_only_a_post_ends_sessions(self):
        self.assertEqual(self.client.get(reverse("ithibati:end_sessions")).status_code, 405)

    def test_the_passkeys_page_offers_it(self):
        self.assertContains(
            self.client.get(reverse("ithibati:passkeys")), reverse("ithibati:end_sessions")
        )
