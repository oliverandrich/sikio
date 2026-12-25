# SPDX-License-Identifier: AGPL-3.0-or-later
from django.db import IntegrityError, transaction
from django.test import TestCase
from model_bakery import baker

from sikio.models import Entry, StartView, SubscriptionOrder, SubscriptionsShown, Tag, User


class PreferenceTest(TestCase):
    def test_defaults(self):
        user = baker.make(User)

        self.assertEqual(
            (
                user.play_on,
                user.start_view,
                user.start_tag,
                user.locale,
                user.subscriptions_shown,
                user.subscriptions_order,
            ),
            (True, StartView.QUEUE, None, "", SubscriptionsShown.ALL, SubscriptionOrder.NAME),
        )

    def test_deleting_the_start_tag_keeps_the_account(self):
        user = baker.make(User)
        tag = baker.make(Tag, user=user)
        user.start_tag = tag
        user.save()
        tag.delete()
        user.refresh_from_db()

        self.assertIsNone(user.start_tag)

    def test_choice_fields_refuse_other_values(self):
        user = baker.make(User)
        for field in ("start_view", "subscriptions_shown", "subscriptions_order", "locale"):
            with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                User.objects.filter(pk=user.pk).update(**{field: "other"})


class FavouritesAndSavedTest(TestCase):
    def test_an_account_stars_and_saves_entries(self):
        user, entry = baker.make(User), baker.make(Entry)
        user.favourites.add(entry)
        user.saved.add(entry)
        self.assertEqual(list(User.objects.filter(favourites=entry)), [user])
        self.assertEqual(list(User.objects.filter(saved=entry)), [user])

    def test_an_entry_is_starred_once(self):
        user, entry = baker.make(User), baker.make(Entry)
        user.favourites.add(entry)
        user.favourites.add(entry)
        self.assertEqual(user.favourites.count(), 1)
