# SPDX-License-Identifier: AGPL-3.0-or-later
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from model_bakery import baker

from sikio.feeds import store
from sikio.feeds.parser import ParsedEntry, ParsedFeed
from sikio.models import (
    BlockedEntry,
    Delivery,
    DescriptionFormat,
    Entry,
    Feed,
    FeedAlias,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Subscription,
    User,
)

URL = "https://example.org/feed.xml"
PUBLISHED = datetime(2026, 9, 18, 9, tzinfo=UTC)


def entry(external_id: str = "episode-1", **fields: Any) -> ParsedEntry:
    values: dict[str, Any] = {
        "title": "One",
        "description_format": DescriptionFormat.HTML,
        "media_url": "https://audio.example.org/1.mp3",
        "page_url": "https://example.org/episodes/1",
        "image_url": "https://img.example.org/1.jpg",
        "chapters_url": "https://example.org/1.json",
        "description": "<p>Notes with a <a href='/'>link</a>.</p>",
        "excerpt": "Notes with a link.",
        "published_at": PUBLISHED,
        "duration": 3723,
    }
    return ParsedEntry(external_id=external_id, **(values | fields))


def feed(*entries: ParsedEntry, **fields: Any) -> ParsedFeed:
    values: dict[str, Any] = {
        "title": "Small Hours",
        "kind": FeedKind.PODCAST,
        "page_url": "https://example.org/show",
        "icon_url": "https://img.example.org/show.jpg",
    }
    return ParsedFeed(url=URL, entries=list(entries), **(values | fields))


def stored_entry(external_id: str = "episode-1") -> Entry:
    return Entry.objects.get(external_id=external_id)


class FeedTest(TestCase):
    def test_stores_a_new_feed(self):
        stored = store.store(feed())

        self.assertEqual(stored.feed, Feed.objects.get(url=URL))
        self.assertEqual(stored.feed.title, "Small Hours")
        self.assertEqual(stored.feed.kind, FeedKind.PODCAST)
        self.assertEqual(stored.feed.icon_url, "https://img.example.org/show.jpg")
        self.assertIsNotNone(stored.feed.last_checked_at)

    def test_updates_the_stored_feed_at_the_same_url(self):
        first = store.store(feed()).feed
        Feed.objects.filter(pk=first.pk).update(last_error="timeout")
        again = store.store(feed(title="Late Hours")).feed

        self.assertEqual(again.pk, first.pk)
        self.assertEqual(again.title, "Late Hours")
        self.assertEqual(again.last_error, "")
        self.assertEqual(Feed.objects.count(), 1)

    def test_replaces_the_validators_even_with_none(self):
        store.store(feed(), etag='"v1"', last_modified="Fri, 18 Sep 2026 09:00:00 GMT")
        stored = Feed.objects.get()
        self.assertEqual(
            (stored.etag, stored.last_modified), ('"v1"', "Fri, 18 Sep 2026 09:00:00 GMT")
        )

        store.store(feed(), etag='"v2"')
        stored = Feed.objects.get()
        self.assertEqual((stored.etag, stored.last_modified), ('"v2"', ""))

    def test_keeps_artwork_and_page_a_document_omits(self):
        store.store(feed())
        again = store.store(feed(icon_url="", page_url="")).feed
        self.assertEqual(again.icon_url, "https://img.example.org/show.jpg")
        self.assertEqual(again.page_url, "https://example.org/show")

    def test_takes_the_alias_of_a_feed_that_is_gone(self):
        # A PeerTube channel's name may be reused after its channel was deleted.
        gone = baker.make(Feed, url="https://other.example.org/feed", last_error="gone")
        baker.make(FeedAlias, feed=gone, url="https://example.org/c/talks")
        stored = store.store(feed(), aliases=["https://example.org/c/talks"]).feed
        self.assertEqual(FeedAlias.objects.get(url="https://example.org/c/talks").feed, stored)

    def test_names_aliases_once_and_leaves_another_feeds_alias_alone(self):
        other = baker.make(Feed, url="https://other.example.org/feed")
        baker.make(FeedAlias, feed=other, url="http://other.example.org/feed")
        stored = store.store(
            feed(), aliases=["http://example.org/feed.xml", "http://other.example.org/feed"]
        ).feed
        store.store(feed(), aliases=["http://example.org/feed.xml"])

        self.assertEqual(
            list(FeedAlias.objects.order_by("url").values_list("feed", "url")),
            [
                (stored.pk, "http://example.org/feed.xml"),
                (other.pk, "http://other.example.org/feed"),
            ],
        )


