# SPDX-License-Identifier: AGPL-3.0-or-later
"""DjangoTV's feeds, whose items name a YouTube video."""

from datetime import UTC, datetime

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from model_bakery import baker

from sikio import library
from sikio.feeds import discovery, parser, refresh, store
from sikio.models import DescriptionFormat, Entry, Feed, FeedKind, PlaybackState, Platforms, User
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
        cache.clear()
        self.alice = baker.make(User)

    def subscribe(self, *slugs: str) -> Feed:
        with serve({DJANGOTV_FEED_URL: djangotv(*slugs)}):
            [found] = discovery.discover(DJANGOTV_FEED_URL)
        subscription, _created = library.subscribe(self.alice, found, existing="all")
        return subscription.feed


class OverflowTest(DjangoTVTestCase):
    """The feed holds the newest 20 items; an import of a conference can exceed it."""

    def refresh(self, feed: Feed, routes: dict) -> list[str]:
        requested: list[str] = []
        with serve(routes, requested):
            refresh.refresh(feed)
        return requested

    def follow_since_july(self) -> Feed:
        """A subscription whose only item is older than an import of October."""
        feed = self.subscribe("old")
        Entry.objects.update(published_at=datetime(2026, 7, 20, tzinfo=UTC))
        return feed

    def delivered(self) -> set[str]:
        states = PlaybackState.objects.filter(user=self.alice)
        return set(states.values_list("entry__title", flat=True))

    def test_a_poll_of_new_items_alone_reads_the_years_feeds_too(self):
        feed = self.follow_since_july()
        year = djangotv("c", "b", "a").replace("</channel>", self.earlier() + "</channel>")
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b"), DJANGOTV_YEAR_FEED_URL: year})
        # An item older than the oldest known one was left out before, so it stays out.
        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b", "Talk a"})

    def earlier(self) -> str:
        return self.items(djangotv("earlier").replace("26 Oct 2026", "11 Jul 2026"))

    def test_a_poll_without_a_new_item_reads_no_other_feed(self):
        feed = self.subscribe("old")
        requested = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("old")})
        self.assertNotIn(DJANGOTV_YEAR_FEED_URL, requested)

    def test_an_import_still_running_at_the_last_poll_loses_nothing(self):
        feed = self.follow_since_july()
        first = djangotv("newest", day=27)
        self.refresh(feed, {DJANGOTV_FEED_URL: first, DJANGOTV_YEAR_FEED_URL: first})
        # The rest is older than the newest known item, which the feed still lists.
        rest = djangotv("c", "b").replace("<item>", self.items(first) + "<item>", 1)
        year = rest.replace("</channel>", self.items(djangotv("a")) + "</channel>")
        self.refresh(feed, {DJANGOTV_FEED_URL: rest, DJANGOTV_YEAR_FEED_URL: year})
        self.assertEqual(
            self.delivered(), {"Talk old", "Talk newest", "Talk c", "Talk b", "Talk a"}
        )

    def test_another_account_s_subscription_brings_the_others_too(self):
        self.follow_since_july()
        routes = {
            DJANGOTV_FEED_URL: djangotv("c", "b"),
            DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a"),
        }
        bob = baker.make(User)
        with serve(routes):
            library.subscribe(bob, discovery.fetch(DJANGOTV_FEED_URL, []), existing="none")
        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b", "Talk a"})
        self.assertFalse(PlaybackState.objects.filter(user=bob, status="new").exists())

    def test_a_year_s_feed_that_failed_is_read_by_the_next_poll(self):
        feed = self.follow_since_july()
        body = djangotv("c", "b")
        self.refresh(feed, {DJANGOTV_FEED_URL: body})
        year = {DJANGOTV_YEAR_FEED_URL: djangotv("c", "b", "a")}
        self.refresh(feed, {DJANGOTV_FEED_URL: body} | year)
        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b", "Talk a"})
        self.assertNotIn(
            DJANGOTV_YEAR_FEED_URL, self.refresh(feed, {DJANGOTV_FEED_URL: body} | year)
        )

    def test_a_removed_item_the_feed_still_lists_is_not_new(self):
        feed = self.subscribe("old", "removed")
        store.remove_entries(Entry.objects.filter(title="Talk removed"))
        requested = self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("old", "removed")})
        self.assertNotIn(DJANGOTV_YEAR_FEED_URL, requested)

    def items(self, body: str) -> str:
        return body[body.index("<item>") : body.index("</channel>")]

    def test_an_unreachable_year_s_feed_keeps_the_poll_s_items(self):
        feed = self.follow_since_july()
        self.refresh(feed, {DJANGOTV_FEED_URL: djangotv("c", "b")})
        self.assertEqual(self.delivered(), {"Talk old", "Talk c", "Talk b"})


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
