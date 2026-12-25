# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.test import TestCase
from model_bakery import baker

from sikio import library
from sikio.feeds.discovery import Found
from sikio.feeds.parser import FeedKind, ParsedFeed
from sikio.models import (
    Delivery,
    Entry,
    Feed,
    PlaybackState,
    PlaybackStatus,
    Platforms,
    Subscription,
    Tag,
    User,
)

START = datetime(2026, 9, 1, 12, tzinfo=UTC)
URL = "https://example.org/feed.xml"


class SubscriptionTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.bob = baker.make(User, username="bob")
        self.feed = baker.make(Feed, title="Small Hours", url=URL, kind=FeedKind.PODCAST)

    def episode(self, title: str, days: float | None, **fields) -> Entry:
        published = None if days is None else START + timedelta(days=days)
        return baker.make(Entry, feed=self.feed, title=title, published_at=published, **fields)

    def found(self, kind: FeedKind = FeedKind.PODCAST) -> Found:
        # The feed holds no further entries, so the store adds nothing to the present ones.
        icon = "https://img.example.org/show.jpg"
        return Found(ParsedFeed(url=URL, title="Small Hours", kind=kind, icon_url=icon))

    def subscribe(self, user: User | None = None, **options) -> Subscription:
        subscription, _ = library.subscribe(user or self.alice, self.found(), **options)
        return subscription

    def states(self, user: User | None = None) -> dict[str, tuple]:
        rows = PlaybackState.objects.filter(user=user or self.alice).select_related("entry")
        return {row.entry.title: (row.status, row.queue_rank) for row in rows}


