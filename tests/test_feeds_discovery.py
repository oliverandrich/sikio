# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import time
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from model_bakery import baker

from sikio import tasks
from sikio.feeds import discovery, store
from sikio.feeds.discovery import DiscoveryError
from sikio.feeds.parser import ParsedFeed
from sikio.models import Feed, FeedKind
from tests.feed_fixtures import (
    YOUTUBE_FEED_URL,
    YOUTUBE_SHORTS_URL,
    podcast,
    podcast_naming,
    youtube,
)
from tests.utils import feed_server

CHANNEL = "UCabcdefghijklmnopqrstuv"
CHANNEL_FEED = YOUTUBE_FEED_URL
SHORTS = YOUTUBE_SHORTS_URL
CHANNEL_PAGE = f"https://www.youtube.com/channel/{CHANNEL}"
AVATAR = "https://yt3.ggpht.example/avatar.jpg"
OEMBED = "https://www.youtube.com/oembed"


def serve(routes: dict, requested: list | None = None):
    """Answers each URL in `routes` with its value: a str body, a dict as JSON or a Response."""

    def handler(request):
        url = str(request.url)
        if requested is not None:
            requested.append(url)
        answer = routes.get(url) or routes.get(url.split("?")[0])
        if answer is None:
            return httpx2.Response(404)
        if isinstance(answer, httpx2.Response):
            return answer
        if isinstance(answer, dict | list):
            return httpx2.Response(200, text=json.dumps(answer))
        return httpx2.Response(200, text=answer)

    return feed_server(handler)


def page(head: str = "", body: str = "") -> str:
    return f"<!doctype html><html><head>{head}</head><body>{body}</body></html>"


def channel_page(head: str = f'<meta property="og:image" content="{AVATAR}">', body: str = ""):
    return page(head, body)


def alternate(href: str, kind: str = "application/rss+xml") -> str:
    return f'<link rel="alternate" type="{kind}" href="{href}">'


