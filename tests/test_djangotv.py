# SPDX-License-Identifier: AGPL-3.0-or-later
"""DjangoTV's feeds, whose items name a YouTube video."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest import mock

import httpx2
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker

from sikio import library, tasks
from sikio.feeds import discovery, overflow, parser, refresh, store
from sikio.models import (
    DescriptionFormat,
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    Platforms,
    Subscription,
    User,
)
from tests.feed_fixtures import (
    DJANGOTV_FEED_URL,
    DJANGOTV_YEAR_FEED_URL,
    djangotv,
    djangotv_link,
    djangotv_video,
)
from tests.test_feeds_discovery import alternate, page, serve

LINK = djangotv_link("a-good-talk")
VIDEO = djangotv_video("a-good-talk")
JULY = datetime(2026, 7, 20, tzinfo=UTC)


class ParserTest(SimpleTestCase):
    def test_reads_the_items_of_a_djangotv_feed(self):
        feed = parser.parse(djangotv(), DJANGOTV_FEED_URL)
        self.assertEqual((feed.kind, feed.title), (FeedKind.DJANGOTV, "DjangoCon Europe"))
        self.assertEqual(feed.page_url, "https://djangotv.com/conferences/djangocon-europe/")

        [entry] = feed.entries
        self.assertEqual((entry.external_id, entry.page_url), (LINK, LINK))
        self.assertEqual((entry.title, entry.video_id), ("Talk a-good-talk", VIDEO))
        self.assertEqual(entry.duration, 1516)
        self.assertEqual(entry.image_url, f"https://i.ytimg.com/vi/{VIDEO}/hqdefault.jpg")
        self.assertEqual(entry.published_at, datetime(2026, 10, 26, 8, 4, 28, tzinfo=UTC))
        self.assertEqual(entry.description, "About a-good-talk\n\nBy a speaker.")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)

    def test_a_year_s_feed_is_named_after_its_year(self):
        body = djangotv(title="Videos from DjangoCon Europe 2026")
        feed = parser.parse(body, DJANGOTV_YEAR_FEED_URL)
        self.assertEqual(feed.title, "DjangoCon Europe 2026")

    def test_an_item_that_links_elsewhere_is_left_out(self):
        body = djangotv().replace(LINK, "https://example.org/videos/x/2026/y/")
        self.assertEqual(parser.parse(body, DJANGOTV_FEED_URL).entries, [])

    def test_an_item_without_a_youtube_video_is_left_out(self):
        embed = f"https://www.youtube.com/embed/{VIDEO}"
        for url in ("", "https://player.example.org/embed/abcdefghijk", "http://[host"):
            with self.subTest(url):
                body = djangotv().replace(embed, url)
                self.assertEqual(parser.parse(body, DJANGOTV_FEED_URL).entries, [])

    def test_an_item_without_a_length_keeps_its_video(self):
        body = djangotv().replace('duration="1516" ', "")
        [entry] = parser.parse(body, DJANGOTV_FEED_URL).entries
        self.assertEqual((entry.video_id, entry.duration), (VIDEO, None))

    def test_only_djangotv_s_own_feeds_count(self):
        # /feeds/ lists 10 items of all channels; another host could name any page.
        for url in ("https://djangotv.com/feeds/", "https://example.org/conferences/x/feed/"):
            with self.subTest(url), self.assertRaises(parser.InvalidFeedError):
                parser.parse(djangotv(), url)


class DiscoveryTest(TestCase):
    def test_a_conference_s_page_leads_to_its_feed_once(self):
        # It links the Atom version too, which holds the same items.
        site = "https://djangotv.com/conferences/djangocon-europe/"
        atom = site + "atom/"
        links = alternate(atom, "application/atom+xml") + alternate(DJANGOTV_FEED_URL)
        body = '<feed xmlns="http://www.w3.org/2005/Atom"><title>DjangoCon Europe</title></feed>'
        with serve({site: page(links), DJANGOTV_FEED_URL: djangotv(), atom: body}):
            [found] = discovery.discover(site)

        self.assertEqual((found.feed.url, found.feed.kind), (DJANGOTV_FEED_URL, "djangotv"))

    def test_the_platform_switched_off_takes_no_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"djangotv": False})
        with serve({DJANGOTV_FEED_URL: djangotv()}):
            [found] = discovery.discover(DJANGOTV_FEED_URL)
        with self.assertRaises(library.PlatformOffError):
            library.subscribe(baker.make(User), found)


class DjangoTVTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def subscribe(self, *slugs: str) -> Feed:
        with serve({DJANGOTV_FEED_URL: djangotv(*slugs)}):
            [found] = discovery.discover(DJANGOTV_FEED_URL)
        subscription, _created = library.subscribe(self.alice, found, existing="all")
        return subscription.feed


class OverflowTest(DjangoTVTestCase):
    """The feed holds the newest 20 items; an import of a conference can exceed it."""

    def setUp(self):
        super().setUp()
        # The feeds of these tests are full with two items.
        full = mock.patch.object(parser, "DJANGOTV_FULL", 2)
        full.start()
        self.addCleanup(full.stop)

    def run_with(self, routes: dict, action: Callable[[], object]) -> list[str]:
        """Runs `action` and the tasks it enqueues; returns the feeds they requested."""

        requested: list[str] = []
        with serve(routes, requested), self.captureOnCommitCallbacks(execute=True):
            action()
        return [url for url in requested if url.endswith("/feed/")]

    def refresh(self, feed: Feed, routes: dict) -> list[str]:
        feed.refresh_from_db()
        return self.run_with(routes, lambda: refresh.refresh(feed))

    def delivered(self, user: User | None = None, status: str = "new") -> set[str]:
        states = PlaybackState.objects.filter(user=user or self.alice, status=status)
        return set(states.values_list("entry__title", flat=True))

    def follow_since(self, day: datetime) -> Feed:
        """A subscription whose only item has the date `day`, before an import of October."""

        feed = self.subscribe("old")
        Entry.objects.update(published_at=day)
        return feed

    def items(self, body: str) -> str:
        return body[body.index("<item>") : body.index("</channel>")]

    def test_an_import_brings_the_items_of_its_year_the_feed_leaves_out(self):
        feed = self.follow_since(JULY)

        # An item older than the oldest known one was left out before, so it stays out.
        earlier = self.items(djangotv("earlier").replace("26 Oct 2026", "11 Jul 2026"))
        year = djangotv("c", "b", "a").replace("</channel>", earlier + "</channel>")
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b"), DJANGOTV_YEAR_FEED_URL: year})

        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b", "Talk a"})

    def test_an_import_brings_the_items_of_years_the_feed_does_not_list(self):
        feed = self.follow_since(datetime(2019, 3, 1, tzinfo=UTC))
        years = {
            f"https://djangotv.com/videos/djangocon-europe/{year}/feed/": djangotv(
                f"talk-{year}"
            ).replace("26 Oct 2026", f"26 Oct {year}")
            for year in range(2019, 2026)
        }

        requested = self.refresh(feed, years | {DJANGOTV_FEED_URL: djangotv("c", "b")})
        expected = {"Talk old", "Talk c", "Talk b"} | {f"Talk talk-{y}" for y in range(2019, 2026)}

        self.assertEqual(self.delivered(), expected)
        # Each year once, from the one before the oldest item to the present one.
        self.assertEqual(len(requested), len(set(requested)))

    def test_the_first_import_of_a_followed_empty_feed_arrives_whole(self):
        empty = djangotv("x")
        empty = empty.replace(self.items(empty), "")
        with serve({DJANGOTV_FEED_URL: empty}):
            [found] = discovery.discover(DJANGOTV_FEED_URL)

        feed = library.subscribe(self.alice, found)[0].feed
        year = djangotv("c", "b", "a")
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b"), DJANGOTV_YEAR_FEED_URL: year})

        self.assertEqual(self.delivered(), {"Talk c", "Talk b", "Talk a"})

    def test_nothing_is_missing_without_a_new_item_or_below_a_full_feed(self):
        feed = self.subscribe("old", "older")
        same = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("old", "older")})
        store.remove_entries(Entry.objects.filter(title="Talk older"))
        removed = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("old", "older")})
        short = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("new")})

        self.assertEqual([same, removed, short], [[DJANGOTV_FEED_URL]] * 3)

    def test_a_first_store_and_a_year_s_feed_ask_no_other_feed(self):
        for url in (DJANGOTV_FEED_URL, DJANGOTV_YEAR_FEED_URL):
            with self.subTest(url):
                parsed = parser.parse(djangotv("b", "a"), url)
                self.assertEqual(self.run_with({}, lambda p=parsed: store.store(p)), [])

        parsed = parser.parse(djangotv("c", "b"), DJANGOTV_YEAR_FEED_URL)
        self.assertEqual(self.run_with({}, lambda: store.store(parsed)), [])

    def test_a_later_subscriber_finds_the_import_in_the_archive(self):
        self.follow_since(JULY)
        routes = {
            DJANGOTV_FEED_URL: djangotv("c", "b"),
            DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a"),
        }

        bob = baker.make(User)
        self.run_with(
            routes, lambda: library.subscribe(bob, discovery.fetch(DJANGOTV_FEED_URL, []))
        )

        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b", "Talk a"})
        self.assertEqual(len(self.delivered(bob)), 1)
        self.assertIn("Talk a", self.delivered(bob, "archived"))

    def test_a_year_that_failed_is_asked_again_for_seven_days(self):
        feed = self.follow_since(JULY)
        body = {DJANGOTV_FEED_URL: djangotv("c", "b")}
        self.refresh(feed, body | {DJANGOTV_YEAR_FEED_URL: httpx2.Response(503)})
        self.assertNotIn("Talk a", self.delivered())

        year = {DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a")}
        self.assertIn(DJANGOTV_YEAR_FEED_URL, self.refresh(feed, body | year))
        self.assertIn("Talk a", self.delivered())
        self.assertEqual(self.refresh(feed, body | year), [DJANGOTV_FEED_URL])

    def test_an_unchanged_feed_repeats_an_open_search(self):
        feed = self.follow_since(JULY)
        failing = {DJANGOTV_YEAR_FEED_URL: httpx2.Response(503)}
        self.refresh(feed, failing | {DJANGOTV_FEED_URL: djangotv("c", "b")})
        year = {DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a")}
        self.refresh(feed, year | {DJANGOTV_FEED_URL: httpx2.Response(304)})

        self.assertIn("Talk a", self.delivered())

    def test_a_page_in_place_of_a_year_s_feed_does_not_end_the_search(self):
        # Such as a maintenance page with the status 200.
        feed = self.follow_since(JULY)
        body = {DJANGOTV_FEED_URL: djangotv("c", "b")}
        self.refresh(feed, body | {DJANGOTV_YEAR_FEED_URL: "<html></html>"})
        self.refresh(feed, body | {DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a")})
        self.assertIn("Talk a", self.delivered())

    def test_a_full_feed_with_an_item_without_a_video_opens_the_search(self):
        feed = self.follow_since(JULY)
        listed = djangotv("c", "b").replace(djangotv_video("b"), "none")
        year = djangotv("c", "a")
        self.refresh(feed, {DJANGOTV_FEED_URL: listed, DJANGOTV_YEAR_FEED_URL: year})
        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk a"})

    def test_an_import_of_an_older_conference_reads_that_year(self):
        feed = self.follow_since(JULY)
        listed = djangotv("c", "b").replace("/2026/", "/2019/")
        year = "https://djangotv.com/videos/djangocon-europe/2019/feed/"
        self.refresh(feed, {DJANGOTV_FEED_URL: listed, year: djangotv("a")})
        self.assertIn("Talk a", self.delivered())

    def test_a_second_import_gives_the_search_seven_more_days(self):
        feed = self.follow_since(JULY)
        failing = {DJANGOTV_YEAR_FEED_URL: httpx2.Response(503)}
        self.refresh(feed, failing | {DJANGOTV_FEED_URL: djangotv("c", "b")})
        after = Feed.objects.get().overflow_after
        Feed.objects.update(overflow_at=timezone.now() - timedelta(days=8))
        self.refresh(feed, failing | {DJANGOTV_FEED_URL: djangotv("e", "d")})
        feed.refresh_from_db()

        self.assertIsNotNone(feed.overflow_at)
        self.assertEqual(feed.overflow_after, after)

    def test_an_import_is_queued_oldest_first(self):
        feed = self.follow_since(JULY)
        Subscription.objects.update(delivery="queue")
        other = baker.make(Entry, title="Other")
        store.append_to_queue(self.alice.pk, [Entry.objects.get(title="Talk old").pk, other.pk])
        PlaybackState.objects.filter(entry__title="Talk old").update(queue_rank=0.5)

        day = "26 Oct 2026"
        early = self.items(djangotv("b", "a").replace(day, "25 Oct 2026"))
        year = djangotv("d", "c").replace("</channel>", early + "</channel>")
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("d", "c"), DJANGOTV_YEAR_FEED_URL: year})

        queued = PlaybackState.objects.exclude(queue_rank=None).order_by("queue_rank")
        titles = list(queued.values_list("entry__title", flat=True))
        self.assertEqual(titles[:2], ["Talk old", "Other"])
        self.assertEqual({*titles[2:4]}, {"Talk a", "Talk b"})
        self.assertEqual({*titles[4:]}, {"Talk c", "Talk d"})

    def test_the_search_for_a_failing_year_ends(self):
        feed = self.follow_since(JULY)
        body = {
            DJANGOTV_FEED_URL: djangotv("c", "b"),
            DJANGOTV_YEAR_FEED_URL: httpx2.Response(503),
        }
        self.refresh(feed, body)
        Feed.objects.update(overflow_at=timezone.now() - timedelta(days=8))
        self.refresh(feed, body)

        self.assertEqual(self.refresh(feed, body), [DJANGOTV_FEED_URL])

    def test_a_year_that_does_not_exist_ends_the_search(self):
        feed = self.follow_since(JULY)
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b")})
        requested = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b")})
        self.assertEqual(requested, [DJANGOTV_FEED_URL])

    def test_a_store_during_the_search_keeps_it_open(self):
        feed = self.follow_since(JULY)
        with mock.patch.object(tasks, "read_overflow"):
            self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b")})

        feed.refresh_from_db()
        Feed.objects.update(last_checked_at=timezone.now())
        with serve({}):
            overflow.search(feed)

        feed.refresh_from_db()
        self.assertIsNotNone(feed.overflow_at)


class PlayTest(DjangoTVTestCase):
    def setUp(self):
        super().setUp()
        self.entry = Entry.objects.get(feed=self.subscribe())
        self.client.force_login(self.alice)

    def test_a_start_plays_the_video_without_a_request(self):
        requested: list[str] = []
        with serve({}, requested):
            dock = self.client.post(reverse("player:start"), {"entry": self.entry.pk})
        self.assertContains(dock, f"/embed/{VIDEO}?")
        self.assertEqual(requested, [])

    def test_the_detail_offers_the_video_and_its_original(self):
        detail = self.client.get(f"/inbox/{self.entry.pk}/")
        self.assertContains(detail, 'id="start-playback"')
        self.assertContains(detail, "video-cue")
        self.assertContains(detail, "Open on DjangoTV")
        self.assertContains(detail, f'href="{LINK}"')
