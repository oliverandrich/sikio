# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib.admin import helpers
from django.test import TestCase
from django.urls import reverse
from model_bakery import baker

from sikio.feeds import store
from sikio.models import BlockedEntry, Entry, Feed, PlaybackState, Subscription, User
from tests.test_feeds_store import URL, entry, feed
from tests.utils import sign_in_as_admin


class RemovalTestCase(TestCase):
    def setUp(self):
        self.admin = baker.make(User, username="admin", is_staff=True, is_superuser=True)
        self.alice = baker.make(User, username="alice")
        stored = store.store(feed(entry("one"), entry("two"), entry("three")))
        self.feed = stored.feed
        baker.make(Subscription, user=self.alice, feed=self.feed)
        self.one = Entry.objects.get(feed=self.feed, external_id="one")
        self.two = Entry.objects.get(feed=self.feed, external_id="two")
        PlaybackState.objects.create(user=self.alice, entry=self.one, queue_rank=1)
        self.alice.favourites.add(self.one)

    def blocked(self) -> set[str]:
        return set(BlockedEntry.objects.values_list("external_id", flat=True))


class RemoveEntriesTest(RemovalTestCase):
    def test_removed_entries_go_with_their_states_and_stay_blocked(self):
        store.remove_entries(Entry.objects.filter(pk__in=[self.one.pk, self.two.pk]))
        self.assertEqual(self.blocked(), {"one", "two"})
        self.assertEqual(list(Entry.objects.values_list("external_id", flat=True)), ["three"])
        self.assertFalse(PlaybackState.objects.exists())
        self.assertFalse(self.alice.favourites.exists())

    def test_a_refresh_does_not_bring_a_removed_entry_back(self):
        store.remove_entries(Entry.objects.filter(pk=self.one.pk))
        store.store(feed(entry("one"), entry("two"), entry("three"), entry("four")))
        stored = set(Entry.objects.values_list("external_id", flat=True))
        self.assertEqual(stored, {"two", "three", "four"})

    def test_an_existing_block_stays_single(self):
        BlockedEntry.objects.create(feed=self.feed, external_id="one")
        store.remove_entries(Entry.objects.filter(pk=self.one.pk))
        self.assertEqual(BlockedEntry.objects.count(), 1)


class AdminRemovalTest(RemovalTestCase):
    def setUp(self):
        super().setUp()
        sign_in_as_admin(self.client, self.admin)

    def test_deleting_an_entry_in_the_admin_blocks_it(self):
        url = reverse("admin:sikio_entry_delete", args=[self.one.pk])
        page = self.client.get(url)
        self.assertContains(page, "A refresh does not bring")

        self.client.post(url, {"post": "yes"})
        self.assertEqual(self.blocked(), {"one"})
        self.assertFalse(Entry.objects.filter(pk=self.one.pk).exists())

    def test_the_bulk_delete_blocks_every_entry(self):
        url = reverse("admin:sikio_entry_changelist")
        selected = {
            "action": "delete_selected",
            helpers.ACTION_CHECKBOX_NAME: [self.one.pk, self.two.pk],
        }
        self.assertContains(self.client.post(url, selected), "A refresh does not bring them back.")

        self.client.post(url, selected | {"post": "yes"})
        self.assertEqual(self.blocked(), {"one", "two"})

    def test_deleting_a_feed_takes_its_subscriptions_and_states(self):
        self.client.post(reverse("admin:sikio_feed_delete", args=[self.feed.pk]), {"post": "yes"})
        self.assertFalse(Feed.objects.filter(url=URL).exists())
        self.assertFalse(Subscription.objects.exists())
        self.assertFalse(PlaybackState.objects.exists())

    def test_a_feed_page_links_its_blocked_entries(self):
        store.remove_entries(Entry.objects.filter(pk=self.one.pk))
        page = self.client.get(reverse("admin:sikio_feed_change", args=[self.feed.pk]))
        listing = reverse("admin:sikio_blockedentry_changelist")
        self.assertContains(page, f'href="{listing}?feed__id__exact={self.feed.pk}"')
