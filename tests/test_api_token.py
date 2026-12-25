# SPDX-License-Identifier: AGPL-3.0-or-later
from django.http import JsonResponse
from django.test import TestCase, override_settings
from django.urls import path
from model_bakery import baker

from sikio import api, extensions
from sikio.models import User
from tests.utils import FIREFOX, VERIFIER, challenge


@api.extension_api
def whoami(request):
    return JsonResponse({"username": request.user.username})


urlpatterns = [path("whoami", whoami)]


class TokenTest(TestCase):
    URL = "/api/v1/token"

    def setUp(self):
        self.alice = baker.make(User)
        self.code = extensions.authorize(self.alice, FIREFOX, challenge(), "Sikio")
        # The extension sends no CSRF token; the code and the verifier prove the connection.
        self.client = self.client_class(enforce_csrf_checks=True)

    def exchange(self, body):
        return self.client.post(self.URL, body, content_type="application/json")

    def test_a_code_and_its_verifier_give_a_token(self):
        answer = self.exchange(
            {"code": self.code, "code_verifier": VERIFIER, "redirect_uri": FIREFOX}
        )

        self.assertEqual(answer.status_code, 200)
        self.assertIn("no-store", answer["Cache-Control"])
        self.assertEqual(extensions.authenticate(answer.json()["token"]), self.alice)

    def test_anything_else_is_an_invalid_grant(self):
        for body in (
            {"code": self.code, "code_verifier": "w" * 64, "redirect_uri": FIREFOX},
            {"code": self.code, "code_verifier": VERIFIER},
            {"code": ["x"], "code_verifier": VERIFIER, "redirect_uri": FIREFOX},
            ["not", "an", "object"],
            '{"code": "\\ud800", "code_verifier": "x", "redirect_uri": "x"}',
            "not json",
        ):
            with self.subTest(body=str(body)[:40]):
                answer = self.exchange(body)
                self.assertEqual(answer.status_code, 400)
                self.assertEqual(answer.json(), {"error": "invalid_grant"})

    def test_only_post_is_allowed(self):
        self.assertEqual(self.client.get(self.URL).status_code, 405)


@override_settings(ROOT_URLCONF="tests.test_api_token")
class BearerTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        code = extensions.authorize(self.alice, FIREFOX, challenge(), None)
        token = extensions.exchange(code, VERIFIER, FIREFOX)
        assert token
        self.token = token

    def test_a_valid_token_names_the_account_in_any_case_of_the_scheme(self):
        for scheme in ("Bearer", "bearer", "BEARER"):
            with self.subTest(scheme=scheme):
                answer = self.client.get(
                    "/whoami", headers={"Authorization": f"{scheme} {self.token}"}
                )
                self.assertEqual(answer.json(), {"username": "alice"})

    def test_a_missing_or_unknown_token_is_refused(self):
        for header in ({}, {"Authorization": "Bearer nope"}, {"Authorization": self.token}):
            with self.subTest(header=list(header.values())[:1]):
                answer = self.client.get("/whoami", headers=header)
                self.assertEqual(answer.status_code, 401)
                self.assertEqual(answer["WWW-Authenticate"], "Bearer")
                self.assertEqual(answer.json(), {"error": "invalid_token"})

    def test_a_session_alone_is_no_token(self):
        self.client.force_login(self.alice)
        self.assertEqual(self.client.get("/whoami").status_code, 401)