class SubscribeTest(SubscriptionTestCase):
    def setUp(self):
        super().setUp()
        self.old = self.episode("Old", 1)
        self.newest = self.episode("Newest", 3)
        self.middle = self.episode("Middle", 2)

    def test_the_newest_entry_stays_new_and_the_others_are_archived(self):
        subscription = self.subscribe()
        self.assertEqual((subscription.user, subscription.feed), (self.alice, self.feed))
        self.assertEqual(
            self.states(),
            {
                "Old": (PlaybackStatus.ARCHIVED, None),
                "Middle": (PlaybackStatus.ARCHIVED, None),
                "Newest": (PlaybackStatus.NEW, None),
            },
        )

        archived = PlaybackState.objects.filter(user=self.alice, status="archived").first()
        assert archived
        self.assertIsNotNone(archived.completed_at)

    def test_all_entries_stay_new(self):
        self.subscribe(existing="all")
        new = (PlaybackStatus.NEW, None)
        self.assertEqual(self.states(), {"Old": new, "Middle": new, "Newest": new})

    def test_no_entry_stays_new(self):
        self.subscribe(existing="none")
        self.assertEqual(
            {status for status, _ in self.states().values()}, {PlaybackStatus.ARCHIVED}
        )
        self.assertEqual(len(self.states()), 3)

    def test_the_queue_takes_the_entries_oldest_first_after_its_own(self):
        other = baker.make(Entry)
        PlaybackState.objects.create(user=self.alice, entry=other, queue_rank=4)
        self.subscribe(existing="all", delivery=Delivery.QUEUE)
        new = PlaybackStatus.NEW

        self.assertEqual(
            {title: state for title, state in self.states().items() if title != other.title},
            {"Old": (new, 5), "Middle": (new, 6), "Newest": (new, 7)},
        )

    def test_the_queue_takes_the_newest_entry_alone(self):
        self.subscribe(delivery=Delivery.QUEUE)
        self.assertEqual(self.states()["Newest"], (PlaybackStatus.NEW, 1))
        self.assertEqual(self.states()["Old"], (PlaybackStatus.ARCHIVED, None))

    def test_skip_archives_every_entry(self):
        self.subscribe(existing="all", delivery=Delivery.SKIP)
        self.assertEqual(len(self.states()), 3)
        self.assertEqual(Subscription.objects.get().delivery, Delivery.SKIP)

    def test_entries_of_one_date_keep_the_title_order_and_the_newest_is_stored_last(self):
        self.middle.published_at = self.newest.published_at
        self.middle.save()
        self.subscribe(existing="all", delivery=Delivery.QUEUE)
        ranks = {title: rank for title, (_, rank) in self.states().items()}
        self.assertEqual(ranks, {"Old": 1, "Middle": 2, "Newest": 3})

        PlaybackState.objects.all().delete()
        Subscription.objects.all().delete()
        self.subscribe()
        # Of two entries with the newest date, the one stored last counts as newest.
        self.assertEqual(self.states()["Middle"], (PlaybackStatus.NEW, None))

    def test_an_undated_entry_counts_from_when_it_was_stored(self):
        undated = self.episode("Undated", None)
        Entry.objects.filter(pk=undated.pk).update(created_at=START + timedelta(days=9))
        self.subscribe()
        self.assertEqual(self.states()["Undated"], (PlaybackStatus.NEW, None))
        self.assertEqual(self.states()["Newest"], (PlaybackStatus.ARCHIVED, None))

    def test_a_short_stays_out_unless_the_subscription_shows_shorts(self):
        self.episode("Short", 4, short=True)
        self.subscribe(delivery=Delivery.QUEUE)
        self.assertEqual(self.states()["Newest"], (PlaybackStatus.NEW, 1))
        self.assertEqual(self.states()["Short"], (PlaybackStatus.ARCHIVED, None))

    def test_a_saved_or_starred_entry_keeps_its_place(self):
        self.alice.saved.add(self.old)
        self.alice.favourites.add(self.newest)
        self.subscribe(existing="all", delivery=Delivery.QUEUE)

        self.assertEqual(
            self.states(),
            {
                "Middle": (PlaybackStatus.NEW, 1),
                "Old": (PlaybackStatus.NEW, None),
                "Newest": (PlaybackStatus.NEW, None),
            },
        )

    def test_existing_states_stay_and_an_unplayed_archive_is_decided_afresh(self):
        archived = {"status": PlaybackStatus.ARCHIVED, "completed_at": START}
        PlaybackState.objects.create(user=self.alice, entry=self.old, **archived)
        PlaybackState.objects.create(user=self.alice, entry=self.middle, position=30, **archived)
        PlaybackState.objects.create(
            user=self.alice, entry=self.newest, status=PlaybackStatus.HEARD, completed_at=START
        )
        PlaybackState.objects.create(user=self.bob, entry=self.old, **archived)
        self.subscribe(existing="all", delivery=Delivery.QUEUE)

        self.assertEqual(
            self.states(),
            {
                "Old": (PlaybackStatus.NEW, 1),
                "Middle": (PlaybackStatus.ARCHIVED, None),
                "Newest": (PlaybackStatus.HEARD, None),
            },
        )
        self.assertEqual(self.states(self.bob), {"Old": (PlaybackStatus.ARCHIVED, None)})

    def test_a_queued_or_chosen_archived_entry_keeps_its_state(self):
        archived = {"status": PlaybackStatus.ARCHIVED, "completed_at": START}
        PlaybackState.objects.create(user=self.alice, entry=self.old, queue_rank=2, **archived)
        PlaybackState.objects.create(user=self.alice, entry=self.middle, **archived)
        self.alice.saved.add(self.middle)
        self.subscribe(existing="all")

        self.assertEqual(
            self.states(),
            {
                "Old": (PlaybackStatus.ARCHIVED, 2),
                "Middle": (PlaybackStatus.ARCHIVED, None),
                "Newest": (PlaybackStatus.NEW, None),
            },
        )

    def test_a_chosen_entry_that_is_not_taken_is_not_archived(self):
        self.alice.saved.add(self.old)
        self.subscribe()

        self.assertEqual(
            self.states(),
            {
                "Middle": (PlaybackStatus.ARCHIVED, None),
                "Old": (PlaybackStatus.NEW, None),
                "Newest": (PlaybackStatus.NEW, None),
            },
        )

    def test_none_keeps_an_earlier_archive(self):
        PlaybackState.objects.create(
            user=self.alice, entry=self.old, status=PlaybackStatus.ARCHIVED, completed_at=START
        )
        self.subscribe(existing="none")
        archived = PlaybackState.objects.get(user=self.alice, entry=self.old)

        self.assertEqual(archived.completed_at, START)

    def test_a_second_subscribe_changes_nothing(self):
        self.subscribe()
        PlaybackState.objects.filter(user=self.alice).delete()
        subscription, created = library.subscribe(
            self.alice, self.found(), existing="none", delivery=Delivery.QUEUE
        )

        self.assertFalse(created)
        self.assertEqual(subscription.delivery, Delivery.INBOX)
        self.assertEqual(self.states(), {})

    def test_another_account_is_untouched(self):
        self.subscribe(self.bob)
        self.subscribe()
        self.assertEqual(Subscription.objects.count(), 2)
        self.assertEqual(len(self.states(self.bob)), 3)

    def test_a_platform_that_is_off_takes_no_new_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        with self.assertRaises(library.PlatformOffError) as raised:
            self.subscribe()
        self.assertEqual(raised.exception.kind, FeedKind.PODCAST)
        self.assertFalse(Subscription.objects.exists())

    def test_an_existing_subscription_is_found_again_while_its_platform_is_off(self):
        self.subscribe()
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        _, created = library.subscribe(self.alice, self.found())
        self.assertFalse(created)