@override_settings(FEED_POLL_MINUTES=60)
class NextCheckTest(TestCase):
    def wait_hours(self, *entries: ParsedEntry, wait: int | None = None) -> float:
        before = timezone.now()
        stored = store.store(feed(*entries), wait=wait).feed
        self.assertEqual(stored.next_check_at, Feed.objects.get().next_check_at)
        assert stored.next_check_at is not None
        return (stored.next_check_at - before) / timedelta(hours=1)

    def test_paces_by_the_newest_stored_entry(self):
        # Ten days old: a day's wait, plus up to ten minutes of spread.
        hours = self.wait_hours(entry(published_at=timezone.now() - timedelta(days=10)))
        self.assertTrue(24 <= hours <= 24 + 1 / 6 + 0.01, hours)

    def test_a_feed_without_dates_waits_the_base_interval(self):
        hours = self.wait_hours(entry(published_at=None))
        self.assertTrue(1 <= hours <= 1.11, hours)

    def test_honours_the_servers_wait(self):
        hours = self.wait_hours(entry(published_at=None), wait=3 * 3600)
        self.assertTrue(3 <= hours <= 3.31, hours)


class EntryTest(TestCase):
    def test_stores_new_entries_and_returns_them_oldest_first(self):
        stored = store.store(
            feed(
                entry("late"),
                entry("undated", published_at=None),
                entry("early", published_at=PUBLISHED - timedelta(days=1)),
            )
        )
        self.assertEqual(
            [Entry.objects.get(pk=pk).external_id for pk in stored.new],
            ["early", "late", "undated"],
        )

        late = stored_entry("late")
        self.assertEqual(late.feed, stored.feed)
        self.assertEqual(late.duration, 3723)
        self.assertEqual(late.chapters_url, "https://example.org/1.json")

    def test_a_second_poll_adds_nothing_and_reports_nothing_new(self):
        store.store(feed(entry()))
        self.assertEqual(store.store(feed(entry())).new, [])
        self.assertEqual(Entry.objects.count(), 1)

    def test_stores_the_first_of_repeated_ids(self):
        store.store(feed(entry(title="First"), entry(title="Second")))
        self.assertEqual(stored_entry().title, "First")

    def test_skips_blocked_entries(self):
        stored = store.store(feed())
        baker.make(BlockedEntry, feed=stored.feed, external_id="episode-1")
        self.assertEqual(store.store(feed(entry())).new, [])
        self.assertFalse(Entry.objects.exists())

    def test_replaces_title_media_and_date(self):
        store.store(feed(entry()))
        later = PUBLISHED + timedelta(hours=1)
        store.store(
            feed(
                entry(title="Two", media_url="https://audio.example.org/2.mp3", published_at=later)
            )
        )

        stored = stored_entry()
        self.assertEqual(
            (stored.title, stored.media_url, stored.published_at),
            ("Two", "https://audio.example.org/2.mp3", later),
        )

    def test_stores_and_replaces_a_videos_embed_and_audio_file(self):
        embed = "https://video.example.org/videos/embed/1"
        store.store(feed(entry(embed_url=embed, audio_url="https://video.example.org/1.m4a")))
        stored = stored_entry()
        self.assertEqual(
            (stored.embed_url, stored.audio_url), (embed, "https://video.example.org/1.m4a")
        )

        # An instance that stops offering the audio file no longer serves the old one.
        store.store(feed(entry(embed_url=embed, audio_url="")))
        self.assertEqual(stored_entry().audio_url, "")

    def test_replaces_the_date_even_with_none(self):
        store.store(feed(entry()))
        store.store(feed(entry(published_at=None)))
        self.assertIsNone(stored_entry().published_at)

    def test_keeps_each_value_a_poll_omits(self):
        omitted: dict[str, Any] = {
            "page_url": "",
            "image_url": "",
            "chapters_url": "",
            "excerpt": "",
            "duration": None,
        }

        for name, empty in omitted.items():
            with self.subTest(name):
                Entry.objects.all().delete()
                store.store(feed(entry()))
                before = getattr(stored_entry(), name)
                store.store(feed(entry(**{name: empty})))
                self.assertEqual(getattr(stored_entry(), name), before)

    def test_takes_each_new_value(self):
        changed: dict[str, Any] = {
            "page_url": "https://example.org/episodes/one",
            "image_url": "https://img.example.org/one.jpg",
            "chapters_url": "https://example.org/one.json",
            "excerpt": "Other notes.",
            "duration": 60,
            "video_id": "abcdefghijk",
        }

        for name, value in changed.items():
            with self.subTest(name):
                Entry.objects.all().delete()
                store.store(feed(entry()))
                store.store(feed(entry(**{name: value})))
                self.assertEqual(getattr(stored_entry(), name), value)

    def test_keeps_notes_and_their_format_together(self):
        store.store(feed(entry()))
        store.store(feed(entry(description="", description_format=DescriptionFormat.TEXT)))
        stored = stored_entry()
        self.assertEqual(stored.description, "<p>Notes with a <a href='/'>link</a>.</p>")
        self.assertEqual(stored.description_format, DescriptionFormat.HTML)

        store.store(feed(entry(description="Plain", description_format=DescriptionFormat.TEXT)))
        stored = stored_entry()
        self.assertEqual(
            (stored.description, stored.description_format), ("Plain", DescriptionFormat.TEXT)
        )

    def test_listed_chapters_replace_stored_ones(self):
        listed = [{"at": 0, "title": "Start"}, {"at": 60, "title": "Middle"}]
        store.store(feed(entry()))
        store.store(feed(entry(chapters=listed)))
        self.assertEqual(stored_entry().chapters, listed)

    def test_a_new_chapters_file_drops_the_loaded_chapters(self):
        store.store(feed(entry()))
        Entry.objects.update(chapters=[{"at": 0, "title": "Start"}])
        store.store(feed(entry(chapters_url="")))
        self.assertEqual(stored_entry().chapters, [{"at": 0, "title": "Start"}])

        store.store(feed(entry()))
        self.assertEqual(stored_entry().chapters, [{"at": 0, "title": "Start"}])

        store.store(feed(entry(chapters_url="https://example.org/one.json")))
        self.assertIsNone(stored_entry().chapters)

    def test_a_short_stays_a_short(self):
        # The Shorts feed lists only the latest Shorts; the channel feed does not mark them.
        store.store(feed(entry(short=True)))
        store.store(feed(entry()))
        self.assertTrue(stored_entry().short)

    def test_writes_no_unchanged_entry(self):
        store.store(feed(entry()))
        Entry.objects.update(updated_at=PUBLISHED)
        store.store(feed(entry()))
        self.assertEqual(stored_entry().updated_at, PUBLISHED)

        store.store(feed(entry(title="Two")))
        self.assertGreater(stored_entry().updated_at, PUBLISHED)

    def test_search_text_holds_title_excerpt_and_plain_notes_in_lower_case(self):
        store.store(
            feed(entry(title="One  TWO", excerpt="Three.", description="<p>Four\n<b>Five</b></p>"))
        )
        self.assertEqual(stored_entry().search_text, "one two three. four five")

        store.store(feed(entry(title="Six", excerpt="", description="")))
        self.assertEqual(stored_entry().search_text, "six three. four five")

        store.store(
            feed(entry(description="<b>Seven</b>", description_format=DescriptionFormat.TEXT))
        )
        self.assertEqual(stored_entry().search_text, "one notes with a link. <b>seven</b>")


