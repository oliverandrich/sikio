# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta
from unittest import mock
from urllib.parse import urlencode

from django.test import TestCase
from django.urls import set_script_prefix
from django.utils import timezone
from model_bakery import baker

from ithibati import confirmation
from sikio import extensions
from sikio.models import ExtensionToken, User
from tests.utils import (
    FIREFOX,
    TAB,
    VERIFIER,
    challenge,
    connect_url,
    fragment,
    query,
    sign_in_as_admin,
)


class ConnectPageTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def confirm(self):
        sign_in_as_admin(self.client, self.alice)

    def post(self, url: str, action: str):
        return self.client.post(url, {"action": action}, headers={"HX-Request": "true"})

    def test_a_confirmed_account_connects_and_the_extension_gets_a_code(self):
        self.confirm()
        page = self.client.get(connect_url())
        self.assertContains(page, "Sikio for Firefox")
        self.assertContains(page, 'id="extension-connect"')

        answer = self.post(connect_url(), "connect")
        target = answer["HX-Redirect"]
        self.assertTrue(target.startswith(FIREFOX + "?"))

        sent = query(target)
        self.assertEqual(sent["state"], "s1")
        self.assertEqual(
            extensions.authenticate(extensions.exchange(sent["code"], VERIFIER, FIREFOX) or ""),
            self.alice,
        )
        self.assertEqual(ExtensionToken.objects.get().label, "Sikio for Firefox")

    def test_a_tab_gets_the_code_in_the_fragment_of_sikios_own_page(self):
        self.confirm()
        url = connect_url(redirect_uri=TAB)
        target = self.post(url, "connect")["HX-Redirect"]
        self.assertTrue(target.startswith(TAB + "#"))

        sent = fragment(target)
        self.assertEqual(sent["state"], "s1")

        token = extensions.exchange(sent["code"], VERIFIER, TAB)
        self.assertEqual(extensions.authenticate(token or ""), self.alice)
        self.assertEqual(
            fragment(self.post(url, "decline")["HX-Redirect"]),
            {"error": "access_denied", "state": "s1"},
        )

    def test_a_tab_on_an_instance_under_a_path_gets_the_code_there(self):
        self.confirm()
        tab = "https://testserver/sikio/extension/connected"

        # The server's handler sets the prefix from SCRIPT_NAME; the test client does not.
        set_script_prefix("/sikio/")
        self.addCleanup(set_script_prefix, "/")
        answer = self.client.post(
            connect_url(redirect_uri=tab),
            {"action": "connect"},
            headers={"HX-Request": "true"},
            SCRIPT_NAME="/sikio",
        )

        self.assertTrue(answer["HX-Redirect"].startswith(tab + "#"))

    # Outside DEBUG, Sikio reads the scheme from the proxy; in DEBUG it sees http.
    def test_the_tabs_address_follows_site_url_not_the_requests_scheme(self):
        self.confirm()
        url = connect_url(redirect_uri=TAB.replace("https", "http"))
        self.assertContains(self.client.get(url), "Its sign-in address is not an extension")

    def test_sikios_page_on_another_host_is_foreign(self):
        self.confirm()
        url = connect_url(redirect_uri=TAB.replace("testserver", "example.org"))
        self.assertContains(self.client.get(url), "Its sign-in address is not an extension")
        self.assertNotIn("HX-Redirect", self.post(url, "connect"))

    def test_the_tabs_page_asks_to_close_it(self):
        self.assertContains(self.client.get("/extension/connected"), "You can close this tab.")

    def test_declining_sends_access_denied_back(self):
        self.confirm()
        answer = self.post(connect_url(), "decline")
        self.assertEqual(query(answer["HX-Redirect"]), {"error": "access_denied", "state": "s1"})

    def test_a_signed_in_account_confirms_first(self):
        self.client.force_login(self.alice)
        page = self.client.get(connect_url())
        self.assertContains(page, confirmation.confirm_url(connect_url()).replace("&", "&amp;"))
        self.assertNotContains(page, 'id="extension-connect"')

        answer = self.post(connect_url(), "connect")
        self.assertNotIn("HX-Redirect", answer)
        self.assertContains(answer, 'id="extension-confirm"')

    def test_a_signed_out_visitor_is_offered_the_sign_in(self):
        page = self.client.get(connect_url())
        sign_in = "/extension/sign-in/?" + urlencode({"return": connect_url()})
        self.assertContains(page, sign_in.replace("&", "&amp;"))
        self.assertNotIn("HX-Redirect", self.post(connect_url(), "connect"))

    def test_a_foreign_redirect_uri_gets_no_redirect_at_all(self):
        self.confirm()
        url = connect_url(redirect_uri="https://example.org/")

        self.assertContains(self.client.get(url), "Its sign-in address is not an extension")
        for action in ("connect", "decline"):
            with self.subTest(action=action):
                self.assertNotIn("HX-Redirect", self.post(url, action))

    def test_a_bad_challenge_goes_back_with_invalid_request(self):
        self.confirm()
        url = connect_url(code_challenge="short")

        self.assertContains(self.client.get(url), "Its request is incomplete")
        self.assertNotIn("HX-Redirect", self.post(url, "connect"))
        self.assertEqual(
            query(self.post(url, "decline")["HX-Redirect"]),
            {"error": "invalid_request", "state": "s1"},
        )


class SignInReturnTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def remember(self):
        return self.client.get("/extension/sign-in/", {"return": connect_url()})

    def test_signing_in_from_the_page_confirms_the_connection(self):
        answer = self.remember()
        self.assertRedirects(
            answer, "/login/?" + urlencode({"next": connect_url()}), fetch_redirect_response=False
        )

        self.client.force_login(self.alice)
        self.assertContains(self.client.get(connect_url()), 'id="extension-connect"')

    def test_it_confirms_nothing_else(self):
        self.remember()
        self.client.force_login(self.alice)
        self.client.get(connect_url())
        request = mock.Mock(session=self.client.session, user=self.alice)
        self.assertFalse(confirmation.is_recent(request))

    def test_a_sign_in_before_the_click_or_long_after_it_does_not_count(self):
        self.client.force_login(self.alice)
        self.remember()

        self.assertNotContains(self.client.get(connect_url()), 'id="extension-connect"')

        self.client.logout()
        self.remember()
        later = timezone.now() + timedelta(minutes=11)
        with mock.patch.object(timezone, "now", return_value=later):
            self.client.force_login(self.alice)
            self.assertNotContains(self.client.get(connect_url()), 'id="extension-connect"')

    def test_a_sign_in_on_another_device_confirms_no_session_that_clicked(self):
        self.client.force_login(self.alice)
        self.remember()
        elsewhere = self.client_class()
        elsewhere.force_login(self.alice)
        self.assertNotContains(self.client.get(connect_url()), 'id="extension-connect"')

    def test_the_confirmation_belongs_to_the_account_that_signed_in(self):
        self.client.force_login(self.alice)
        session = self.client.session
        session[extensions.CONFIRMED_KEY] = {
            "user": baker.make(User).pk,
            "at": timezone.now().timestamp(),
        }
        session.save()

        self.assertNotContains(self.client.get(connect_url()), 'id="extension-connect"')

    def test_only_the_connect_page_is_remembered(self):
        for path in (
            "/account/settings/",
            "https://example.org/extension/connect",
            "/extension/connect?" + "x" * 1000,
        ):
            with self.subTest(path=path[:40]):
                self.assertEqual(
                    self.client.get("/extension/sign-in/", {"return": path}).status_code, 404
                )


class ExtensionsPageTest(TestCase):
    PAGE = "/account/extensions/"

    def setUp(self):
        self.alice = baker.make(User)
        self.client.force_login(self.alice)

    def connect(self, user: User, client: str) -> ExtensionToken:
        code = extensions.authorize(user, FIREFOX, challenge(), client)
        extensions.exchange(code, VERIFIER, FIREFOX)
        return ExtensionToken.objects.get(user=user, label=client)

    def test_the_page_lists_the_accounts_extensions_and_disconnects_one(self):
        mine = self.connect(self.alice, "Sikio for Firefox")
        self.connect(baker.make(User), "Theirs")
        page = self.client.get(self.PAGE)
        self.assertContains(page, "Sikio for Firefox")
        self.assertNotContains(page, "Theirs")

        page = self.client.post(f"{self.PAGE}{mine.pk}/disconnect/", follow=True)
        self.assertContains(page, "No browser extension is connected.")
        self.assertFalse(ExtensionToken.objects.filter(pk=mine.pk).exists())

    def test_another_accounts_extension_stays(self):
        theirs = self.connect(baker.make(User), "Theirs")
        answer = self.client.post(f"{self.PAGE}{theirs.pk}/disconnect/")
        self.assertEqual(answer.status_code, 404)
        self.assertTrue(ExtensionToken.objects.filter(pk=theirs.pk).exists())

    def test_the_settings_lead_here(self):
        self.assertContains(self.client.get("/account/settings/"), f'href="{self.PAGE}"')
