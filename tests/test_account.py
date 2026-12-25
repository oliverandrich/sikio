# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import TestCase
from django.urls import reverse
from model_bakery import baker

from ithibati.models import Passkey, RecoveryCode
from sikio.models import StartView, Tag, User

SETTINGS = "/account/settings/"


class AccountLayoutTest(TestCase):
    def test_account_pages_of_a_member_show_the_sidebar_and_lead_back_to_their_parent(self):
        self.client.force_login(baker.make(User))
        parents = {
            reverse("ithibati:passkeys"): SETTINGS,
            reverse("ithibati:invitations"): SETTINGS,
            reverse("extensions"): SETTINGS,
            reverse("import-opml"): "/subscriptions/",
            reverse("transfer"): "/subscriptions/",
            SETTINGS: "/library/",
        }

        for path, parent in parents.items():
            with self.subTest(page=path):
                page = self.client.get(path)
                self.assertContains(page, 'id="view-inbox"')
                self.assertRegex(page.content.decode(), rf'id="page-back"\s+href="{parent}"')

    def test_no_list_is_the_place_of_an_account_page(self):
        self.client.force_login(baker.make(User))
        self.assertNotContains(self.client.get(SETTINGS), 'aria-current="page"')

    def test_the_sign_in_page_keeps_the_plain_layout(self):
        self.assertNotContains(self.client.get(reverse("ithibati:login")), 'id="sidebar"')

    def test_the_user_menu_leads_to_the_settings(self):
        self.client.force_login(baker.make(User))
        self.assertContains(self.client.get("/inbox/"), f'href="{SETTINGS}"')


class SettingsTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, start_view=StartView.QUEUE, play_on=True, locale="")
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        self.client.force_login(self.alice)

    def post(self, source: str, **fields):
        headers = {"HX-Request": "true", "HX-Source": f"select#{source}"}
        return self.client.post(SETTINGS, fields, headers=headers)

    def stored(self) -> User:
        return User.objects.get(pk=self.alice.pk)

    def test_a_change_saves_its_field_alone(self):
        # The other fields carry stale values, which must not overwrite newer ones.
        page = self.post("settings-start", start="inbox", locale="de", play_on="false")
        self.assertContains(page, "Saved.")
        user = self.stored()
        self.assertEqual((user.start_view, user.locale, user.play_on), ("inbox", "", True))

    def test_a_tag_as_start_page_sets_the_tag_and_a_list_clears_it(self):
        self.post("settings-start", start=f"tag-{self.tag.pk}")
        self.assertEqual(self.stored().start_tag, self.tag)
        self.post("settings-start", start="inbox")
        self.assertEqual((self.stored().start_tag, self.stored().start_view), (None, "inbox"))

    def test_play_on_saves_off_and_on(self):
        self.post("settings-play_on", play_on="false")
        self.assertFalse(self.stored().play_on)
        self.post("settings-play_on", play_on="true")
        self.assertTrue(self.stored().play_on)

    def test_a_new_language_loads_the_page_again(self):
        page = self.post("settings-locale", locale="de")
        self.assertEqual(self.stored().locale, "de")
        self.assertIn(SETTINGS, page["HX-Location"])

    def test_invalid_values_are_refused(self):
        other = baker.make(Tag)
        for source, fields in (
            ("settings-start", {"start": "history"}),
            ("settings-start", {"start": f"tag-{other.pk}"}),
            ("settings-locale", {"locale": "fr"}),
        ):
            with self.subTest(values=fields):
                # htmx swaps the answer into the status line, which says so.
                page = self.post(source, **fields)
                self.assertContains(page, "could not be saved", status_code=400)
                self.assertContains(page, 'id="settings-saved"', status_code=400)

        self.assertEqual(self.stored().start_view, StartView.QUEUE)

    def test_without_htmx_the_form_saves_every_field(self):
        self.client.post(SETTINGS, {"start": "inbox", "locale": "de", "play_on": "false"})
        user = self.stored()
        self.assertEqual((user.start_view, user.locale, user.play_on), ("inbox", "de", False))

    def test_the_accounts_language_wins_over_the_browsers(self):
        User.objects.filter(pk=self.alice.pk).update(locale="de")
        page = self.client.get(SETTINGS, headers={"Accept-Language": "en"})
        self.assertContains(page, "Einstellungen")

        User.objects.filter(pk=self.alice.pk).update(locale="")
        page = self.client.get(SETTINGS, headers={"Accept-Language": "de"})
        self.assertContains(page, "Einstellungen")

    def test_the_security_links_name_passkeys_and_codes_left(self):
        baker.make(Passkey, user=self.alice, _quantity=2)
        baker.make(RecoveryCode, user=self.alice, _quantity=3)
        page = self.client.get(SETTINGS)

        self.assertContains(page, f'href="{reverse("ithibati:passkeys")}"')
        self.assertContains(page, "3 left")
        self.assertNotContains(page, 'id="settings-admin"')

    def test_administrators_see_the_link_to_the_admin(self):
        self.assertNotContains(self.client.get("/inbox/"), 'id="menu-admin"')

        # Staff alone is no administrator.
        User.objects.filter(pk=self.alice.pk).update(is_staff=True)
        self.assertNotContains(self.client.get("/inbox/"), 'id="menu-admin"')

        User.objects.filter(pk=self.alice.pk).update(is_staff=True, is_superuser=True)
        self.assertContains(self.client.get(SETTINGS), 'id="settings-admin"')
        # The account menu leads there too, outside the boosted swap.
        self.assertRegex(
            self.client.get("/inbox/").content.decode(),
            r'id="menu-admin"\s+href="/admin/"\s+hx-boost="false"',
        )