class DeliveryTest(TestCase):
    def setUp(self):
        self.user = baker.make(User)
        self.stored = store.store(feed()).feed

    def subscribe(self, delivery: Delivery, *, shorts: bool = False, user: User | None = None):
        baker.make(
            Subscription, user=user or self.user, feed=self.stored, delivery=delivery, shorts=shorts
        )

    def states(self, user: User | None = None) -> list[tuple]:
        return list(
            PlaybackState.objects.filter(user=user or self.user)
            .order_by("entry__external_id")
            .values_list("entry__external_id", "status", "queue_rank")
        )

    def test_the_inbox_gives_new_entries_the_status_new(self):
        self.subscribe(Delivery.INBOX)
        store.store(feed(entry()))
        self.assertEqual(self.states(), [("episode-1", PlaybackStatus.NEW, None)])

    def test_queues_new_entries_oldest_first_after_the_queue(self):
        self.subscribe(Delivery.QUEUE)
        queued = baker.make(Entry, feed=self.stored, external_id="queued")
        baker.make(PlaybackState, user=self.user, entry=queued, queue_rank=4.0)
        store.store(feed(entry("b"), entry("a", published_at=PUBLISHED - timedelta(days=1))))

        self.assertEqual(
            self.states(),
            [
                ("a", PlaybackStatus.NEW, 5.0),
                ("b", PlaybackStatus.NEW, 6.0),
                ("queued", PlaybackStatus.NEW, 4.0),
            ],
        )

    def test_archives_new_entries_for_skip(self):
        self.subscribe(Delivery.SKIP)
        store.store(feed(entry()))
        state = PlaybackState.objects.get(user=self.user)
        self.assertEqual((state.status, state.queue_rank), (PlaybackStatus.ARCHIVED, None))
        self.assertIsNotNone(state.completed_at)

    def test_delivers_shorts_only_to_subscriptions_that_show_them(self):
        fan = baker.make(User)
        self.subscribe(Delivery.QUEUE)
        self.subscribe(Delivery.QUEUE, shorts=True, user=fan)
        store.store(feed(entry("short", short=True), entry("long")))

        # A hidden Short gets no state until its subscription shows Shorts.
        self.assertEqual([s[0] for s in self.states()], ["long"])
        self.assertEqual([s[0] for s in self.states(fan)], ["long", "short"])

    def test_locks_the_accounts_queue_before_ranking(self):
        self.subscribe(Delivery.QUEUE)
        with CaptureQueriesContext(connection) as queries:
            store.store(feed(entry()))

        locks = [q["sql"] for q in queries if "FOR NO KEY UPDATE" in q["sql"]]
        self.assertEqual(len(locks), 1)
        self.assertIn('"sikio_user"', locks[0])

    def test_delivers_nothing_again(self):
        self.subscribe(Delivery.QUEUE)
        store.store(feed(entry()))
        store.store(feed(entry(title="Two")))
        self.assertEqual(len(self.states()), 1)


