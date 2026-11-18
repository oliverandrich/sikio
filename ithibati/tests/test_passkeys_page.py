# SPDX-License-Identifier: AGPL-3.0-or-later
import json

from django.contrib.auth import authenticate, get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker
from webauthn import generate_authentication_options, options_to_json
from webauthn.helpers import bytes_to_base64url

from ithibati import confirmation
from ithibati.models import Passkey
from ithibati.tests.authenticator import SoftAuthenticator
from ithibati.tests.test_backend import ORIGIN, RP_ID, enrol

User = get_user_model()


class PasskeysPageTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.authenticator = enrol(self.user)
        self.passkey = Passkey.objects.get(user=self.user)
        self.client.force_login(self.user)

    def confirmed(self):
        session = self.client.session
        session[confirmation.KEY] = {"user": self.user.pk, "at": timezone.now().timestamp()}
        session.save()

    def post_json(self, name, body):
        return self.client.post(reverse(name), json.dumps(body), content_type="application/json")

    def test_lists_the_account_s_passkeys(self):
        self.passkey.label = "Laptop"
        self.passkey.save()
        baker.make(Passkey, label="Someone else's")
        page = self.client.get(reverse("ithibati:passkeys"))
        self.assertContains(page, "Laptop")
        self.assertNotContains(page, "Someone else")

    def test_rename(self):
        self.client.post(
            reverse("ithibati:rename_passkey", args=[self.passkey.pk]), {"label": "Phone"}
        )
        self.passkey.refresh_from_db()
        self.assertEqual(self.passkey.label, "Phone")

    def test_another_account_s_passkey_is_out_of_reach(self):
        other = baker.make(Passkey)
        self.assertEqual(
            self.client.post(
                reverse("ithibati:rename_passkey", args=[other.pk]), {"label": "x"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(reverse("ithibati:delete_passkey", args=[other.pk])).status_code, 404
        )
        self.assertTrue(Passkey.objects.filter(pk=other.pk).exists())

    def test_delete_one_of_two(self):
        enrol(self.user)
        self.client.post(reverse("ithibati:delete_passkey", args=[self.passkey.pk]))
        self.assertEqual(Passkey.objects.filter(user=self.user).count(), 1)

    def test_the_last_passkey_stays(self):
        response = self.client.post(reverse("ithibati:delete_passkey", args=[self.passkey.pk]))
        self.assertContains(response, "last passkey")
        self.assertTrue(Passkey.objects.filter(pk=self.passkey.pk).exists())

    def test_adding_needs_a_recent_confirmation(self):
        response = self.post_json("ithibati:add_passkey_options", {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json(),
            {
                "error": "confirmation_required",
                "redirect": "/account/confirm/?next=/account/passkeys/",
            },
        )

    def test_options_keep_the_account_s_handle_and_exclude_its_passkeys(self):
        self.confirmed()
        options = self.post_json("ithibati:add_passkey_options", {}).json()
        self.assertEqual(options["user"]["id"], bytes_to_base64url(bytes(self.passkey.user_handle)))
        self.assertEqual(options["user"]["name"], self.user.username)
        self.assertEqual(
            [c["id"] for c in options["excludeCredentials"]],
            [bytes_to_base64url(bytes(self.passkey.credential_id))],
        )
        self.assertEqual(options["extensions"], {"credProps": True})

    def test_an_added_passkey_signs_in(self):
        self.confirmed()
        options = self.post_json("ithibati:add_passkey_options", {}).json()
        new = SoftAuthenticator(RP_ID, ORIGIN)
        response = self.post_json("ithibati:add_passkey", {"credential": new.create(options)})
        self.assertEqual(response.json(), {"redirect": reverse("ithibati:passkeys")})
        self.assertEqual(Passkey.objects.filter(user=self.user).count(), 2)
        request_options = generate_authentication_options(rp_id=RP_ID)
        credential = new.get(json.loads(options_to_json(request_options)))
        user = authenticate(
            RequestFactory().post("/"), credential=credential, challenge=request_options.challenge
        )
        self.assertEqual(user, self.user)

    def test_adding_without_confirmation_is_refused_at_the_end_too(self):
        self.confirmed()
        options = self.post_json("ithibati:add_passkey_options", {}).json()
        session = self.client.session
        del session[confirmation.KEY]
        session.save()
        response = self.post_json(
            "ithibati:add_passkey", {"credential": SoftAuthenticator(RP_ID, ORIGIN).create(options)}
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Passkey.objects.filter(user=self.user).count(), 1)

    def test_a_passkey_cannot_be_added_twice(self):
        self.confirmed()
        options = self.post_json("ithibati:add_passkey_options", {}).json()
        # The same authenticator again, which a browser would prevent through excludeCredentials.
        response = self.post_json(
            "ithibati:add_passkey", {"credential": self.authenticator.create(options)}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Passkey.objects.filter(user=self.user).count(), 1)


class RenameRefusedTest(TestCase):
    def test_an_invalid_name_says_so_and_keeps_the_old_one(self):
        user = baker.make(User)
        enrol(user)
        passkey = Passkey.objects.get(user=user)
        self.client.force_login(user)
        response = self.client.post(
            reverse("ithibati:rename_passkey", args=[passkey.pk]), {"label": "x" * 101}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'role="alert"')
        passkey.refresh_from_db()
        self.assertEqual(passkey.label, "")