class ManageTest(SubscriptionTestCase):
    def setUp(self):
        super().setUp()
        self.subscription = baker.make(Subscription, user=self.alice, feed=self.feed)
        self.entry = self.episode("One", 1)
        PlaybackState.objects.create(user=self.alice, entry=self.entry, status=PlaybackStatus.HEARD)

    def test_unsubscribe_keeps_the_feed_its_entries_and_the_progress(self):
        library.unsubscribe(self.alice, self.subscription.pk)
        self.assertFalse(Subscription.objects.exists())
        self.assertTrue(Entry.objects.filter(pk=self.entry.pk).exists())
        self.assertTrue(PlaybackState.objects.filter(user=self.alice).exists())

    def test_pause_and_resume(self):
        library.pause(self.alice, self.subscription.pk, paused=True)
        self.subscription.refresh_from_db()
        self.assertTrue(self.subscription.paused)

        library.pause(self.alice, self.subscription.pk, paused=False)
        self.subscription.refresh_from_db()
        self.assertFalse(self.subscription.paused)

    def test_another_accounts_subscription_is_not_found(self):
        for change in (
            lambda pk: library.unsubscribe(self.bob, pk),
            lambda pk: library.pause(self.bob, pk, paused=True),
            lambda pk: library.configure(
                self.bob, pk, name="", delivery=Delivery.INBOX, shorts=False, tags=[]
            ),
        ):
            with self.subTest(change), self.assertRaises(Subscription.DoesNotExist):
                change(self.subscription.pk)

        self.subscription.refresh_from_db()
        self.assertFalse(self.subscription.paused)

    def configure(self, **settings: Any) -> tuple[bool, bool]:
        values: dict[str, Any] = {
            "name": "",
            "delivery": Delivery.INBOX,
            "shorts": False,
            "tags": [],
        }
        return library.configure(self.alice, self.subscription.pk, **(values | settings))

    def test_configure_saves_the_settings_and_reports_a_change(self):
        changed = self.configure(name="  Late Show ", delivery=Delivery.QUEUE, shorts=True)
        self.assertEqual(changed, (True, False))

        self.subscription.refresh_from_db()
        self.assertEqual(
            (self.subscription.name, self.subscription.delivery, self.subscription.shorts),
            ("Late Show", Delivery.QUEUE, True),
        )
        self.assertEqual(
            self.configure(name="Late Show", delivery="queue", shorts=True), (False, False)
        )

    def test_configure_refuses_an_invalid_delivery_and_keeps_the_tags(self):
        self.configure(tags=["Talk"])
        with self.assertRaises(ValidationError):
            self.configure(delivery="everywhere", tags=["Other"])

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.delivery, Delivery.INBOX)
        self.assertEqual([tag.name for tag in self.subscription.tags.all()], ["Talk"])

    def test_configure_replaces_the_tags_by_name(self):
        talk = baker.make(Tag, user=self.alice, name="Talk")
        baker.make(Tag, user=self.bob, name="News")
        self.assertEqual(
            self.configure(tags=[" talk ", "News", "news", "", "x" * 50]), (False, True)
        )

        names = sorted(tag.name for tag in self.subscription.tags.all())
        self.assertEqual(names, ["News", "Talk", "x" * 40])
        self.assertIn(talk, self.subscription.tags.all())
        self.assertEqual(Tag.objects.filter(user=self.alice).count(), 3)
        self.assertEqual(self.configure(tags=["TALK", "news", "x" * 40]), (False, False))
        self.assertEqual(self.configure(tags=["News"]), (False, True))
        self.assertEqual([tag.name for tag in self.subscription.tags.all()], ["News"])
