# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import TestCase
from django.urls import reverse
from model_bakery import baker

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

MODELS = (Feed, Entry, BlockedEntry, Subscription, Tag, PlaybackState, User)


class AdminPagesTest(TestCase):
    def setUp(self):
        self.client.force_login(baker.make(User, is_staff=True, is_superuser=True))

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
