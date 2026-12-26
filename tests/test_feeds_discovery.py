# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from model_bakery import baker

from sikio import tasks
from sikio.feeds import discovery, store
from sikio.feeds.discovery import DiscoveryError, Found, website
from sikio.feeds.discovery.page import Page
from sikio.feeds.parser import ParsedFeed
from sikio.models import DescriptionFormat, Feed, FeedKind
from tests.feed_fixtures import (
    MAUS_SERIES,
    MEDIATHEK_PUBLIC,
    MEDIATHEK_FEED_URL,
    PODCAST_PAGE,
    PEERTUBE_EMBED,
    PEERTUBE_FEED_URL,
    PEERTUBE_ORIGIN,
    PEERTUBE_WATCH,
    YOUTUBE_FEED_URL,
    YOUTUBE_SHORTS_URL,
    mediathek_results,
    mediathek,
    peertube,
    programme,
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


NODEINFO = f"{PEERTUBE_ORIGIN}/.well-known/nodeinfo"
NODEINFO_DOCUMENT = f"{PEERTUBE_ORIGIN}/nodeinfo/2.0.json"
SHORT_ID = "kq1hZBTdKAD9bVpwFCyWGr"
LONG_ID = "9c9de5e8-0a1e-484a-b099-e80766180a6d"
COMMENTS = f"{PEERTUBE_ORIGIN}/feeds/video-comments.xml?videoId={LONG_ID}"


def nodeinfo(software: str = "peertube", href: str = NODEINFO_DOCUMENT) -> dict:
    return {
        NODEINFO: {
            "links": [{"rel": "http://nodeinfo.diaspora.software/ns/schema/2.0", "href": href}]
        },
        NODEINFO_DOCUMENT: {"software": {"name": software, "version": "7.0.0"}},
    }


def video(**fields) -> dict:
    return {"shortUUID": SHORT_ID, "uuid": LONG_ID, "channel": {"id": 7}, **fields}


def instance(**routes) -> dict:
    """A PeerTube instance: NodeInfo, a page that links its comment feed, the channel feed."""

    return {
        **nodeinfo(),
        f"{PEERTUBE_ORIGIN}/api/v1/videos/{SHORT_ID}": video(),
        f"{PEERTUBE_ORIGIN}/api/v1/videos/{LONG_ID}": video(),
        f"{PEERTUBE_ORIGIN}/api/v1/video-channels/talks": {"id": 7},
        f"{PEERTUBE_ORIGIN}/api/v1/accounts/alice": {"id": 3},
        PEERTUBE_FEED_URL: peertube(),
        f"{PEERTUBE_ORIGIN}/feeds/videos.xml?accountId=3": peertube(),
        f"{PEERTUBE_ORIGIN}/feeds/videos.xml": peertube(),
        COMMENTS: podcast(),
        **routes,
    }


class MediathekTest(TestCase):
    @override_settings(MEDIATHEK_URL="https://mvw.example.org")
    def test_a_pasted_feed_address_is_asked_at_the_configured_instance(self):
        requested = []

        def handler(request):
            requested.append(request.url.host)
            return httpx2.Response(200, text=mediathek())

        with feed_server(handler):
            [found] = discovery.discover(MEDIATHEK_FEED_URL)

        self.assertEqual(requested, ["mvw.example.org"])
        self.assertEqual(found.feed.url, MEDIATHEK_FEED_URL)
        self.assertEqual(found.feed.kind, FeedKind.MEDIATHEK)
        self.assertEqual(found.aliases, ())


class PagePictureTest(SimpleTestCase):
    PAGE = "https://www.ardmediathek.de/video/maus-1"
    SITE = "https://www.daserste.de"

    def test_a_page_names_its_open_graph_picture(self):
        head = '<meta property="og:image" content="/images/maus.jpg">'
        with serve({self.PAGE: page(head)}):
            picture = discovery.page_picture(self.PAGE)
        self.assertEqual(picture, "https://www.ardmediathek.de/images/maus.jpg")

    def test_a_page_without_a_picture_is_not_found(self):
        for routes, reason in (
            ({self.PAGE: page()}, "not_found"),
            ({self.PAGE: httpx2.Response(404)}, "not_found"),
            ({self.PAGE: httpx2.Response(503)}, "unavailable"),
        ):
            with (
                self.subTest(reason=reason),
                serve(routes),
                self.assertRaises(DiscoveryError) as raised,
            ):
                discovery.page_picture(self.PAGE)

            self.assertEqual(raised.exception.reason, reason)

    def test_a_site_names_its_largest_touch_icon(self):
        head = (
            '<link rel="apple-touch-icon" sizes="120x120" href="/i/120.png">'
            '<link rel="apple-touch-icon" sizes="180x180" href="/i/180.png">'
            '<link rel="icon" type="image/png" sizes="512x512" href="/i/512.png">'
        )
        with serve({f"{self.SITE}/": page(head)}):
            self.assertEqual(discovery.site_icon(self.SITE), f"{self.SITE}/i/180.png")

    def test_without_a_touch_icon_the_largest_png_icon_stands_in(self):
        head = (
            '<link rel="icon" href="/favicon.svg" type="image/svg+xml">'
            '<link rel="shortcut icon" href="/favicon.ico">'
            '<link rel="icon" sizes="32x32" href="/i/32.png">'
            '<link rel="icon" type="image/png" sizes="96x96" href="/i/96">'
        )
        with serve({f"{self.SITE}/": page(head)}):
            self.assertEqual(discovery.site_icon(self.SITE), f"{self.SITE}/i/96")

    def test_a_size_that_is_no_plain_number_counts_least(self):
        head = (
            '<link rel="apple-touch-icon" sizes="²x²" href="/i/odd.png">'
            f'<link rel="apple-touch-icon" sizes="{"9" * 5000}x1" href="/i/long.png">'
            '<link rel="apple-touch-icon" sizes="57x57" href="/i/57.png">'
        )
        with serve({f"{self.SITE}/": page(head)}):
            self.assertEqual(discovery.site_icon(self.SITE), f"{self.SITE}/i/57.png")

    def test_without_any_raster_icon_the_usual_path_stands_in(self):
        with serve({f"{self.SITE}/": page('<link rel="icon" href="/favicon.svg">')}):
            self.assertEqual(discovery.site_icon(self.SITE), f"{self.SITE}/apple-touch-icon.png")


class MediathekSearchTest(TestCase):
    def search(self, reply, requested: list | None = None):
        def handler(request):
            if requested is not None:
                requested.append((str(request.url), json.loads(request.content)))
            if isinstance(reply, httpx2.Response):
                return reply
            return httpx2.Response(200, text=json.dumps(reply))

        with feed_server(handler):
            return discovery.mediathek_search("maus")

    def test_asks_for_one_page_of_titles_and_topics_newest_first(self):
        requested: list = []
        self.search(mediathek_results(), requested)
        [(url, query)] = requested

        self.assertEqual(url, f"{MEDIATHEK_PUBLIC}/api/query")
        self.assertEqual(query["queries"], [{"fields": ["title", "topic"], "query": "maus"}])
        self.assertEqual((query["sortBy"], query["sortOrder"]), ("timestamp", "desc"))
        self.assertEqual((query["offset"], query["size"], query["future"]), (0, 75, False))

    @override_settings(MEDIATHEK_URL="https://mvw.example.org")
    def test_asks_the_configured_instance(self):
        requested: list = []
        self.search(mediathek_results(), requested)
        self.assertEqual(requested[0][0], "https://mvw.example.org/api/query")

    def test_finds_a_series_and_its_programme(self):
        series, found = self.search(mediathek_results(programme()))
        self.assertEqual(series.kind, "mediathek-series")
        self.assertEqual(
            (series.url, series.title), (MAUS_SERIES, "Die Sendung mit der Maus · ARD")
        )
        self.assertEqual(series.author, "Sachgeschichte: Immer geradeaus")
        self.assertEqual(found.kind, "mediathek-programme")
        self.assertEqual(found.url, MAUS_SERIES)
        self.assertEqual(found.title, "Sachgeschichte: Immer geradeaus")
        self.assertEqual(found.author, "Die Sendung mit der Maus · ARD")

        assert found.programme is not None
        self.assertEqual(found.programme.media_url, "https://ard.example.org/maus/1-hd.mp4")

    def test_one_series_holds_its_programmes_in_order(self):
        hits = mediathek_results(
            programme(),
            programme(id="2", title="Lachgeschichte", url_website="https://ard.example.org/2"),
            programme(id="3", channel="WDR", topic="Quarks", title="Quarks", url_website=""),
        )
        found = self.search(hits)

        self.assertEqual(
            [(hit.kind, hit.title) for hit in found],
            [
                ("mediathek-series", "Die Sendung mit der Maus · ARD"),
                ("mediathek-series", "Quarks · WDR"),
                ("mediathek-programme", "Sachgeschichte: Immer geradeaus"),
                ("mediathek-programme", "Lachgeschichte"),
                ("mediathek-programme", "Quarks"),
            ],
        )

    def test_a_programme_without_topic_belongs_to_its_channel_alone(self):
        [found] = self.search(mediathek_results(programme(topic="")))

        self.assertEqual(found.kind, "mediathek-programme")
        self.assertEqual(
            found.url, f"{MEDIATHEK_PUBLIC}/feed?everywhere=false&future=false&query=%21ARD&size=20"
        )
        self.assertEqual(found.author, "ARD")

    def test_leaves_out_variants_copies_and_programmes_without_an_https_file(self):
        hits = mediathek_results(
            programme(title="Sachgeschichte (Audiodeskription)", id="a"),
            programme(id="geo", url_video_hd="https://ard.example.org/geo/1.mp4"),
            programme(),
            programme(
                id="h", title="Nur http", url_video="http://a.example.org/1.mp4", url_video_hd=None
            ),
            programme(id="x", title=5),
            "x",
        )
        found = [hit for hit in self.search(hits) if hit.kind == "mediathek-programme"]
        self.assertEqual([hit.title for hit in found], ["Sachgeschichte: Immer geradeaus"])

        assert found[0].programme is not None
        self.assertEqual(found[0].programme.media_url, "https://ard.example.org/maus/1-hd.mp4")

    def test_a_failed_search_is_unavailable(self):
        for reply in (httpx2.Response(500), {"result": 5}, ["x"]):
            with self.subTest(reply=reply), self.assertRaises(DiscoveryError) as raised:
                self.search(reply)
            self.assertEqual(raised.exception.reason, "mediathek_unavailable")

    def test_a_programme_becomes_an_item_of_its_series(self):
        [_series, found] = self.search(mediathek_results(programme()))
        assert found.programme is not None
        item = discovery.mediathek_item(found.programme)
        self.assertEqual(item.found.feed.url, MAUS_SERIES)
        self.assertEqual(item.found.feed.kind, FeedKind.MEDIATHEK)
        self.assertEqual(item.found.feed.title, "Die Sendung mit der Maus · ARD")

        entry = item.entry
        # The id the series' feed gives the same programme.
        self.assertEqual(
            entry.external_id,
            "https://www.ardmediathek.de/video/maus-1 Sachgeschichte: Immer geradeaus",
        )
        self.assertEqual(entry.media_url, "https://ard.example.org/maus/1-hd.mp4")
        self.assertEqual(entry.published_at, datetime(2026, 10, 4, 7, 30, tzinfo=UTC))
        self.assertEqual((entry.duration, entry.description_format), (1800, DescriptionFormat.TEXT))
        self.assertEqual(entry.description, "Wie fährt ein Zug geradeaus?")

    def test_a_whole_series_is_fetched_once_with_a_hundred_programmes(self):
        requested: list = []
        with serve({MAUS_SERIES.split("?")[0]: mediathek()}, requested):
            found = discovery.fetch(MAUS_SERIES, whole=True)

        self.assertEqual(parse_qs(urlsplit(requested[0]).query)["size"], ["100"])
        # Its refreshes ask for the stored page, without the validators of this one.
        self.assertEqual(found.feed.url, MAUS_SERIES)
        self.assertEqual((found.etag, found.last_modified), ("", ""))


class PeerTubeTest(TestCase):
    def setUp(self):
        self.page = page(alternate(COMMENTS))

    def discover(self, url: str, routes: dict | None = None) -> Found:
        with serve({url: self.page, **instance(**(routes or {}))}):
            [found] = discovery.discover(url)
        return found

    def test_a_channel_link_gives_the_channel_feed(self):
        for path in ("/c/talks", "/c/talks/videos", "/video-channels/talks"):
            with self.subTest(path=path):
                found = self.discover(PEERTUBE_ORIGIN + path)
                self.assertEqual(found.feed.url, PEERTUBE_FEED_URL)
                self.assertEqual(found.feed.kind, FeedKind.PEERTUBE)

    def test_an_account_link_gives_the_account_feed(self):
        for path in ("/a/alice", "/accounts/alice/video-channels"):
            with self.subTest(path=path):
                found = self.discover(PEERTUBE_ORIGIN + path)
                self.assertEqual(found.feed.url, f"{PEERTUBE_ORIGIN}/feeds/videos.xml?accountId=3")

    def test_a_video_link_gives_its_channels_feed_not_its_comments(self):
        # The watch page links its comment feed, which link discovery would subscribe to.
        for path in (f"/w/{SHORT_ID}", f"/videos/watch/{LONG_ID}"):
            with self.subTest(path=path):
                self.assertEqual(self.discover(PEERTUBE_ORIGIN + path).feed.url, PEERTUBE_FEED_URL)

    def test_a_channel_page_becomes_an_alias_and_a_video_page_does_not(self):
        channel = self.discover(f"{PEERTUBE_ORIGIN}/c/talks")
        self.assertEqual(channel.aliases, (f"{PEERTUBE_ORIGIN}/c/talks",))
        self.assertEqual(self.discover(f"{PEERTUBE_ORIGIN}/w/{SHORT_ID}").aliases, ())

    def test_the_instance_gives_its_feed_of_every_video(self):
        for path in ("/", "/videos"):
            with self.subTest(path=path):
                found = self.discover(PEERTUBE_ORIGIN + path)
                self.assertEqual(found.feed.url, f"{PEERTUBE_ORIGIN}/feeds/videos.xml")

    def test_another_path_of_an_instance_finds_nothing(self):
        with self.assertRaises(DiscoveryError) as raised:
            self.discover(f"{PEERTUBE_ORIGIN}/about/instance")
        self.assertEqual(raised.exception.reason, "not_found")

    def test_an_unknown_channel_finds_nothing(self):
        with self.assertRaises(DiscoveryError) as raised:
            self.discover(f"{PEERTUBE_ORIGIN}/c/missing")
        self.assertEqual(raised.exception.reason, "not_found")

    def test_other_software_falls_back_to_the_links_of_the_page(self):
        found = self.discover(f"{PEERTUBE_ORIGIN}/c/talks", nodeinfo(software="mastodon"))
        self.assertEqual(found.feed.url, COMMENTS)

    def test_nodeinfo_on_another_host_does_not_count(self):
        # A document on one host may point anywhere; only the host itself says what it runs.
        other = "https://other.example.org/nodeinfo/2.0.json"
        elsewhere = {**nodeinfo(href=other), other: {"software": {"name": "peertube"}}}
        found = self.discover(f"{PEERTUBE_ORIGIN}/c/talks", elsewhere)
        self.assertEqual(found.feed.url, COMMENTS)

    def test_a_malformed_nodeinfo_counts_as_other_software(self):
        # Any site may serve this document, so a broken one is no server error.
        for links in (
            {"links": [{"rel": "x/schema/2.0", "href": "https://[oops/x"}]},
            {"links": 5},
        ):
            with self.subTest(links=links):
                found = self.discover(f"{PEERTUBE_ORIGIN}/c/talks", {NODEINFO: links})
                self.assertEqual(found.feed.url, COMMENTS)

    def test_a_feed_url_asks_no_nodeinfo(self):
        requested: list[str] = []
        with serve(instance(), requested):
            discovery.discover(PEERTUBE_FEED_URL)
        self.assertEqual(requested, [PEERTUBE_FEED_URL])


class PeerTubeItemTest(TestCase):
    def item(self, url: str, routes: dict | None = None) -> discovery.Item:
        with serve({url: page(alternate(COMMENTS)), **instance(**(routes or {}))}):
            return discovery.item(url)

    def test_a_video_link_names_the_entry_of_its_channel_feed(self):
        for path in (f"/w/{SHORT_ID}", f"/videos/watch/{LONG_ID}"):
            with self.subTest(path=path):
                found = self.item(PEERTUBE_ORIGIN + path)
                self.assertEqual(found.external_id, PEERTUBE_WATCH)
                self.assertEqual(found.entry.embed_url, PEERTUBE_EMBED)
                self.assertEqual(found.found.feed.url, PEERTUBE_FEED_URL)

    def test_a_video_the_feed_no_longer_lists_is_built_from_the_api(self):
        older = video(
            shortUUID="older1234567890abcdefg",
            name="An older talk",
            embedPath="/videos/embed/older",
            thumbnailPath="/lazy-static/thumbnails/older.jpg",
            publishedAt="2025-03-01T10:00:00.000Z",
            duration=600,
            description="An older description.",
            files=[
                {"resolution": {"id": 720}, "fileUrl": f"{PEERTUBE_ORIGIN}/older-720.mp4"},
                {"resolution": {"id": 0}, "fileUrl": f"{PEERTUBE_ORIGIN}/older-0.m4a"},
            ],
        )
        found = self.item(
            f"{PEERTUBE_ORIGIN}/w/older", {f"{PEERTUBE_ORIGIN}/api/v1/videos/older": older}
        )
        entry = found.entry

        self.assertEqual(found.external_id, f"{PEERTUBE_ORIGIN}/w/older1234567890abcdefg")
        self.assertEqual(entry.title, "An older talk")
        self.assertEqual(entry.embed_url, f"{PEERTUBE_ORIGIN}/videos/embed/older")
        self.assertEqual(entry.audio_url, f"{PEERTUBE_ORIGIN}/older-0.m4a")
        self.assertEqual(entry.media_url, "")
        self.assertEqual(entry.page_url, found.external_id)
        self.assertEqual(entry.image_url, f"{PEERTUBE_ORIGIN}/lazy-static/thumbnails/older.jpg")
        self.assertEqual(entry.duration, 600)
        self.assertEqual(entry.description, "An older description.")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertEqual(entry.published_at, datetime(2025, 3, 1, 10, tzinfo=UTC))
        # The feed's own entry stays.
        self.assertIn(PEERTUBE_WATCH, [each.external_id for each in found.found.feed.entries])

    def test_malformed_files_build_an_entry_without_audio(self):
        for files in (5, [{"resolution": 720, "fileUrl": "x"}, "x"]):
            with self.subTest(files=files):
                answer = video(shortUUID="older1234567890abcdefg", files=files)
                found = self.item(
                    f"{PEERTUBE_ORIGIN}/w/older", {f"{PEERTUBE_ORIGIN}/api/v1/videos/older": answer}
                )
                self.assertEqual(found.entry.audio_url, "")

    def test_a_redirected_link_names_the_video_as_its_feed_does(self):
        # The feed's guid carries the instance's own origin, not the pasted one.
        pasted = f"https://www.video.example.org/w/{SHORT_ID}"
        moved = httpx2.Response(301, headers={"location": f"{PEERTUBE_ORIGIN}/w/{SHORT_ID}"})
        found = self.item(pasted, {pasted: moved, f"{PEERTUBE_ORIGIN}/w/{SHORT_ID}": page()})
        self.assertEqual(found.external_id, PEERTUBE_WATCH)
        self.assertEqual(len(found.found.feed.entries), 1)

    def test_an_episode_page_beside_a_linked_peertube_feed_still_finds_its_episode(self):
        # A blog may link a PeerTube channel before its podcast feed.
        blog = PODCAST_PAGE
        podcast_feed = "https://example.org/feed.xml"
        routes = {
            blog: page(alternate(PEERTUBE_FEED_URL) + alternate(podcast_feed)),
            PEERTUBE_FEED_URL: peertube(),
            podcast_feed: podcast(),
        }
        with serve(routes):
            found = discovery.item(blog)

        self.assertEqual(found.found.feed.url, podcast_feed)

    def test_a_channel_link_is_no_item(self):
        with self.assertRaises(DiscoveryError) as raised:
            self.item(f"{PEERTUBE_ORIGIN}/c/talks")
        self.assertEqual(raised.exception.reason, "not_an_item")


INDEX = "https://search.joinpeertube.org"
CHANNEL_HIT = {
    "url": f"{PEERTUBE_ORIGIN}/video-channels/talks",
    "displayName": "Talks",
    "host": "video.example.org",
    "avatars": [
        {"width": 48, "fileUrl": f"{PEERTUBE_ORIGIN}/lazy-static/avatars/48.png"},
        {"width": 120, "fileUrl": f"{PEERTUBE_ORIGIN}/lazy-static/avatars/120.png"},
        {"width": 600, "path": "/lazy-static/avatars/600.png"},
    ],
}
VIDEO_HIT = {
    "url": f"{PEERTUBE_ORIGIN}/videos/watch/{LONG_ID}",
    "name": "A talk",
    "thumbnailUrl": f"{PEERTUBE_ORIGIN}/lazy-static/thumbnails/talk.jpg",
    "channel": {"displayName": "Talks", "url": f"{PEERTUBE_ORIGIN}/video-channels/talks"},
}


class PeerTubeStreamTest(SimpleTestCase):
    API = f"{PEERTUBE_ORIGIN}/api/v1/videos/{LONG_ID}"

    def stream(self, answer: object) -> str:
        return self.both(answer).video

    def both(self, answer: object, audio: str = "") -> discovery.Stream:
        with serve({self.API: answer}):
            return discovery.peertube_stream(PEERTUBE_EMBED, audio)

    def files(self, *heights: int) -> list[dict]:
        return [
            {"resolution": {"id": height}, "fileUrl": f"/static/web-videos/{height}.mp4"}
            for height in heights
        ]

    def test_names_the_hls_playlist(self):
        playlists = [{"playlistUrl": "/static/streaming-playlists/hls/x/master.m3u8"}]
        answer = video(streamingPlaylists=playlists, files=self.files(720))
        self.assertEqual(
            self.stream(answer), f"{PEERTUBE_ORIGIN}/static/streaming-playlists/hls/x/master.m3u8"
        )

    def test_without_hls_names_the_tallest_file_up_to_1080p(self):
        # The audio-only file has height 0 and plays no picture.
        answer = video(streamingPlaylists=[], files=self.files(0, 480, 1080, 2160))
        self.assertEqual(self.stream(answer), f"{PEERTUBE_ORIGIN}/static/web-videos/1080.mp4")

    def test_without_a_file_up_to_1080p_names_the_smallest_taller_one(self):
        answer = video(files=self.files(0, 4320, 2160))
        self.assertEqual(self.stream(answer), f"{PEERTUBE_ORIGIN}/static/web-videos/2160.mp4")

    def test_names_the_audio_only_file_for_sound_only(self):
        answer = video(files=self.files(720, 0))

        self.assertEqual(
            self.both(answer),
            discovery.Stream(
                f"{PEERTUBE_ORIGIN}/static/web-videos/720.mp4",
                f"{PEERTUBE_ORIGIN}/static/web-videos/0.mp4",
                f"{self.API}/views",
            ),
        )

    def test_without_an_audio_file_names_the_feeds_one_if_it_is_https(self):
        answer = video(files=self.files(720))
        feeds = f"{PEERTUBE_ORIGIN}/feed-0.m4a"
        self.assertEqual(self.both(answer, feeds).audio, feeds)
        # The content security policy admits media from HTTPS only.
        self.assertEqual(self.both(answer, "http://video.example.org/0.m4a").audio, "")

        plain = [{"resolution": {"id": 0}, "fileUrl": "http://video.example.org/0.mp4"}]
        self.assertEqual(self.both(video(files=self.files(720) + plain)).audio, "")

    def test_an_unplayable_answer_raises(self):
        unsafe = [{"playlistUrl": "javascript:alert(1)"}]
        # The content security policy admits media from HTTPS only.
        plain = [{"playlistUrl": "http://video.example.org/master.m3u8"}]
        answers = (video(), video(files=self.files(0)), video(streamingPlaylists=unsafe))
        for answer in (*answers, video(streamingPlaylists=plain), "5"):
            with self.subTest(answer=answer), self.assertRaises(DiscoveryError):
                self.stream(answer)

    def test_an_unreachable_instance_raises_unavailable(self):
        with self.assertRaises(DiscoveryError) as raised:
            self.stream(httpx2.Response(503))
        self.assertEqual(raised.exception.reason, "unavailable")

    def test_an_embed_address_without_a_video_raises(self):
        for url in ("http://video.example.org/videos/embed/x", f"{PEERTUBE_ORIGIN}/", "x"):
            with self.subTest(url=url), serve({}), self.assertRaises(DiscoveryError):
                discovery.peertube_stream(url)


class PeerTubeSearchTest(SimpleTestCase):
    def search(self, kind: str, answer, requested: list | None = None):
        searches = {
            "video-channels": discovery.peertube_channel_search,
            "videos": discovery.peertube_video_search,
        }
        with serve({f"{INDEX}/api/v1/search/{kind}": answer}, requested):
            return searches[kind]("talks")

    def test_finds_channels_by_their_page(self):
        [found] = self.search("video-channels", {"data": [CHANNEL_HIT]})

        self.assertEqual(found.url, f"{PEERTUBE_ORIGIN}/video-channels/talks")
        self.assertEqual((found.title, found.author), ("Talks", "video.example.org"))
        self.assertEqual(found.kind, "peertube-channel")
        # The smallest avatar that fills a 48 px row at twice the density.
        self.assertEqual(found.icon_url, f"{PEERTUBE_ORIGIN}/lazy-static/avatars/120.png")

    def test_finds_videos_with_their_channel(self):
        [found] = self.search("videos", {"data": [VIDEO_HIT]})

        self.assertEqual(found.url, f"{PEERTUBE_ORIGIN}/video-channels/talks")
        self.assertEqual(found.link, f"{PEERTUBE_ORIGIN}/videos/watch/{LONG_ID}")
        self.assertEqual(
            (found.title, found.author, found.kind), ("A talk", "Talks", "peertube-video")
        )
        self.assertEqual(found.icon_url, f"{PEERTUBE_ORIGIN}/lazy-static/thumbnails/talk.jpg")

    def test_asks_for_fifty_hits_without_sensitive_or_live_videos(self):
        requested: list[str] = []
        self.search("videos", {"data": []}, requested)
        query = parse_qs(urlsplit(requested[0]).query)

        self.assertEqual(query["search"], ["talks"])
        self.assertEqual(query["count"], ["50"])
        self.assertEqual((query["nsfw"], query["isLive"]), (["false"], ["false"]))

    def test_leaves_out_hits_it_cannot_read(self):
        broken = [
            "x",
            {"url": "ftp://video.example.org/c/x", "displayName": "X"},
            {"url": f"{PEERTUBE_ORIGIN}/c/x", "displayName": 5},
            {**CHANNEL_HIT, "avatars": 5},
        ]
        found = self.search("video-channels", {"data": broken})
        self.assertEqual([hit.icon_url for hit in found], [""])

        videos = [{**VIDEO_HIT, "channel": None}, {**VIDEO_HIT, "channel": {"displayName": "T"}}]
        self.assertEqual(self.search("videos", {"data": videos}), [])

    def test_a_failed_index_is_unavailable(self):
        for answer in (httpx2.Response(500), {"data": 5}, ["x"]):
            with self.subTest(answer=answer), self.assertRaises(DiscoveryError) as raised:
                self.search("video-channels", answer)
            self.assertEqual(raised.exception.reason, "peertube_unavailable")

    def test_the_index_comes_from_the_settings(self):
        requested: list[str] = []
        with self.settings(PEERTUBE_SEARCH_URL="https://index.example.org"):
            with serve({}, requested), self.assertRaises(DiscoveryError):
                discovery.peertube_channel_search("talks")
        self.assertTrue(requested[0].startswith("https://index.example.org/api/v1/search/"))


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

        page_ = Page.read(page(alternate("https://example.org/feed.xml")).encode())
        with feed_server(handler), http.deadline(0.05), self.assertRaises(DiscoveryError):
            website._linked_feeds(page_, "https://example.org/show")


class ExplainTest(SimpleTestCase):
    def test_a_missing_or_unreadable_feed_names_every_kind(self):
        for reason in ("not_found", "gone", "InvalidFeedError"):
            with self.subTest(reason=reason):
                self.assertIn("podcast, YouTube, PeerTube or Mediathek", discovery.explain(reason))
