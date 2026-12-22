# SPDX-License-Identifier: AGPL-3.0-or-later
"""DjangoTV's feeds, whose items name a video's page instead of the video."""

from datetime import UTC, datetime
from unittest import mock

import httpx2
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from model_bakery import baker

from sikio import library, playback, tasks
from sikio.feeds import discovery, embeds, parser, refresh, store
from sikio.feeds.discovery import DiscoveryError
from sikio.models import DescriptionFormat, Entry, Feed, FeedKind, PlaybackState, Platforms, User
from sikio.signals import library_changed
from tests.feed_fixtures import (
    DJANGOTV_FEED_URL,
    DJANGOTV_YEAR_FEED_URL,
    djangotv,
    djangotv_link,
)
from tests.test_feeds_discovery import alternate, page, serve
from tests.test_item import djangotv_page
from tests.utils import give_states

LINK = djangotv_link("a-good-talk")
VIDEO = "abcdefghijk"


def video_page(video_id: str = VIDEO, duration: str = "1516") -> str:
    return djangotv_page(video_id, duration)


class ParserTest(SimpleTestCase):
    def test_reads_the_items_of_a_djangotv_feed(self):
        feed = parser.parse(djangotv(), DJANGOTV_FEED_URL)
        self.assertEqual((feed.kind, feed.title), (FeedKind.DJANGOTV, "DjangoCon Europe"))
        self.assertEqual(feed.page_url, "https://djangotv.com/conferences/djangocon-europe/")
        [entry] = feed.entries
        self.assertEqual((entry.external_id, entry.page_url), (LINK, LINK))
        self.assertEqual((entry.title, entry.video_id), ("Talk a-good-talk", ""))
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

    def test_only_djangotv_s_own_feeds_count(self):
        # /feeds/ gives its items no date; another host could name any page.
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


