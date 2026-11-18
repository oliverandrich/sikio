# SPDX-License-Identifier: AGPL-3.0-or-later
import json

from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError
from django.test import RequestFactory, TestCase
from model_bakery import baker
from webauthn import generate_authentication_options, options_to_json

from ithibati.models import Passkey
from ithibati.tests.authenticator import SoftAuthenticator

RP_ID, ORIGIN = "testserver", "https://testserver"


def enrol(user) -> SoftAuthenticator:
    """A passkey of `user` as if registered, and the authenticator that holds its key."""
    authenticator = SoftAuthenticator(RP_ID, ORIGIN, user_handle=b"handle-" + str(user.pk).encode())
    baker.make(
        Passkey,
        user=user,
        credential_id=authenticator.credential_id,
        public_key=authenticator.cose_public_key,
        user_handle=authenticator.user_handle,
    )
    return authenticator


def sign_in(authenticator: SoftAuthenticator, **overrides):
    options = generate_authentication_options(rp_id=RP_ID)
    credential = authenticator.get(json.loads(options_to_json(options)))
    challenge = overrides.pop("challenge", options.challenge)
    return authenticate(
        RequestFactory().post("/"), credential=credential, challenge=challenge, **overrides
    )


class PasskeyBackendTest(TestCase):
    def setUp(self):
        self.user = baker.make(get_user_model())
        self.authenticator = enrol(self.user)

    def test_a_valid_assertion_signs_the_account_in(self):
        self.assertEqual(sign_in(self.authenticator), self.user)

    def test_a_sign_in_records_use_and_counter(self):
        sign_in(self.authenticator)
        passkey = Passkey.objects.get(user=self.user)
        self.assertEqual(passkey.sign_count, 1)
        self.assertIsNotNone(passkey.last_used_at)

    def test_another_challenge_is_refused(self):
        self.assertIsNone(sign_in(self.authenticator, challenge=b"not the challenge"))

    def test_an_unknown_passkey_is_refused(self):
        stranger = SoftAuthenticator(RP_ID, ORIGIN)
        self.assertIsNone(sign_in(stranger))

    def test_another_origin_is_refused(self):
        self.authenticator.origin = "https://phishing.example"
        self.assertIsNone(sign_in(self.authenticator))

    def test_a_user_handle_of_another_account_is_refused(self):
        self.authenticator.user_handle = b"someone else"
        self.assertIsNone(sign_in(self.authenticator))

    def test_an_inactive_account_is_refused(self):
        self.user.is_active = False
        self.user.save()
        self.assertIsNone(sign_in(self.authenticator))

    def test_malformed_input_is_refused(self):
        request = RequestFactory().post("/")
        for credential in ({}, "not json", {"rawId": "!!", "response": {}}):
            with self.subTest(credential=credential):
                self.assertIsNone(authenticate(request, credential=credential, challenge=b"x"))

    def test_other_credentials_are_left_to_other_backends(self):
        self.assertIsNone(authenticate(RequestFactory().post("/"), username="u", password="p"))


class PasskeyModelTest(TestCase):
    def test_a_credential_belongs_to_one_passkey(self):
        passkey = baker.make(Passkey, credential_id=b"same")
        with self.assertRaises(IntegrityError):
            baker.make(Passkey, user=passkey.user, credential_id=b"same")

    def test_passkeys_go_with_their_account(self):
        passkey = baker.make(Passkey)
        passkey.user.delete()
        self.assertFalse(Passkey.objects.filter(pk=passkey.pk).exists())
