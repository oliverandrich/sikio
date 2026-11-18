# SPDX-License-Identifier: AGPL-3.0-or-later
import io
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from ithibati.models import Invitation, digest

User = get_user_model()


class IssueTest(TestCase):
    def test_only_the_digest_is_stored_and_the_link_carries_the_token(self):
        invitation, token = Invitation.issue(note="For Ada")
        self.assertEqual(invitation.token_hash, digest(token))
        self.assertGreaterEqual(len(token), 43)
        self.assertEqual(Invitation.link(token), f"https://testserver/invite/#{token}")
        self.assertAlmostEqual(
            invitation.expires_at, timezone.now() + timedelta(days=7), delta=timedelta(minutes=1)
        )


class InvitationPageTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.client.force_login(self.user)

    def invite(self, note="For Ada"):
        return self.client.post(reverse("ithibati:invitations"), {"note": note})

    def test_requires_an_account(self):
        self.client.logout()
        response = self.client.get(reverse("ithibati:invitations"))
        self.assertRedirects(
            response,
            f"{reverse('ithibati:login')}?next=/invitations/",
            fetch_redirect_response=False,
        )

    def test_an_invitation_shows_its_link_once(self):
        response = self.invite()
        invitation = Invitation.objects.get()
        self.assertEqual(invitation.invited_by, self.user)
        self.assertContains(response, "https://testserver/invite/#")
        self.assertNotContains(self.client.get(reverse("ithibati:invitations")), "/invite/#")

    def test_a_note_is_required(self):
        self.invite(note="")
        self.assertFalse(Invitation.objects.exists())

    def test_twenty_a_day(self):
        baker.make(Invitation, invited_by=self.user, expires_at=timezone.now(), _quantity=20)
        response = self.invite()
        self.assertContains(response, "20")
        self.assertEqual(Invitation.objects.count(), 20)

    def test_older_invitations_leave_the_quota(self):
        old = baker.make(Invitation, invited_by=self.user, expires_at=timezone.now(), _quantity=20)
        Invitation.objects.filter(pk__in=[i.pk for i in old]).update(
            created_at=timezone.now() - timedelta(hours=25)
        )
        self.invite()
        self.assertEqual(Invitation.objects.count(), 21)

    def test_lists_own_open_invitations(self):
        later = timezone.now() + timedelta(days=1)
        baker.make(Invitation, invited_by=self.user, note="mine", expires_at=later)
        baker.make(Invitation, note="someone else's", expires_at=later)
        baker.make(
            Invitation,
            invited_by=self.user,
            note="accepted",
            expires_at=later,
            accepted_at=timezone.now(),
        )
        page = self.client.get(reverse("ithibati:invitations"))
        self.assertContains(page, "mine")
        self.assertNotContains(page, "someone else")
        self.assertNotContains(page, "accepted")

    def test_an_administrator_sees_every_open_invitation(self):
        self.user.is_superuser = True
        self.user.save()
        baker.make(Invitation, note="someone else's", expires_at=timezone.now() + timedelta(days=1))
        self.assertContains(self.client.get(reverse("ithibati:invitations")), "someone else")


class WithdrawTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.client.force_login(self.user)

    def withdraw(self, invitation):
        return self.client.post(reverse("ithibati:withdraw_invitation", args=[invitation.pk]))

    def open_invitation(self, **fields):
        return baker.make(Invitation, expires_at=timezone.now() + timedelta(days=1), **fields)

    def test_the_inviter_withdraws_an_open_invitation(self):
        invitation = self.open_invitation(invited_by=self.user)
        self.assertRedirects(self.withdraw(invitation), reverse("ithibati:invitations"))
        self.assertFalse(Invitation.objects.exists())

    def test_a_member_cannot_withdraw_another_s(self):
        invitation = self.open_invitation()
        self.assertEqual(self.withdraw(invitation).status_code, 404)
        self.assertTrue(Invitation.objects.exists())

    def test_an_administrator_withdraws_any(self):
        self.user.is_superuser = True
        self.user.save()
        self.withdraw(self.open_invitation())
        self.assertFalse(Invitation.objects.exists())

    def test_an_accepted_invitation_stays(self):
        invitation = self.open_invitation(invited_by=self.user, accepted_at=timezone.now())
        self.assertEqual(self.withdraw(invitation).status_code, 404)


class ClaimCommandTest(TestCase):
    def claim(self) -> str:
        out = io.StringIO()
        call_command("claim", stdout=out)
        return out.getvalue().strip()

    def test_a_new_instance_gets_an_administrator_invitation(self):
        link = self.claim()
        token = link.split("#", 1)[1]
        invitation = Invitation.find(token)
        self.assertIsNotNone(invitation)
        self.assertTrue(invitation and invitation.grants_admin)

    def test_a_new_claim_replaces_the_previous_one(self):
        first = self.claim().split("#", 1)[1]
        self.claim()
        self.assertIsNone(Invitation.find(first))
        self.assertEqual(Invitation.objects.all().usable().count(), 1)

    def test_an_instance_with_an_account_is_refused(self):
        baker.make(User)
        with self.assertRaises(CommandError):
            self.claim()
        self.assertFalse(Invitation.objects.exists())