class EmbedTest(DjangoTVTestCase):
    def setUp(self):
        super().setUp()
        self.feed = self.subscribe()
        self.entry = Entry.objects.get(feed=self.feed)

    def test_the_task_reads_the_video_and_its_length_from_the_page(self):
        told = mock.Mock()
        library_changed.connect(told)
        self.addCleanup(library_changed.disconnect, told)
        with serve({LINK: video_page()}):
            tasks.read_embeds.call(self.feed.pk)
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.video_id, self.entry.duration), (VIDEO, 1516))
        self.assertEqual(list(told.call_args.kwargs["users"]), [self.alice.pk])

    def test_a_new_entry_starts_the_task_and_a_read_one_does_not(self):
        parsed = parser.parse(djangotv(), DJANGOTV_FEED_URL)
        with mock.patch.object(tasks, "read_embeds") as task:
            enqueue = task.enqueue
            with self.captureOnCommitCallbacks(execute=True):
                store.store(parsed)
            enqueue.assert_called_once_with(self.feed.pk)
            enqueue.reset_mock()
            Entry.objects.update(video_id=VIDEO)
            with self.captureOnCommitCallbacks(execute=True):
                store.store(parsed)
            enqueue.assert_not_called()

    def test_a_poll_keeps_the_video_and_its_length(self):
        Entry.objects.update(video_id=VIDEO, duration=1516)
        store.store(parser.parse(djangotv(), DJANGOTV_FEED_URL))
        self.entry.refresh_from_db()
        self.assertEqual((self.entry.video_id, self.entry.duration), (VIDEO, 1516))

    def test_a_failed_page_waits_an_hour_and_one_without_a_video_longer(self):
        cases = (
            (httpx2.Response(503), embeds.RETRY_AFTER),
            (page("<title>Gone</title>"), embeds.EMPTY_AFTER),
        )
        for answer, wait in cases:
            cache.clear()
            requested: list[str] = []
            with (
                self.subTest(wait=wait),
                serve({LINK: answer}, requested),
                mock.patch.object(cache, "set", wraps=cache.set) as kept,
            ):
                tasks.read_embeds.call(self.feed.pk)
                self.assertEqual(kept.call_args.args[2], wait)
                tasks.read_embeds.call(self.feed.pk)
                self.assertEqual(requested, [LINK])

    def test_a_page_that_failed_among_others_is_asked_once_more(self):
        # Pages read at once share the line, so a slow one may exceed the timeout.
        other = djangotv_link("another")
        baker.make(Entry, feed=self.feed, external_id=other, page_url=other)
        requested: list[str] = []
        failing = {LINK: httpx2.Response(503), other: video_page("bcdefghijkl")}
        with serve(failing, requested):
            tasks.read_embeds.call(self.feed.pk)
        self.assertEqual(sorted(requested), sorted([LINK, LINK, other]))

    def test_an_unreachable_site_is_not_asked_again(self):
        requested: list[str] = []
        with serve({LINK: httpx2.Response(503)}, requested):
            tasks.read_embeds.call(self.feed.pk)
        self.assertEqual(requested, [LINK])

    def test_a_malformed_link_on_the_page_hides_no_video(self):
        for tag in (
            '<a href="http://[host">x</a>',
            '<link rel="alternate" href="http://[host">',
            '<link rel="icon" href="http://[host">',
        ):
            with self.subTest(tag), serve({LINK: tag + video_page()}):
                self.assertEqual(discovery.embedded(LINK).video_id, VIDEO)

    def test_the_second_attempts_end_at_the_first_failure(self):
        links = [djangotv_link(name) for name in ("b", "c", "d")]
        for link in links:
            baker.make(Entry, feed=self.feed, external_id=link, page_url=link)
        requested: list[str] = []
        failing = {link: httpx2.Response(503) for link in links}
        with serve(failing | {LINK: video_page()}, requested):
            tasks.read_embeds.call(self.feed.pk)
        # Each page once, and one more request.
        self.assertEqual(len(requested), 5)

    def test_a_length_that_is_no_number_is_left_out(self):
        for text in ("", "soon", "-5", "9" * 30):
            Entry.objects.update(video_id="", duration=None)
            self.entry.refresh_from_db()
            with self.subTest(text), serve({LINK: video_page(duration=text)}):
                embeds.load(self.entry)
                self.assertEqual((self.entry.video_id, self.entry.duration), (VIDEO, None))

    def test_entries_of_other_kinds_wait_for_no_page(self):
        podcast = baker.make(Entry, feed=baker.make(Feed, kind=FeedKind.PODCAST), page_url=LINK)
        self.assertEqual(embeds.waiting(podcast.feed), [])
        self.assertEqual(embeds.waiting(self.feed), [self.entry])
        with serve({}):
            embeds.load(podcast)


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
        self.feed = self.subscribe()
        self.entry = Entry.objects.get(feed=self.feed)
        self.client.force_login(self.alice)

    def start(self, routes: dict):
        with serve(routes):
            return self.client.post(reverse("player:start"), {"entry": self.entry.pk})

    def test_a_start_before_the_task_reads_the_page_itself(self):
        self.assertContains(self.start({LINK: video_page()}), f"/embed/{VIDEO}?")

    def test_a_page_without_a_video_starts_no_session(self):
        for answer in (page(""), httpx2.Response(503)):
            cache.clear()
            with self.subTest(answer=answer):
                dock = self.start({LINK: answer})
                self.assertContains(dock, "found no YouTube video")
                self.assertNotContains(dock, 'id="player"')
                self.assertFalse(PlaybackState.objects.filter(status="in_progress").exists())

    def test_playing_on_passes_over_an_item_without_a_video(self):
        broken = djangotv_link("broken")
        other = baker.make(Entry, feed=self.feed, external_id=broken, page_url=broken)
        last = baker.make(Entry, feed=self.feed, video_id="bcdefghijkl")
        give_states()
        with serve({LINK: video_page()}):
            embeds.load(self.entry)
        for entry in (self.entry, other, last):
            playback.enqueue(self.alice, entry.pk, "last")
        session = playback.start(self.alice, self.entry.pk).session_id
        with serve({broken: page("")}):
            dock = self.client.post(
                reverse("player:next"), {"entry": self.entry.pk, "session": session}
            )
        self.assertContains(dock, "/embed/bcdefghijkl?")

    def test_the_detail_offers_the_video_and_its_original(self):
        give_states()
        with serve({}):
            detail = self.client.get(f"/inbox/{self.entry.pk}/")
        self.assertContains(detail, 'id="start-playback"')
        self.assertContains(detail, "video-cue")
        self.assertContains(detail, "Open on DjangoTV")
        self.assertContains(detail, f'href="{LINK}"')


class EmbeddedTest(SimpleTestCase):
    def test_a_page_without_a_video_is_not_found(self):
        with serve({LINK: page("")}), self.assertRaises(DiscoveryError) as raised:
            discovery.embedded(LINK)
        self.assertEqual(raised.exception.reason, "not_found")