class IntentTest(SimpleTestCase):
    def test_classifies_links_searches_and_empty_input(self):
        cases = {
            "https://example.org/feed": ("link", "https://example.org/feed"),
            "  example.org  ": ("link", "example.org"),
            "example.org/show?x=1": ("link", "example.org/show?x=1"),
            "ftp://example.org": ("link", "ftp://example.org"),
            "logbuch netzpolitik": ("search", "logbuch netzpolitik"),
            "Mr. Robot": ("search", "Mr. Robot"),
            "version 1.2": ("search", "version 1.2"),
            "   ": None,
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(discovery.intent(text), expected)


class FeedTest(TestCase):
    def test_a_feed_url_gives_that_feed_with_its_validators(self):
        answer = httpx2.Response(200, text=podcast(), headers={"etag": '"v1"'})
        with serve({"https://example.org/feed.xml": answer}):
            [found] = discovery.discover("example.org/feed.xml")
        self.assertEqual(found.feed.title, "Small Hours")
        self.assertEqual(found.feed.url, "https://example.org/feed.xml")
        self.assertEqual(found.etag, '"v1"')
        self.assertEqual(found.aliases, ())

    def test_a_redirected_feed_keeps_the_requested_url_as_alias(self):
        moved = httpx2.Response(301, headers={"location": "https://example.org/new.xml"})
        with serve(
            {"https://example.org/old.xml": moved, "https://example.org/new.xml": podcast()}
        ):
            [found] = discovery.discover("https://example.org/old.xml")
        self.assertEqual(found.feed.url, "https://example.org/new.xml")
        self.assertEqual(found.aliases, ("https://example.org/old.xml",))

    def test_an_unsafe_url_is_refused(self):
        with self.assertRaises(DiscoveryError) as raised:
            discovery.discover("https://example.org:8080/feed")
        self.assertEqual(raised.exception.reason, "UnsafeURLError")

    def test_an_unreachable_page_names_its_reason(self):
        with (
            serve({"https://example.org/": httpx2.Response(500)}),
            self.assertRaises(DiscoveryError) as raised,
        ):
            discovery.discover("example.org")
        self.assertEqual(raised.exception.reason, "unavailable")


class SelfURLTest(TestCase):
    """A feed may answer at two URLs of its host; a new one is fetched at the URL it names."""

    OWN = "https://example.org/own.xml"
    OTHER = "https://example.org/feed.xml"

    def discover(self, own_answer) -> discovery.Found:
        with serve({self.OTHER: podcast_naming(self.OWN), self.OWN: own_answer}):
            [found] = discovery.discover(self.OTHER)
        return found

    def test_takes_the_self_url_when_it_holds_the_same_feed(self):
        found = self.discover(podcast_naming(self.OWN))
        self.assertEqual(found.feed.url, self.OWN)
        self.assertEqual(found.aliases, (self.OTHER,))

    def test_keeps_a_url_already_stored(self):
        baker.make(Feed, url=self.OTHER, kind=FeedKind.PODCAST)
        found = self.discover(podcast_naming(self.OWN))
        self.assertEqual(found.feed.url, self.OTHER)

    def test_keeps_the_url_when_the_self_url_holds_other_entries(self):
        found = self.discover(podcast_naming(self.OWN).replace("episode-1", "episode-2"))
        self.assertEqual(found.feed.url, self.OTHER)
        self.assertEqual(found.aliases, ())

    def test_keeps_the_url_when_the_self_url_names_another(self):
        found = self.discover(podcast_naming("https://example.org/third.xml"))
        self.assertEqual(found.feed.url, self.OTHER)

    def test_keeps_the_url_when_the_self_url_redirects(self):
        moved = httpx2.Response(301, headers={"location": "https://example.org/third.xml"})
        with serve(
            {
                self.OTHER: podcast_naming(self.OWN),
                self.OWN: moved,
                "https://example.org/third.xml": podcast_naming(self.OWN),
            }
        ):
            [found] = discovery.discover(self.OTHER)
        self.assertEqual(found.feed.url, self.OTHER)

    def test_keeps_the_url_when_the_self_url_fails(self):
        found = self.discover(httpx2.Response(500))
        self.assertEqual(found.feed.url, self.OTHER)


class LinkDiscoveryTest(TestCase):
    def test_finds_feeds_a_page_links(self):
        home = page(
            alternate("/feed.xml") + alternate("/comments.xml", "text/html"),
            '<a href="https://other.example.org/podcast.rss">RSS</a><a href="/about">About</a>',
        )
        routes = {
            "https://example.org/": home,
            "https://example.org/feed.xml": podcast(),
            "https://other.example.org/podcast.rss": podcast("Other Hours"),
        }
        requested = []
        with serve(routes, requested):
            found = discovery.discover("https://example.org")
        self.assertEqual(sorted(f.feed.title for f in found), ["Other Hours", "Small Hours"])
        self.assertNotIn("https://example.org/comments.xml", requested)
        self.assertNotIn("https://example.org/about", requested)

    def test_fetches_at_most_five_candidates_and_lists_each_feed_once(self):
        links = "".join(alternate(f"/feed{n}.xml") for n in range(8))
        routes = {"https://example.org/": page(links)}
        routes |= {f"https://example.org/feed{n}.xml": podcast() for n in range(8)}
        requested = []
        with serve(routes, requested):
            found = discovery.discover("https://example.org")
        self.assertEqual(len([url for url in requested if "/feed" in url]), 5)
        self.assertEqual(len(found), 5)

    def test_lists_a_feed_two_links_lead_to_once(self):
        moved = httpx2.Response(301, headers={"location": "https://example.org/feed.xml"})
        routes = {
            "https://example.org/": page(alternate("/feed.xml") + alternate("/rss")),
            "https://example.org/rss": moved,
            "https://example.org/feed.xml": podcast(),
        }
        with serve(routes):
            found = discovery.discover("https://example.org")
        # The first link in the page wins, so the redirecting one leaves no alias.
        self.assertEqual(
            [(f.feed.url, f.aliases) for f in found], [("https://example.org/feed.xml", ())]
        )

    def test_a_page_without_feeds_is_not_found(self):
        with (
            serve({"https://example.org/": page(body="<p>Hello</p>")}),
            self.assertRaises(DiscoveryError) as raised,
        ):
            discovery.discover("https://example.org")
        self.assertEqual(raised.exception.reason, "not_found")


class YouTubeTest(TestCase):
    def routes(self, **extra) -> dict:
        return {CHANNEL_FEED: youtube(), CHANNEL_PAGE: channel_page()} | extra

    def discover(self, url: str, routes: dict | None = None) -> ParsedFeed:
        with serve(self.routes() if routes is None else routes):
            [found] = discovery.discover(url)
        return found.feed

    def test_a_channel_url_gives_its_feed_with_the_channel_picture(self):
        for url in (
            CHANNEL_PAGE,
            f"{CHANNEL_PAGE}/videos",
            CHANNEL_FEED,
            f"https://m.youtube.com/channel/{CHANNEL}",
        ):
            with self.subTest(url):
                feed = self.discover(url)
                self.assertEqual(feed.url, CHANNEL_FEED)
                self.assertEqual(feed.kind, FeedKind.YOUTUBE)
                self.assertEqual(feed.icon_url, AVATAR)

    def test_a_channel_without_a_picture_still_resolves(self):
        feed = self.discover(CHANNEL_PAGE, {CHANNEL_FEED: youtube()})
        self.assertEqual(feed.icon_url, "")

    def test_a_malformed_channel_id_is_not_found(self):
        with self.assertRaises(DiscoveryError) as raised:
            discovery.discover("https://www.youtube.com/channel/UCshort")
        self.assertEqual(raised.exception.reason, "not_found")

    def test_a_handle_page_names_its_channel(self):
        sources = {
            "feed link": channel_page(
                alternate(CHANNEL_FEED, "application/rss+xml")
                + f'<meta property="og:image" content="{AVATAR}">'
            ),
            "metadata": channel_page(
                f'<meta itemprop="channelId" content="{CHANNEL}">'
                f'<link rel="image_src" href="{AVATAR}">'
            ),
            "initial data": channel_page(
                body='<script>var ytInitialData = {"metadata": {"channelMetadataRenderer": '
                f'{{"externalId": "{CHANNEL}"}}}}}};</script>'
            ),
        }
        for source, html in sources.items():
            for url, path in (
                ("https://www.youtube.com/@goodchannel", "/@goodchannel"),
                ("https://www.youtube.com/c/Good", "/c/Good"),
                ("https://youtube.com/user/good/videos", "/user/good"),
            ):
                with self.subTest(source=source, url=url):
                    feed = self.discover(
                        url, {f"https://www.youtube.com{path}": html, CHANNEL_FEED: youtube()}
                    )
                    self.assertEqual(feed.url, CHANNEL_FEED)
                    if source == "metadata":
                        self.assertEqual(feed.icon_url, AVATAR)
        feed = self.discover(
            "https://www.youtube.com/@goodchannel",
            {"https://www.youtube.com/@goodchannel": sources["feed link"], CHANNEL_FEED: youtube()},
        )
        self.assertEqual(feed.icon_url, AVATAR)

    def test_youtube_pages_are_asked_with_consent_rejected(self):
        cookies = {}

        def handler(request):
            cookies[str(request.url)] = request.headers.get("cookie")
            if str(request.url) == CHANNEL_FEED:
                return httpx2.Response(200, text=youtube())
            return httpx2.Response(200, text=channel_page(alternate(CHANNEL_FEED)))

        with feed_server(handler):
            discovery.discover("https://www.youtube.com/@goodchannel")
        self.assertEqual(cookies["https://www.youtube.com/@goodchannel"], "SOCS=CAI")
        self.assertIsNone(cookies[CHANNEL_FEED])

    def test_a_handle_page_without_a_channel_is_unavailable(self):
        with (
            serve({"https://www.youtube.com/@nobody": page()}),
            self.assertRaises(DiscoveryError) as raised,
        ):
            discovery.discover("https://www.youtube.com/@nobody")
        self.assertEqual(raised.exception.reason, "youtube_unavailable")

    def test_a_video_url_gives_the_channel_that_published_it(self):
        oembed = {"author_url": "https://www.youtube.com/@goodchannel"}
        routes = self.routes(
            **{
                OEMBED: oembed,
                "https://www.youtube.com/@goodchannel": channel_page(alternate(CHANNEL_FEED)),
            }
        )
        for url in (
            "https://www.youtube.com/watch?v=abcdefghijk&t=10",
            "https://youtu.be/abcdefghijk",
            "https://www.youtube.com/shorts/abcdefghijk",
            "https://www.youtube.com/live/abcdefghijk",
            "https://www.youtube.com/embed/abcdefghijk",
        ):
            with self.subTest(url):
                requested = []
                with serve(routes, requested):
                    [found] = discovery.discover(url)
                self.assertEqual(found.feed.url, CHANNEL_FEED)
                oembed_url = next(u for u in requested if u.startswith(OEMBED))
                self.assertEqual(
                    parse_qs(urlsplit(oembed_url).query)["url"],
                    ["https://www.youtube.com/watch?v=abcdefghijk"],
                )

    def test_an_oembed_author_elsewhere_is_unavailable(self):
        for author in (
            "https://evil.example.org/channel/" + CHANNEL,
            "https://www.youtube.com/watch?v=abcdefghijk",
        ):
            with (
                self.subTest(author),
                serve({OEMBED: {"author_url": author}}),
                self.assertRaises(DiscoveryError) as raised,
            ):
                discovery.discover("https://youtu.be/abcdefghijk")
            self.assertEqual(raised.exception.reason, "youtube_unavailable")

    def test_another_youtube_page_is_not_found(self):
        for url in ("https://www.youtube.com/", "https://www.youtube.com/watch?v=short"):
            with self.subTest(url), self.assertRaises(DiscoveryError) as raised:
                discovery.discover(url)
            self.assertEqual(raised.exception.reason, "not_found")

    def test_marks_shorts(self):
        shorts = youtube().replace("<title>Good Channel</title>", "<title>Shorts</title>")
        feed = self.discover(CHANNEL_PAGE, self.routes(**{SHORTS: shorts}))
        self.assertEqual([e.short for e in feed.entries], [True])


APPLE_SHOW = "https://podcasts.apple.com/de/podcast/small-hours/id123456789"
LOOKUP = "https://itunes.apple.com/lookup"
SEARCH = "https://itunes.apple.com/search"


def hit(
    feed_url: str = "https://example.org/feed.xml", title: str = "Small Hours", **extra
) -> dict:
    return {
        "feedUrl": feed_url,
        "collectionName": title,
        "artistName": "Ann",
        "artworkUrl100": "https://is1-ssl.mzstatic.com/100.jpg",
        "artworkUrl600": "https://is1-ssl.mzstatic.com/600.jpg",
    } | extra


class AppleTest(TestCase):
    def test_an_apple_link_gives_the_listed_feed(self):
        requested = []
        routes = {LOOKUP: {"results": [hit()]}, "https://example.org/feed.xml": podcast()}
        with serve(routes, requested):
            [found] = discovery.discover(APPLE_SHOW + "?i=1000")
        self.assertEqual(found.feed.url, "https://example.org/feed.xml")
        self.assertIn(f"{LOOKUP}?id=123456789", requested)

    def test_an_apple_link_names_why_its_feed_failed(self):
        with serve({LOOKUP: {"results": [hit()]}}), self.assertRaises(DiscoveryError) as raised:
            discovery.discover(APPLE_SHOW)
        self.assertEqual(raised.exception.reason, "gone")

    def test_an_apple_link_without_a_listing_is_not_found(self):
        for routes in ({LOOKUP: {"results": []}}, {}):
            with self.subTest(routes), serve(routes), self.assertRaises(DiscoveryError) as raised:
                discovery.discover(APPLE_SHOW)
            self.assertEqual(raised.exception.reason, "not_found")

    def test_search_lists_each_feed_once(self):
        results = [
            hit(),
            hit("example.org/feed.xml", "Repeated"),
            hit("https://other.example.org/feed", "Other", artistName=None, artworkUrl100=None),
            hit("http://127.0.0.1:8080/feed"),
            {"collectionName": "No feed"},
        ]
        requested = []
        with serve({SEARCH: {"results": results}}, requested):
            found = discovery.search("  small hours ")
        self.assertEqual(
            found,
            [
                discovery.SearchResult(
                    "https://example.org/feed.xml",
                    "Small Hours",
                    "Ann",
                    "https://is1-ssl.mzstatic.com/100.jpg",
                ),
                discovery.SearchResult("https://other.example.org/feed", "Other", "", ""),
            ],
        )
        query = parse_qs(urlsplit(requested[0]).query)
        self.assertEqual(
            (query["term"], query["country"], query["limit"]), (["small hours"], ["DE"], ["50"])
        )

    def test_search_needs_two_to_120_characters(self):
        for term in ("a", " a ", "x" * 121):
            with self.subTest(term), self.assertRaises(DiscoveryError) as raised:
                discovery.search(term)
            self.assertEqual(raised.exception.reason, "invalid_search")

    def test_search_reports_an_unavailable_directory(self):
        with serve({SEARCH: httpx2.Response(503)}), self.assertRaises(DiscoveryError) as raised:
            discovery.search("small hours")
        self.assertEqual(raised.exception.reason, "directory_unavailable")

    def test_directory_artwork_takes_only_the_same_feed(self):
        results = [
            hit("https://namesake.example.org/feed"),
            hit("http://example.org/feed.xml"),
            hit(),
        ]
        with serve({SEARCH: {"results": results}}):
            self.assertEqual(
                discovery.directory_artwork("Small Hours", "https://example.org/feed.xml"),
                "https://is1-ssl.mzstatic.com/600.jpg",
            )
        with serve({SEARCH: {"results": results[:2]}}):
            self.assertEqual(
                discovery.directory_artwork("Small Hours", "https://example.org/feed.xml"), ""
            )

    def test_directory_artwork_reports_an_unavailable_directory(self):
        with serve({SEARCH: httpx2.Response(500)}), self.assertRaises(DiscoveryError) as raised:
            discovery.directory_artwork("Small Hours", "https://example.org/feed.xml")
        self.assertEqual(raised.exception.reason, "unavailable")


class ArtworkTaskTest(TestCase):
    URL = "https://example.org/feed.xml"

    def feed(self, **fields) -> Feed:
        values: dict[str, Any] = {"icon_url": "", **fields}
        return baker.make(Feed, url=self.URL, title="Small Hours", kind=FeedKind.PODCAST, **values)

    def due(self, feed: Feed) -> bool:
        return Feed.objects.filter(store.artwork_due(timezone.now()), pk=feed.pk).exists()

    def stores(self, times: int = 1) -> int:
        """Stores the bare podcast `times` times; returns how many tasks were enqueued."""
        bare = ParsedFeed(url=self.URL, title="Small Hours", kind=FeedKind.PODCAST)
        with self.captureOnCommitCallbacks() as callbacks:
            for _ in range(times):
                store.store(bare)
        return len(callbacks)

    def test_stores_the_directory_artwork_and_releases_the_claim(self):
        feed = self.feed(artwork_claimed_at=timezone.now())
        with serve({SEARCH: {"results": [hit()]}}):
            tasks.fetch_artwork.call(feed.pk)
        feed.refresh_from_db()
        self.assertEqual(feed.icon_url, "https://is1-ssl.mzstatic.com/600.jpg")
        self.assertIsNotNone(feed.artwork_checked_at)
        self.assertIsNone(feed.artwork_claimed_at)

    def test_an_unlisted_show_is_asked_again_after_30_days(self):
        feed = self.feed()
        with serve({SEARCH: {"results": []}}):
            tasks.fetch_artwork.call(feed.pk)
        feed.refresh_from_db()
        self.assertEqual(feed.icon_url, "")
        self.assertFalse(self.due(feed))
        Feed.objects.update(artwork_checked_at=timezone.now() - timedelta(days=30))
        self.assertTrue(self.due(feed))

    def test_an_unavailable_directory_is_asked_again_after_an_hour(self):
        self.assertEqual(self.stores(), 1)
        feed = Feed.objects.get()
        with serve({SEARCH: httpx2.Response(503)}):
            tasks.fetch_artwork.call(feed.pk)
        feed.refresh_from_db()
        self.assertIsNone(feed.artwork_checked_at)
        # The claim stays, so the next stores within the hour enqueue nothing.
        self.assertEqual(self.stores(), 0)
        Feed.objects.update(artwork_claimed_at=timezone.now() - timedelta(minutes=59))
        self.assertEqual(self.stores(), 0)
        Feed.objects.update(artwork_claimed_at=timezone.now() - timedelta(minutes=61))
        self.assertEqual(self.stores(), 1)

    def test_artwork_a_poll_stores_meanwhile_stays(self):
        feed = self.feed()
        own = "https://img.example.org/own.jpg"

        def poll_meanwhile(_request):
            Feed.objects.update(icon_url=own)
            return httpx2.Response(200, json={"results": [hit()]})

        with feed_server(poll_meanwhile):
            tasks.fetch_artwork.call(feed.pk)
        feed.refresh_from_db()
        self.assertEqual(feed.icon_url, own)

    def test_a_pending_task_is_not_enqueued_again(self):
        self.assertEqual(self.stores(3), 1)

    def test_leaves_a_feed_with_artwork_or_checked_recently_alone(self):
        # No request is answered, so asking the directory would fail the test.
        cases: list[dict[str, Any]] = [
            {"icon_url": "https://img.example.org/own.jpg"},
            {"artwork_checked_at": timezone.now()},
        ]
        for fields in cases:
            with self.subTest(fields):
                Feed.objects.all().delete()
                tasks.fetch_artwork.call(self.feed(**fields).pk)

    def test_a_feed_with_artwork_or_a_channel_asks_for_none(self):
        with self.captureOnCommitCallbacks() as callbacks:
            store.store(
                ParsedFeed(
                    url=self.URL,
                    title="Small Hours",
                    kind=FeedKind.PODCAST,
                    icon_url="https://img.example.org/a.jpg",
                )
            )
            store.store(ParsedFeed(url=CHANNEL_FEED, title="Good Channel", kind=FeedKind.YOUTUBE))
        self.assertEqual(callbacks, [])

    def test_the_stored_artwork_survives_the_next_poll(self):
        feed = self.feed()
        with serve({SEARCH: {"results": [hit()]}}):
            tasks.fetch_artwork.call(feed.pk)
        self.stores()
        feed.refresh_from_db()
        self.assertEqual(feed.icon_url, "https://is1-ssl.mzstatic.com/600.jpg")


class DeadlineTest(TestCase):
    def test_a_page_s_feeds_are_fetched_within_the_callers_deadline(self):
        from sikio.feeds import http
        from tests.feed_fixtures import podcast

        def handler(request):
            time.sleep(0.1)
            return httpx2.Response(200, text=podcast())

        page_ = discovery._Page.read(page(alternate("https://example.org/feed.xml")).encode())
        with feed_server(handler), http.deadline(0.05), self.assertRaises(DiscoveryError):
            discovery._linked_feeds(page_, "https://example.org/show")
