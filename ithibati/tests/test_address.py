# SPDX-License-Identifier: AGPL-3.0-or-later
import smtplib
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from ithibati import address
from ithibati.tests.utils import sign_in_confirmed
from ithibati.models import AddressRequest, Invitation, digest

User = get_user_model()
ADDRESSED = {**settings.ITHIBATI, "IDENTIFIER": "email"}


def token_of(message) -> str:
    """The token after "#" in the link a mail carries."""
    return message.body.split("/account/address/confirm/#")[1].split()[0]


@override_settings(ITHIBATI=ADDRESSED)
class RequestTest(TestCase):
    PAGE = "/account/address/"

    def setUp(self):
        self.ada = baker.make(User, username="ada@example.org")
        sign_in_confirmed(self.client, self.ada)

    def ask(self, new="Ada@New.example"):
        return self.client.post(self.PAGE, {"address": new})

    def test_the_link_goes_to_the_new_address_and_the_old_one_holds_until_then(self):
        page = self.ask()
        [message] = mail.outbox
        self.assertEqual(message.to, ["ada@new.example"])
        self.assertIn("https://testserver/account/address/confirm/#", message.body)
        request = AddressRequest.objects.get()
        self.assertEqual(request.token_hash, digest(token_of(message)))
        self.assertContains(page, "A link to ada@new.example is waiting")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@example.org")

    def test_a_new_request_replaces_the_earlier_one(self):
        self.ask("first@example.org")
        self.ask("second@example.org")
        self.assertEqual(AddressRequest.objects.get().address, "second@example.org")

    def test_refused_addresses_say_why_and_send_nothing(self):
        baker.make(User, username="taken@example.org")
        baker.make(Invitation, identifier="asked@example.org", expires_at="2999-01-01T00:00Z")
        for new, reason in (
            ("ada@example.org", "This address already identifies your account."),
            ("taken@example.org", "This account exists already."),
            ("asked@example.org", "An open invitation names this address already."),
            ("not an address", "Enter an address such as grace@example.org."),
        ):
            with self.subTest(new=new):
                self.assertContains(self.ask(new), reason)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(AddressRequest.objects.exists())

    def test_five_requests_a_day_mail_nobody_more(self):
        for n in range(5):
            self.ask(f"new{n}@example.org")
        page = self.ask("sixth@example.org")
        self.assertContains(page, "Too many requests for a new address. Try again tomorrow.")
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(AddressRequest.objects.get().address, "new4@example.org")

    def test_a_failed_delivery_keeps_the_earlier_request(self):
        self.ask("first@example.org")
        with mock.patch.object(
            mail.EmailMultiAlternatives, "send", side_effect=smtplib.SMTPException("down")
        ):
            page = self.ask("second@example.org")
        self.assertContains(page, "The link could not be sent. Try again.")
        self.assertEqual(AddressRequest.objects.get().address, "first@example.org")

    def test_asking_needs_a_recent_confirmation(self):
        self.client.logout()
        self.client.force_login(self.ada)
        answer = self.client.get(self.PAGE)
        self.assertTrue(answer["Location"].startswith(reverse("ithibati:confirm")))

    def test_named_accounts_have_no_address_to_change(self):
        with self.settings(ITHIBATI=settings.ITHIBATI | {"IDENTIFIER": "username"}):
            self.assertEqual(self.client.get(self.PAGE).status_code, 404)


@override_settings(ITHIBATI=ADDRESSED)
class ConfirmTest(TestCase):
    PAGE = "/account/address/confirm/"

    def setUp(self):
        self.ada = baker.make(User, username="ada@example.org")
        self.client.force_login(self.ada)
        address.request(self.ada, "ada@new.example")
        self.token = token_of(mail.outbox.pop())

    def test_the_page_names_the_new_address_and_asks_for_a_press(self):
        page = self.client.get(self.PAGE)
        self.assertContains(page, "Identify your account by ada@new.example from now on?")
        self.assertContains(page, 'id="address-confirm"')

    def test_confirming_writes_the_address_and_tells_the_old_one(self):
        page = self.client.post(self.PAGE, {"token": self.token})
        self.assertContains(page, "Your account is identified by ada@new.example now.")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@new.example")
        self.assertFalse(AddressRequest.objects.exists())
        [notice] = mail.outbox
        self.assertEqual(notice.to, ["ada@example.org"])
        self.assertIn("ada@new.example", notice.body)

    def test_a_failed_notice_still_changes_the_address_and_says_so(self):
        with mock.patch.object(
            mail.EmailMultiAlternatives, "send", side_effect=smtplib.SMTPException("down")
        ):
            page = self.client.post(self.PAGE, {"token": self.token})
        self.assertContains(page, "The old address could not be told.")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@new.example")

    def test_another_account_an_old_link_or_a_taken_address_changes_nothing(self):
        eve = baker.make(User, username="eve@example.org")
        self.client.force_login(eve)
        self.assertContains(self.client.get(self.PAGE), "no longer valid")
        self.assertContains(self.client.post(self.PAGE, {"token": self.token}), "no longer valid")
        self.client.force_login(self.ada)
        baker.make(User, username="ada@new.example")
        self.assertContains(
            self.client.post(self.PAGE, {"token": self.token}), "This account exists already."
        )
        AddressRequest.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertContains(self.client.post(self.PAGE, {"token": self.token}), "no longer valid")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@example.org")

    def test_the_link_of_a_replaced_request_confirms_nothing(self):
        address.request(self.ada, "ada@newer.example")
        page = self.client.post(self.PAGE, {"token": self.token})
        self.assertContains(page, "no longer valid")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@example.org")

    def test_an_invitation_that_names_the_address_meanwhile_holds_it(self):
        baker.make(Invitation, identifier="ada@new.example", expires_at="2999-01-01T00:00Z")
        page = self.client.post(self.PAGE, {"token": self.token})
        self.assertContains(page, "An open invitation names this address already.")
        self.ada.refresh_from_db()
        self.assertEqual(self.ada.username, "ada@example.org")

    def test_a_signed_out_visitor_is_asked_to_sign_in_and_return(self):
        self.client.logout()
        page = self.client.get(self.PAGE)
        self.assertContains(page, "Sign in with the account that asked for the new address.")
        self.assertContains(page, f'href="/login/?next={self.PAGE}"')
        self.assertEqual(self.client.post(self.PAGE, {"token": self.token}).status_code, 302)


class ExpiredTest(TestCase):
    def test_expired_requests_and_unused_invitations_are_listed_for_deletion(self):
        past = timezone.now() - timedelta(seconds=1)
        baker.make(AddressRequest, expires_at=past)
        baker.make(AddressRequest, expires_at=timezone.now() + timedelta(days=1))
        baker.make(Invitation, expires_at=past)
        baker.make(Invitation, expires_at=past, accepted_at=past)
        self.assertEqual(AddressRequest.objects.all().expired().count(), 1)
        self.assertEqual(Invitation.objects.all().expired().count(), 1)
