# SPDX-License-Identifier: AGPL-3.0-or-later
"""The test authenticator must satisfy py_webauthn, or every other test proves nothing."""

import json

from django.test import SimpleTestCase
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)

from ithibati.tests.authenticator import SoftAuthenticator

RP_ID, ORIGIN = "testserver", "https://testserver"


class SoftAuthenticatorTest(SimpleTestCase):
    def test_registration_and_assertion_verify(self):
        authenticator = SoftAuthenticator(RP_ID, ORIGIN)
        options = generate_registration_options(rp_id=RP_ID, rp_name="Test", user_name="ada")
        registration = verify_registration_response(
            credential=authenticator.create(json.loads(options_to_json(options))),
            expected_challenge=options.challenge,
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
            require_user_verification=True,
        )
        self.assertEqual(registration.credential_id, authenticator.credential_id)

        request = generate_authentication_options(rp_id=RP_ID)
        assertion = verify_authentication_response(
            credential=authenticator.get(json.loads(options_to_json(request))),
            expected_challenge=request.challenge,
            expected_rp_id=RP_ID,
            expected_origin=ORIGIN,
            credential_public_key=registration.credential_public_key,
            credential_current_sign_count=0,
            require_user_verification=True,
        )
        self.assertEqual(assertion.new_sign_count, 1)
