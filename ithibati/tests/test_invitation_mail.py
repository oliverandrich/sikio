# SPDX-License-Identifier: AGPL-3.0-or-later
import smtplib
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from model_bakery import baker

from ithibati.models import Invitation
from ithibati.tests.test_registration import invitation, post_json

User = get_user_model()
ADDRESSED = {**settings.ITHIBATI, "IDENTIFIER": "email"}


@override_settings(ITHIBATI=ADDRESSED)
class AddressedInvitationTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.client.force_login(self.user)

    def invite(self, identifier="Ada@Example.org", note=""):
        return self.client.post(
            reverse("ithibati:invitations"), {"identifier": identifier, "note": note}
        )

    def test_the_link_goes_to_the_address_as_text_and_html(self):
        page = self.invite()
        invitation = Invitation.objects.get()
        self.assertEqual(invitation.identifier, "ada@example.org")
        self.assertContains(page, "The invitation went to ada@example.org.")
        self.assertNotContains(page, "/invite/#")
        [message] = mail.outbox
        assert isinstance(message, mail.EmailMultiAlternatives)
        self.assertEqual(message.to, ["ada@example.org"])
        self.assertEqual(message.from_email, settings.DEFAULT_FROM_EMAIL)
        self.assertNotIn("\n", message.subject)
        self.assertIn("https://testserver/invite/#", message.body)
        [(html, kind)] = message.alternatives
        self.assertEqual(kind, "text/html")
        self.assertIn('href="https://testserver/invite/#', str(html))
        # sikio replaces the opening sentence of ithibati's templates and keeps the rest.
        for part in (message.body, str(html)):
            self.assertIn("Somebody kept you a seat.", part)
            self.assertIn("The link works once", part)

    def test_a_failed_delivery_keeps_the_invitation_and_shows_the_link(self):
        # A refusing server, or a mail setting the backend rejects, such as TLS and SSL at once.
        for n, failure in enumerate((smtplib.SMTPException("down"), ValueError("TLS and SSL"))):
            with (
                self.subTest(failure=type(failure).__name__),
                mock.patch.object(mail.EmailMultiAlternatives, "send", side_effect=failure),
            ):
                page = self.invite(f"ada{n}@example.org")
                self.assertContains(page, "The mail did not go out")
                self.assertContains(page, "https://testserver/invite/#")
        self.assertEqual(Invitation.objects.count(), 2)

    def test_plain_text_parts_are_not_html_escaped(self):
        with self.settings(ITHIBATI={**ADDRESSED, "RP_NAME": "Tom & Jerry"}):
            self.invite()
        self.assertEqual(mail.outbox[0].subject, "Your invitation to Tom & Jerry")

    def test_an_address_is_required_and_checked_like_an_account(self):
        baker.make(User, username="taken@example.org")
        baker.make(Invitation, identifier="asked@example.org", expires_at="2999-01-01T00:00Z")
        for identifier, error in (
            ("", "This field is required."),
            ("not an address", "Enter an address such as grace@example.org."),
            ("taken@example.org", "This account exists already."),
            ("Asked@example.org", "An open invitation names this address already."),
        ):
            with self.subTest(identifier=identifier):
                self.assertContains(self.invite(identifier), error)
        self.assertEqual(Invitation.objects.count(), 1)
        self.assertEqual(mail.outbox, [])

    def test_the_project_s_templates_replace_the_mail(self):
        with self.settings(
            TEMPLATES=[
                {
                    **settings.TEMPLATES[0],
                    "DIRS": [settings.BASE_DIR / "ithibati" / "tests" / "templates"],
                }
            ]
        ):
            self.invite()
        self.assertEqual(mail.outbox[0].subject, "A seat for you")


class NamedInvitationTest(TestCase):
    def test_a_named_invitation_sends_nothing_and_asks_for_no_address(self):
        self.client.force_login(baker.make(User))
        page = self.client.get(reverse("ithibati:invitations"))
        self.assertNotContains(page, 'name="identifier"')
        self.client.post(reverse("ithibati:invitations"), {"note": "For Ada"})
        self.assertEqual(Invitation.objects.get().identifier, "")
        self.assertEqual(mail.outbox, [])


class BoundRegistrationTest(TestCase):
    def post(self, name, body):
        return post_json(self.client, name, body)

    def test_the_page_learns_the_bound_address_from_the_token(self):
        invitation(identifier="ada@example.org")
        answer = self.post("ithibati:invitation_identifier", {"token": "token-1"})
        self.assertEqual(answer.json(), {"identifier": "ada@example.org"})
        self.assertEqual(
            self.post("ithibati:invitation_identifier", {"token": "nope"}).status_code, 400
        )

    @override_settings(ITHIBATI=ADDRESSED)
    def test_another_address_is_refused(self):
        invitation(identifier="ada@example.org")
        answer = self.post(
            "ithibati:registration_options", {"token": "token-1", "username": "eve@example.org"}
        )
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["error"], "username_invalid")
        accepted = self.post(
            "ithibati:registration_options", {"token": "token-1", "username": "Ada@example.org"}
        )
        self.assertEqual(accepted.status_code, 200)
