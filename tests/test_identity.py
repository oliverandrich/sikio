# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from model_bakery import baker

from ithibati.models import AddressRequest, Invitation
from sikio import tasks
from sikio.models import User
from tests.utils import addressed


class IdentifierTest(TestCase):
    def test_usernames_take_lower_case_letters_digits_and_underscores(self):
        User(username="grace_h").full_clean(exclude=["password"])
        with self.assertRaises(ValidationError) as raised:
            User(username="grace@example.org").full_clean(exclude=["password"])
        self.assertIn("lower-case letters", str(raised.exception))

    @addressed()
    def test_addresses_take_no_quoted_part_and_no_spaces(self):
        User(email="grace@example.org").full_clean(exclude=["password"])
        for invalid in ("grace", "grace@", "@example.org", "a b@example.org", '"a@b"@example.org'):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                User(email=invalid).full_clean(exclude=["password"])

    @addressed()
    def test_an_address_is_stored_in_lower_case(self):
        user = baker.make(User, email=" Grace@Example.ORG ")
        user.refresh_from_db()
        self.assertEqual((user.username, user.email), (None, "grace@example.org"))

    def test_the_database_refuses_malformed_identifiers(self):
        baker.make(User, username="grace_h")
        for field, invalid in (
            ("username", "Not valid"),
            ("username", "grace@example.org"),
            ("email", "Grace@example.org"),
            ("email", "no address"),
            ("email", '"ada"@example.org'),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    User.objects.filter(username="grace_h").update(**{field: invalid})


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

        with addressed():
            User.objects.filter(pk=user.pk).update(username=None, email="grace@example.org")
            page = self.client.get("/account/settings/")
        self.assertContains(page, 'href="/account/address/"')
        self.assertContains(page, "grace@example.org")
