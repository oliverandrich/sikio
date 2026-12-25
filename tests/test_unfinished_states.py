# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every entry an account sees has a playback state, so library.tally() counts states alone."""

from typing import Any, cast

from django.test import TestCase
from model_bakery import baker

from sikio import library, playback
from sikio.feeds import store
from sikio.feeds.discovery import Found
from sikio.models import (
    Delivery,
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Subscription,
    User,
)
from tests.test_feeds_store import URL, entry, feed
from tests.utils import give_states


def unstated(user: User) -> list[str]:
    """The titles of entries the account sees without a playback state."""

    states = PlaybackState.objects.filter(user=user).values("entry")
    return sorted(library.visible(user).exclude(pk__in=states).values_list("title", flat=True))


class InvariantTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")


class DeliveryTest(InvariantTestCase):
    def test_every_delivery_leaves_new_entries_with_a_state(self):
        stored = store.store(feed(entry("old", title="Old")))
        for delivery in Delivery.values:
            user = baker.make(User, username=delivery)
            baker.make(Subscription, user=user, feed=stored.feed, delivery=delivery)

        # The subscriptions bypass subscribe(), so the present entry gets its state here.
        give_states()
        store.store(feed(entry("old", title="Old"), entry("two", title="Two")))

        for user in User.objects.exclude(pk=self.alice.pk):
            with self.subTest(user.get_username()):
                self.assertEqual(unstated(user), [])
                state = PlaybackState.objects.get(user=user, entry__external_id="two")
                expected = {"inbox": "new", "queue": "new", "skip": "archived"}
                self.assertEqual(state.status, expected[user.get_username()])

    def test_hidden_shorts_get_a_state_when_their_subscription_shows_them(self):
        stored = store.store(feed(entry("old")))
        user = baker.make(User, username="bob")
        subscription = baker.make(Subscription, user=user, feed=stored.feed, shorts=False)
        give_states()
        store.store(feed(entry("old"), entry("short", title="Short", short=True)))
        # A hidden Short gets no state, so it adds nothing to what tally() reads.
        self.assertFalse(PlaybackState.objects.filter(entry__external_id="short").exists())

        library.configure(
            user, subscription.pk, name="", delivery=Delivery.INBOX, shorts=True, tags=[]
        )
        self.assertEqual(unstated(user), [])

        state = PlaybackState.objects.get(user=user, entry__external_id="short")
        self.assertEqual((state.status, state.queue_rank), (PlaybackStatus.NEW, None))


class SubscribeTest(InvariantTestCase):
    def found(self) -> Found:
        return Found(feed(entry("one", title="One"), entry("two", title="Two")))

    def test_every_choice_of_present_entries_leaves_them_with_a_state(self):
        for existing in library.Existing.values:
            user = baker.make(User, username=existing)
            library.subscribe(user, self.found(), existing=existing)
            with self.subTest(existing):
                self.assertEqual(unstated(user), [])

        taken = PlaybackState.objects.filter(user__username="all", status=PlaybackStatus.NEW)
        self.assertEqual(taken.count(), 2)


class StarTest(InvariantTestCase):
    def test_a_starred_entry_of_another_feed_gets_a_state(self):
        other = baker.make(Feed, url="https://example.org/other.xml", kind=FeedKind.PODCAST)
        starred = baker.make(Entry, feed=other, title="Starred")

        # Saved before the states covered saved entries: reachable, but without a state.
        self.alice.saved.add(starred)
        playback.favourite(self.alice, starred.pk, starred=True)
        self.assertEqual(unstated(self.alice), [])

        state = PlaybackState.objects.get(user=self.alice, entry=starred)
        self.assertEqual(state.status, PlaybackStatus.NEW)


class SavedAndStarredTest(InvariantTestCase):
    def test_saving_or_starring_by_any_path_gives_a_state(self):
        other = baker.make(Feed, url="https://example.org/other.xml", kind=FeedKind.PODCAST)
        saved, starred = baker.make(Entry, feed=other, _quantity=2)

        # The admin and later save paths write the relation directly.
        self.alice.saved.add(saved)

        # The reverse side, as an admin form for an entry would write it.
        cast(Any, starred).favoured_by.add(self.alice)

        self.assertEqual(unstated(self.alice), [])


class UnsubscribeTest(InvariantTestCase):
    def test_leaving_drops_untouched_states_and_keeps_the_rest(self):
        stored = store.store(feed(entry("new"), entry("heard"), entry("starred"), entry("half")))
        subscription = baker.make(Subscription, user=self.alice, feed=stored.feed)
        give_states()
        states = PlaybackState.objects.filter(user=self.alice)
        states.filter(entry__external_id="heard").update(status=PlaybackStatus.HEARD)
        states.filter(entry__external_id="half").update(position=30)
        self.alice.favourites.add(Entry.objects.get(external_id="starred"))

        library.unsubscribe(self.alice, subscription.pk)
        kept = sorted(states.values_list("entry__external_id", flat=True))

        self.assertEqual(kept, ["half", "heard", "starred"])


class BackfillTest(InvariantTestCase):
    def test_the_migration_gives_unstated_visible_entries_a_new_state(self):
        followed = baker.make(Feed, url=URL, kind=FeedKind.PODCAST)
        baker.make(Subscription, user=self.alice, feed=followed, shorts=False)
        baker.make(Entry, feed=followed, title="New")
        baker.make(Entry, feed=followed, title="Short", short=True)
        heard = baker.make(Entry, feed=followed, title="Heard")
        PlaybackState.objects.create(user=self.alice, entry=heard, status=PlaybackStatus.HEARD)

        other = baker.make(Feed, url="https://example.org/other.xml", kind=FeedKind.PODCAST)
        self.alice.saved.add(baker.make(Entry, feed=other, title="Saved"))
        self.alice.favourites.add(baker.make(Entry, feed=other, title="Starred"))
        baker.make(Entry, feed=other, title="Elsewhere")
        give_states()
        self.assertEqual(unstated(self.alice), [])

        new = PlaybackState.objects.filter(user=self.alice, status=PlaybackStatus.NEW)
        titles = sorted(new.values_list("entry__title", flat=True))
        # The subscription hides Shorts, so the Short gets no state.
        self.assertEqual(titles, ["New", "Saved", "Starred"])
        self.assertEqual(PlaybackState.objects.get(entry=heard).status, PlaybackStatus.HEARD)

        give_states()
        self.assertEqual(new.count(), 3)