class BackfillTest(TestCase):
    """A sized page or a saved programme brings entries no poll would have delivered."""

    def setUp(self):
        self.user = baker.make(User)
        self.stored = store.store(feed(entry("current")), etag='"v1"').feed
        baker.make(Subscription, user=self.user, feed=self.stored, delivery=Delivery.INBOX)

    def delivered(self) -> list[str]:
        return list(
            PlaybackState.objects.filter(user=self.user).values_list(
                "entry__external_id", flat=True
            )
        )

    def test_older_entries_reach_no_subscriber_and_newer_ones_do(self):
        older = entry("older", published_at=PUBLISHED - timedelta(days=30))
        newer = entry("newer", published_at=PUBLISHED + timedelta(days=1))
        store.store(feed(entry("current"), older, newer), backfill=True)
        self.assertEqual(self.delivered(), ["newer"])
        self.assertTrue(Entry.objects.filter(external_id="older").exists())

    def test_a_preview_keeps_the_feeds_state(self):
        before = Feed.objects.get(pk=self.stored.pk)
        later = entry("newer", published_at=PUBLISHED + timedelta(days=1))
        store.store(feed(later, title="From a search"), preview=True)
        after = Feed.objects.get(pk=self.stored.pk)

        self.assertEqual(
            (after.title, after.etag, after.last_checked_at, after.next_check_at),
            (before.title, '"v1"', before.last_checked_at, before.next_check_at),
        )
        self.assertEqual(self.delivered(), ["newer"])

    def test_a_preview_creates_a_feed_it_does_not_know(self):
        stored = store.store(
            replace(feed(entry()), url="https://example.org/new.xml"), preview=True
        )
        self.assertEqual(stored.feed.title, "Small Hours")
        self.assertIsNotNone(stored.feed.next_check_at)
