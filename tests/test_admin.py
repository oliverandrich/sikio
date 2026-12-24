# SPDX-License-Identifier: AGPL-3.0-or-later
import contextlib

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from model_bakery import baker

from tests.utils import addressed, sign_in_as_admin
from sikio.models import (
    BlockedEntry,
    Entry,
    Feed,
    PlaybackState,
    Platforms,
    Subscription,
    Tag,
    User,
)

MODELS = (Feed, Entry, BlockedEntry, Subscription, Tag, PlaybackState)


class AdminNameTest(TestCase):
    def test_the_admin_carries_sikios_name(self):
        sign_in_as_admin(self.client, baker.make(User, is_staff=True, is_superuser=True))
        for language, name in (("en", "Sikio administration"), ("de", "Sikio-Verwaltung")):
            with self.subTest(language):
                page = self.client.get("/admin/", headers={"accept-language": language})
                self.assertContains(page, f'<a href="/admin/">{name}</a>')
                self.assertContains(page, f"| {name}</title>")


class AdminPagesTest(TestCase):
    def setUp(self):
        sign_in_as_admin(self.client, baker.make(User, is_staff=True, is_superuser=True))

    def test_every_model_has_a_list_an_add_and_a_change_page(self):
        for model in MODELS:
            name = f"admin:sikio_{model._meta.model_name}"
            item = baker.make(model)
            for url in (
                reverse(f"{name}_changelist"),
                reverse(f"{name}_add"),
                reverse(f"{name}_change", args=[item.pk]),
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)

    def test_the_user_list_and_change_pages_open(self):
        user = baker.make(User)
        for url in (
            reverse("admin:sikio_user_changelist"),
            reverse("admin:sikio_user_change", args=[user.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_the_admin_adds_no_accounts(self):
        # Accounts join through an invitation; an account added here would have no passkey.
        add = reverse("admin:sikio_user_add")
        self.assertEqual(self.client.get(add).status_code, 403)
        for mode in (contextlib.nullcontext, addressed):
            with self.subTest(mode=mode.__name__), mode():
                self.assertEqual(self.client.post(add, {"username": ""}).status_code, 403)

    def test_the_user_page_shows_the_preferences(self):
        user = baker.make(User)
        page = self.client.get(reverse("admin:sikio_user_change", args=[user.pk]))
        for field in ("play_on", "start_view", "start_tag", "locale", "favourites", "saved"):
            self.assertContains(page, f'name="{field}"')

    def test_platforms_are_one_row_that_cannot_be_added_or_deleted(self):
        platforms = Platforms.load()
        change = reverse("admin:sikio_platforms_change", args=[platforms.pk])
        self.assertEqual(self.client.get(change).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:sikio_platforms_add")).status_code, 403)
        delete = reverse("admin:sikio_platforms_delete", args=[platforms.pk])
        self.assertEqual(self.client.get(delete).status_code, 403)


class LastAdministratorTest(TestCase):
    def setUp(self):
        self.admin = baker.make(User, is_staff=True, is_superuser=True)

    def test_the_last_administrator_keeps_the_role(self):
        for field in ("is_superuser", "is_staff", "is_active"):
            with self.subTest(field=field):
                setattr(self.admin, field, False)
                with self.assertRaises(ValidationError):
                    self.admin.full_clean(exclude=["password"])
                self.admin.refresh_from_db()

    def test_with_a_second_administrator_one_may_step_down(self):
        baker.make(User, is_staff=True, is_superuser=True)
        self.admin.is_superuser = False
        self.admin.full_clean(exclude=["password"])

    def test_members_are_unaffected(self):
        member = baker.make(User)
        member.is_active = False
        member.full_clean(exclude=["password"])


class DeleteOwnAccountTest(TestCase):
    def setUp(self):
        self.admin = baker.make(User, is_staff=True, is_superuser=True)
        sign_in_as_admin(self.client, self.admin)

    def test_an_administrator_cannot_delete_the_own_account(self):
        response = self.client.get(reverse("admin:sikio_user_delete", args=[self.admin.pk]))
        self.assertEqual(response.status_code, 403)

    def test_nor_through_the_bulk_action(self):
        self.client.post(
            reverse("admin:sikio_user_changelist"),
            {"action": "delete_selected", "_selected_action": [self.admin.pk], "post": "yes"},
        )
        self.assertTrue(User.objects.filter(pk=self.admin.pk).exists())

    def test_another_account_can_be_deleted(self):
        member = baker.make(User)
        self.client.post(reverse("admin:sikio_user_delete", args=[member.pk]), {"post": "yes"})
        self.assertFalse(User.objects.filter(pk=member.pk).exists())
