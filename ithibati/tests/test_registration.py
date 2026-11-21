# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from datetime import timedelta

from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from ithibati.models import Invitation, Passkey, RecoveryCode, digest
from ithibati.tests.authenticator import SoftAuthenticator

RP_ID, ORIGIN = "testserver", "https://testserver"
User = get_user_model()


def invitation(token="token-1", **fields) -> Invitation:
    fields.setdefault("expires_at", timezone.now() + timedelta(days=7))
    return baker.make(Invitation, token_hash=digest(token), **fields)


def post_json(client, name, body):
    return client.post(reverse(name), json.dumps(body), content_type="application/json")


class RegistrationTest(TestCase):
    def setUp(self):
        self.invitation = invitation()
        self.authenticator = SoftAuthenticator(RP_ID, ORIGIN)

    def post(self, name, body):
        return post_json(self.client, name, body)

    def options(self, token="token-1", username="ada"):
        return self.post("ithibati:registration_options", {"token": token, "username": username})

    def register(self, **options):
        created = self.authenticator.create(self.options(**options).json())
        return self.post("ithibati:registration", {"credential": created})

    def test_the_invitation_page_starts_a_registration(self):
        self.assertContains(self.client.get(reverse("ithibati:invite")), "data-passkey-register")

    def test_options_ask_for_a_discoverable_passkey(self):
        options = self.options().json()
        self.assertEqual(options["rp"]["id"], RP_ID)
        self.assertEqual(options["user"]["name"], "ada")
        self.assertEqual(options["authenticatorSelection"]["residentKey"], "required")
        self.assertEqual(options["authenticatorSelection"]["userVerification"], "preferred")
        self.assertEqual(options["attestation"], "none")
        # Without credProps the browser never reports whether the passkey is discoverable.
        self.assertEqual(options["extensions"], {"credProps": True})

    def test_an_unknown_expired_or_used_invitation_is_refused(self):
        invitation("expired", expires_at=timezone.now() - timedelta(seconds=1))
        invitation("used", accepted_at=timezone.now())
        for token in ("unknown", "expired", "used"):
            with self.subTest(token=token):
                response = self.options(token=token)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], "invitation_unknown")

    def test_the_user_model_normalises_the_username(self):
        expected = User.normalize_username("  Ada ")
        self.assertEqual(self.options(username="  Ada ").json()["user"]["name"], expected)
        self.register(username="  Ada ")
        self.assertTrue(User.objects.filter(username=expected).exists())

    def test_a_taken_or_invalid_username_is_refused(self):
        baker.make(User, username="taken")
        for username in ("taken", "", "no spaces"):
            with self.subTest(username=username):
                response = self.options(username=username)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["error"], "username_invalid")
                self.assertTrue(response.json()["messages"])

    def test_a_registration_creates_the_account_and_signs_it_in(self):
        response = self.register()
        self.assertEqual(response.status_code, 200)
        user = User.objects.get(username="ada")
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_staff)
        self.assertEqual(self.client.session[SESSION_KEY], str(user.pk))
        passkey = Passkey.objects.get(user=user)
        self.assertEqual(bytes(passkey.credential_id), self.authenticator.credential_id)
        self.assertEqual(bytes(passkey.user_handle), self.authenticator.user_handle)
        self.invitation.refresh_from_db()
        self.assertIsNotNone(self.invitation.accepted_at)

    def test_the_answer_carries_the_recovery_codes_once(self):
        codes = self.register().json()["recovery_codes"]
        self.assertEqual(len(codes), 12)
        stored = set(RecoveryCode.objects.values_list("code_hash", flat=True))
        self.assertEqual(stored, {digest(code) for code in codes})

    def test_an_admin_invitation_makes_an_administrator(self):
        self.invitation.grants_admin = True
        self.invitation.save()
        self.register()
        user = User.objects.get(username="ada")
        self.assertTrue(user.is_staff and user.is_superuser)

    def test_an_invitation_accepted_meanwhile_creates_nothing(self):
        created = self.authenticator.create(self.options().json())
        Invitation.objects.update(accepted_at=timezone.now())
        response = self.post("ithibati:registration", {"credential": created})
        self.assertEqual(response.json()["error"], "invitation_unknown")
        self.assertFalse(User.objects.filter(username="ada").exists())

    def test_a_passkey_without_a_resident_key_is_refused(self):
        created = self.authenticator.create(self.options().json())
        created["clientExtensionResults"] = {"credProps": {"rk": False}}
        response = self.post("ithibati:registration", {"credential": created})
        self.assertEqual(response.json()["error"], "passkey_refused")
        self.assertFalse(User.objects.filter(username="ada").exists())

    def test_a_browser_without_credprops_may_register(self):
        # No extension results say nothing about rk; only an explicit rk: false refuses.
        created = self.authenticator.create(self.options().json())
        created["clientExtensionResults"] = None
        response = self.post("ithibati:registration", {"credential": created})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(User.objects.filter(username="ada").exists())

    def test_a_failed_verification_creates_nothing(self):
        options = self.options().json()
        self.authenticator.origin = "https://phishing.example"
        response = self.post(
            "ithibati:registration", {"credential": self.authenticator.create(options)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exists())

    def test_a_registration_without_options_is_refused(self):
        created = self.authenticator.create({"challenge": "AAAA", "user": {"id": "AAAA"}})
        response = self.post("ithibati:registration", {"credential": created})
        self.assertEqual(response.status_code, 400)


class InvitePageTest(TestCase):
    def test_continue_loads_the_whole_page(self):
        # The signed-in page differs outside the swap target, so a boosted swap would not do.
        page = self.client.get(reverse("ithibati:invite")).content.decode()
        self.assertRegex(page, r'<a[^>]*data-continue[^>]*hx-boost="false"')
