# SPDX-License-Identifier: AGPL-3.0-or-later
from django.conf import settings
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from model_bakery import baker

from ithibati.models import AddressRequest, Invitation
from sikio import tasks
from sikio.models import User


class IdentifierTest(TestCase):
    def check(self, username: str) -> None:
        User(username=username).full_clean(exclude=["password"])

    def test_named_accounts_take_usernames_only(self):
        self.check("grace_h")
        with self.assertRaises(ValidationError) as raised:
            self.check("grace@example.org")
        self.assertIn("lower-case letters", str(raised.exception))

    @override_settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"})
    def test_addressed_accounts_take_addresses_only(self):
        self.check("grace@example.org")
        # validate_email takes the last two; the database constraint does not.
        for invalid in (
            "grace",
            "grace@",
            "@example.org",
            "a b@example.org",
            '"a@b"@example.org',
            "a@b\u2028c.org",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError) as raised:
                self.check(invalid)
            self.assertIn("grace@example.org", str(raised.exception))

    @override_settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"})
    def test_an_address_is_stored_in_lower_case(self):
        user = baker.make(User, username=" Grace@Example.ORG ")
        user.refresh_from_db()
        self.assertEqual(user.username, "grace@example.org")

    def test_the_database_takes_either_form_and_nothing_else(self):
        baker.make(User, username="grace_h")
        baker.make(User, username="grace@example.org")
        for invalid in ("Not valid", "Grace@example.org"):
            with self.subTest(invalid=invalid), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    User.objects.filter(username="grace_h").update(username=invalid)


class AccountLinksTest(TestCase):
    def test_the_hourly_task_deletes_expired_invitations_and_address_requests(self):
        past = timezone.now() - timedelta(seconds=1)
        baker.make(Invitation, expires_at=past)
        kept = baker.make(Invitation, expires_at=past, accepted_at=past)
        baker.make(AddressRequest, expires_at=past)
        tasks.prune_account_links.call()
        self.assertEqual(list(Invitation.objects.all()), [kept])
        self.assertFalse(AddressRequest.objects.exists())


class SettingsAddressTest(TestCase):
    def test_addressed_accounts_see_their_address_and_a_way_to_change_it(self):
        user = baker.make(User, username="grace_h")
        self.client.force_login(user)
        self.assertNotContains(self.client.get("/account/settings/"), 'href="/account/address/"')
        with self.settings(ITHIBATI={**settings.ITHIBATI, "IDENTIFIER": "email"}):
            User.objects.filter(pk=user.pk).update(username="grace@example.org")
            page = self.client.get("/account/settings/")
        self.assertContains(page, 'href="/account/address/"')
        self.assertContains(page, "grace@example.org")
