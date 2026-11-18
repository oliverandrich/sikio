# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from ithibati import confirmation
from ithibati.models import RecoveryCode
from ithibati.tests.test_backend import enrol

User = get_user_model()


class ConfirmationTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.authenticator = enrol(self.user)
        self.client.force_login(self.user)

    def confirm_with(self, authenticator, next_url="/account/recovery-codes/"):
        options = self.client.post(reverse("ithibati:authentication_options")).json()
        return self.client.post(
            reverse("ithibati:confirmation"),
            json.dumps({"credential": authenticator.get(options), "next": next_url}),
            content_type="application/json",
        )

    def is_recent(self) -> bool:
        request = RequestFactory().get("/")
        request.user = self.user
        request.session = self.client.session
        return confirmation.is_recent(request)

    def test_the_page_requires_an_account(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("ithibati:confirm")).status_code, 302)

    def test_the_page_offers_a_passkey_and_a_recovery_code(self):
        page = self.client.get(reverse("ithibati:confirm"), {"next": "/account/recovery-codes/"})
        self.assertContains(page, "data-passkey-sign-in")
        self.assertContains(page, reverse("ithibati:confirmation"))
        self.assertContains(page, 'name="code"')

    def test_the_account_s_passkey_confirms(self):
        response = self.confirm_with(self.authenticator)
        self.assertEqual(response.json(), {"redirect": "/account/recovery-codes/"})
        self.assertTrue(self.is_recent())

    def test_another_account_s_passkey_does_not_confirm(self):
        other = enrol(baker.make(User))
        response = self.confirm_with(other)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "account_mismatch"})
        self.assertFalse(self.is_recent())

    def test_a_confirmation_lasts_five_minutes(self):
        self.confirm_with(self.authenticator)
        later = timezone.now() + timedelta(minutes=5, seconds=1)
        with mock.patch("ithibati.confirmation.timezone.now", return_value=later):
            self.assertFalse(self.is_recent())

    def test_a_recovery_code_of_the_account_confirms(self):
        code = RecoveryCode.replace_for(self.user)[0]
        response = self.client.post(reverse("ithibati:confirm"), {"code": code, "next": "/x"})
        self.assertRedirects(response, "/x", fetch_redirect_response=False)
        self.assertTrue(self.is_recent())

    def test_another_account_s_code_neither_confirms_nor_gets_spent(self):
        stranger = baker.make(User)
        code = RecoveryCode.replace_for(stranger)[0]
        response = self.client.post(reverse("ithibati:confirm"), {"code": code})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.is_recent())
        self.assertFalse(RecoveryCode.objects.filter(user=stranger, used_at__isnull=False).exists())


class RecoveryCodesPageTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.old = RecoveryCode.replace_for(self.user)
        self.client.force_login(self.user)

    def confirmed(self):
        session = self.client.session
        session[confirmation.KEY] = {"user": self.user.pk, "at": timezone.now().timestamp()}
        session.save()

    def test_shows_how_many_codes_are_left(self):
        RecoveryCode.redeem(self.old[0])
        self.confirmed()
        self.assertContains(self.client.get(reverse("ithibati:recovery_codes")), "11")

    def test_the_page_needs_a_recent_confirmation(self):
        response = self.client.post(reverse("ithibati:recovery_codes"))
        self.assertRedirects(
            response,
            f"{reverse('ithibati:confirm')}?next=/account/recovery-codes/",
            fetch_redirect_response=False,
        )
        self.assertEqual(RecoveryCode.objects.filter(user=self.user).count(), 12)

    def test_new_codes_replace_the_old_ones_and_show_once(self):
        self.confirmed()
        response = self.client.post(reverse("ithibati:recovery_codes"))
        fresh = response.context["recovery_codes"]
        self.assertEqual(len(fresh), 12)
        self.assertTrue(set(fresh).isdisjoint(self.old))
        self.assertEqual(RecoveryCode.redeem(self.old[0]), (None, []))


class ConfirmationRequiredTest(TestCase):
    def setUp(self):
        self.view = confirmation.confirmation_required(lambda request: HttpResponse("done"))
        self.user = baker.make(User)

    def call(self, *, user, confirmed_at=None):
        request = RequestFactory().get("/account/passkeys/?tab=1")
        request.user = user
        request.session = SessionStore()
        if confirmed_at is not None:
            request.session[confirmation.KEY] = {
                "user": self.user.pk,
                "at": confirmed_at.timestamp(),
            }
        return self.view(request)

    def test_without_an_account_it_asks_to_sign_in(self):
        response = self.call(user=AnonymousUser())
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith(reverse("ithibati:login")))

    def test_without_a_recent_confirmation_it_asks_for_one(self):
        response = self.call(user=self.user, confirmed_at=timezone.now() - timedelta(minutes=6))
        self.assertEqual(
            response["Location"], "/account/confirm/?next=/account/passkeys/%3Ftab%3D1"
        )

    def test_with_a_recent_confirmation_the_view_runs(self):
        response = self.call(user=self.user, confirmed_at=timezone.now())
        self.assertEqual(response.content, b"done")
