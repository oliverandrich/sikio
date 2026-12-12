# SPDX-License-Identifier: AGPL-3.0-or-later
import re

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from model_bakery import baker

from ithibati.tests.utils import sign_in_confirmed

# A project may rename the header and keep the token in the session instead of a cookie.
CUSTOM = {"CSRF_HEADER_NAME": "HTTP_X_PROJECT_CSRF", "CSRF_USE_SESSIONS": True}


def csrf_attributes(page) -> tuple[str, str]:
    html = page.content.decode()
    header = re.search(r'data-csrf-header="([^"]+)"', html)
    token = re.search(r'data-csrf-token="([^"]+)"', html)
    assert header and token, "the page names no CSRF header and token"
    return header[1], token[1]


@override_settings(**CUSTOM)
class CsrfAttributesTest(TestCase):
    def test_the_passkey_elements_name_the_configured_header_and_a_token(self):
        user = baker.make(get_user_model())
        signed_in = Client()
        sign_in_confirmed(signed_in, user)
        pages = [
            (Client(), "ithibati:login"),
            (Client(), "ithibati:invite"),
            (signed_in, "ithibati:confirm"),
            (signed_in, "ithibati:passkeys"),
        ]
        for client, name in pages:
            with self.subTest(name):
                page = client.get(reverse(name))
                header, token = csrf_attributes(page)
                self.assertEqual(header, "X-PROJECT-CSRF")
                self.assertTrue(token)

    def test_the_rendered_token_passes_the_csrf_check(self):
        client = Client(enforce_csrf_checks=True)
        header, token = csrf_attributes(client.get(reverse("ithibati:login")))
        url = reverse("ithibati:authentication_options")
        self.assertEqual(client.post(url, "{}", content_type="application/json").status_code, 403)
        response = client.post(url, "{}", content_type="application/json", headers={header: token})
        self.assertEqual(response.status_code, 200)
