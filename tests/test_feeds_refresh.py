# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx2
from django.test import TestCase, override_settings
from django.utils import timezone
from model_bakery import baker
from structlog.testing import capture_logs

from sikio.feeds import refresh
from sikio.feeds.parser import ParsedFeed
from sikio.models import Entry, Feed, FeedKind
from tests.feed_fixtures import (
    MEDIATHEK_FEED_URL,
    YOUTUBE_FEED_URL,
    YOUTUBE_SHORTS_URL,
    mediathek,
    podcast,
    youtube,
)
from tests.utils import feed_server

URL = "https://example.org/feed.xml"


def answering(status: int = 200, body: str = "", **headers: str):
    return feed_server(lambda request: httpx2.Response(status, headers=headers, text=body))


class MediathekPollTest(TestCase):
    def asked(self, url: str = MEDIATHEK_FEED_URL) -> tuple[list[str], refresh.Polled]:
        requested = []

        def handler(request):
            requested.append(str(request.url))
            return httpx2.Response(200, text=mediathek() if "mediathek" in url else podcast())

        with feed_server(handler):
            polled = refresh.poll(url)

        return requested, polled

    def test_asks_the_public_instance_by_default(self):
        requested, polled = self.asked()
        self.assertEqual(requested, [MEDIATHEK_FEED_URL])
        assert polled.feed is not None
        self.assertEqual(polled.feed.kind, FeedKind.MEDIATHEK)

    @override_settings(MEDIATHEK_URL="https://mvw.example.org")
    def test_asks_the_configured_instance_and_keeps_the_public_address(self):
        # Subscriptions and library files name the feed by its public address.
        requested, polled = self.asked()
        query = MEDIATHEK_FEED_URL.partition("?")[2]
        self.assertEqual(requested, [f"https://mvw.example.org/feed?{query}"])

        assert polled.feed is not None
        self.assertEqual(polled.feed.url, MEDIATHEK_FEED_URL)
        self.assertEqual(polled.feed.kind, FeedKind.MEDIATHEK)

    @override_settings(MEDIATHEK_URL="https://mvw.example.org")
    @override_settings(MEDIATHEK_URL="https://mvw.example.org")
    def test_an_address_in_another_case_is_asked_at_the_configured_instance(self):
        # Library and OPML imports store the address as the file writes it.
        requested, polled = self.asked("HTTPS://MediathekViewWeb.de/feed?query=x")
        self.assertEqual(requested, ["https://mvw.example.org/feed?query=x"])
        assert polled.feed is not None
        self.assertEqual(polled.feed.kind, FeedKind.MEDIATHEK)

    def test_a_redirect_of_the_public_instance_keeps_the_feed(self):
        def handler(request):
            if request.url.host == "mediathekviewweb.de":
                return httpx2.Response(
                    301, headers={"location": "https://www.mediathekviewweb.de/feed/"}
                )
            return httpx2.Response(200, text=mediathek())

        with feed_server(handler):
            polled = refresh.poll(MEDIATHEK_FEED_URL)

        assert polled.feed is not None
        self.assertEqual(polled.feed.url, MEDIATHEK_FEED_URL)

    def test_other_feeds_keep_their_address(self):
        self.assertEqual(self.asked(URL)[0], [URL])


class PollTest(TestCase):
    def test_parses_a_feed_with_its_validators(self):
        with answering(
            200, podcast(), etag='"v1"', **{"last-modified": "Fri, 18 Sep 2026 09:00:00 GMT"}
        ):
            polled = refresh.poll(URL)

        assert isinstance(polled.feed, ParsedFeed)
        self.assertEqual(polled.feed.title, "Small Hours")
        self.assertEqual(
            (polled.etag, polled.last_modified), ('"v1"', "Fri, 18 Sep 2026 09:00:00 GMT")
        )
        self.assertEqual((polled.error, polled.wait), ("", None))

    def test_resolves_relative_links_against_the_redirect_target(self):
        def handler(request):
            if request.url.path == "/feed.xml":
                return httpx2.Response(
                    301, headers={"location": "https://cdn.example.net/show/feed"}
                )
            return httpx2.Response(200, text=podcast().replace("https://audio.example.org/", ""))

        with feed_server(handler):
            feed = refresh.poll(URL).feed

        assert feed is not None
        self.assertEqual(feed.url, "https://cdn.example.net/show/feed")
        self.assertEqual(feed.entries[0].media_url, "https://cdn.example.net/show/1.mp3")

    def test_sends_the_stored_validators(self):
        sent = []

        def handler(request):
            sent.append(request.headers)
            return httpx2.Response(304)

        with feed_server(handler):
            polled = refresh.poll(URL, etag='"v1"', last_modified="yesterday")

        self.assertEqual(sent[0]["if-none-match"], '"v1"')
        self.assertEqual(sent[0]["if-modified-since"], "yesterday")
        self.assertTrue(polled.not_modified)
        self.assertIsNone(polled.feed)

    def test_an_etag_marked_as_compressed_is_sent_without_the_mark_too(self):
        # Apache marks the ETag of a gzip answer and then compares it with the unmarked one.
        cases = {'"v1-gzip"': '"v1-gzip", "v1"', 'W/"v1-gzip"': 'W/"v1-gzip", W/"v1"'}
        for stored, sent in cases.items():

            def handler(request, sent=sent):
                self.assertEqual(request.headers["if-none-match"], sent)
                return httpx2.Response(304)

            with self.subTest(stored), feed_server(handler):
                self.assertTrue(refresh.poll(URL, etag=stored).not_modified)

    def test_sends_no_empty_validators(self):
        sent = []

        def handler(request):
            sent.append(request.headers)
            return httpx2.Response(304)

        with feed_server(handler):
            refresh.poll(URL)

        self.assertNotIn("if-none-match", sent[0])
        self.assertNotIn("if-modified-since", sent[0])

    def test_waits_the_longer_of_max_age_and_ttl(self):
        with_ttl = podcast().replace("<channel>", "<channel><ttl>30</ttl>")
        for cache_control, body, wait in [
            ("max-age=600", podcast(), 600),
            ("public, max-age=3600", with_ttl, 3600),
            ("max-age=60", with_ttl, 1800),
            ("max-age=0", podcast(), None),
            ("max-age=0", with_ttl, 1800),
            ("no-store", podcast(), None),
        ]:
            with (
                self.subTest(cache_control),
                answering(200, body, **{"cache-control": cache_control}),
            ):
                self.assertEqual(refresh.poll(URL).wait, wait)

    def test_a_304_waits_its_max_age(self):
        with answering(304, **{"cache-control": "max-age=900"}):
            self.assertEqual(refresh.poll(URL).wait, 900)

    def test_a_missing_feed_is_gone(self):
        for status in (404, 410):
            with self.subTest(status), answering(status):
                self.assertEqual(refresh.poll(URL).error, "gone")

    def test_a_busy_server_names_its_wait(self):
        later = format_datetime(timezone.now() + timedelta(hours=2), usegmt=True)
        for status, retry_after, bounds in [
            (429, "120", (120, 120)),
            (503, later, (7100, 7200)),
            (503, "soon", None),
            (429, "-5", None),
        ]:
            with self.subTest(retry_after), answering(status, **{"retry-after": retry_after}):
                polled = refresh.poll(URL)

                self.assertEqual(polled.error, "unavailable")
                if bounds is None:
                    self.assertIsNone(polled.wait)
                else:
                    low, high = bounds
                    assert polled.wait is not None
                    self.assertTrue(low <= polled.wait <= high, polled.wait)

    def test_a_past_retry_date_asks_no_wait(self):
        past = format_datetime(datetime(2020, 1, 1, tzinfo=UTC), usegmt=True)
        with answering(503, **{"retry-after": past}):
            self.assertIn(refresh.poll(URL).wait, (None, 0))

    def test_another_status_is_unavailable(self):
        with answering(500):
            self.assertEqual(refresh.poll(URL).error, "unavailable")

    def test_names_fetch_and_parse_failures(self):
        with answering(200, "<html></html>"):
            self.assertEqual(refresh.poll(URL).error, "InvalidFeedError")
        self.assertEqual(refresh.poll("https://example.org:8080/feed").error, "UnsafeURLError")

    def test_marks_the_channels_shorts(self):
        def handler(request):
            if str(request.url) == YOUTUBE_SHORTS_URL:
                shorts = (
                    youtube()
                    .replace("abcdefghijk", "shortshort1")
                    .replace("<title>Good Channel</title>", "<title>Shorts</title>")
                )
                return httpx2.Response(200, text=shorts)

            both = youtube().replace(
                "</feed>",
                "<entry><id>yt:video:shortshort1</id><yt:videoId>shortshort1</yt:videoId>"
                "<title>Short</title></entry></feed>",
            )
            return httpx2.Response(200, text=both)

        with feed_server(handler):
            feed = refresh.poll(YOUTUBE_FEED_URL).feed

        assert feed is not None
        self.assertEqual(
            {e.video_id: e.short for e in feed.entries}, {"abcdefghijk": False, "shortshort1": True}
        )

    def test_a_failed_shorts_fetch_marks_nothing(self):
        def handler(request):
            if str(request.url) == YOUTUBE_SHORTS_URL:
                return httpx2.Response(404)
            return httpx2.Response(200, text=youtube())

        with feed_server(handler):
            feed = refresh.poll(YOUTUBE_FEED_URL).feed

        assert feed is not None
        self.assertEqual([e.short for e in feed.entries], [False])


@override_settings(FEED_POLL_MINUTES=60)
class RefreshTest(TestCase):
    def setUp(self):
        self.feed = baker.make(
            Feed, url=URL, title="Old", kind=FeedKind.PODCAST, last_error="unavailable"
        )

    def test_stores_the_feed_under_its_subscribed_url(self):
        def handler(request):
            if request.url.path == "/feed.xml":
                return httpx2.Response(301, headers={"location": "https://example.org/moved.xml"})
            return httpx2.Response(200, text=podcast(), headers={"etag": '"v2"'})

        with feed_server(handler):
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        self.assertEqual(
            (self.feed.url, self.feed.title, self.feed.etag), (URL, "Small Hours", '"v2"')
        )
        self.assertEqual(self.feed.last_error, "")
        self.assertEqual(Feed.objects.count(), 1)
        self.assertEqual(Entry.objects.filter(feed=self.feed).count(), 1)

    def test_a_304_updates_only_the_check(self):
        Feed.objects.filter(pk=self.feed.pk).update(etag='"v1"')
        self.feed.refresh_from_db()
        with answering(304, **{"cache-control": "max-age=10800"}):
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        self.assertEqual(
            (self.feed.title, self.feed.etag, self.feed.last_error), ("Old", '"v1"', "")
        )

        assert self.feed.last_checked_at and self.feed.next_check_at
        wait = self.feed.next_check_at - self.feed.last_checked_at
        self.assertTrue(timedelta(hours=3) <= wait <= timedelta(hours=3, minutes=10), wait)

    def test_a_failure_records_its_reason_and_retries_at_the_base_interval(self):
        with answering(500), capture_logs() as logs:
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        self.assertEqual((self.feed.title, self.feed.last_error), ("Old", "unavailable"))

        assert self.feed.last_checked_at and self.feed.next_check_at
        wait = self.feed.next_check_at - self.feed.last_checked_at
        self.assertTrue(timedelta(hours=1) <= wait <= timedelta(hours=1, minutes=7), wait)

        [log] = logs
        self.assertEqual(log["event"], "feed refresh failed")
        self.assertEqual(log["log_level"], "warning")
        self.assertEqual(
            (log["feed_id"], log["host"], log["reason"]),
            (self.feed.pk, "example.org", "unavailable"),
        )
        self.assertNotIn(URL, str(log))

    def test_a_failure_ignores_the_age_of_the_newest_entry(self):
        baker.make(Entry, feed=self.feed, published_at=timezone.now() - timedelta(days=30))
        with answering(500), capture_logs():
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        assert self.feed.last_checked_at and self.feed.next_check_at
        self.assertLess(self.feed.next_check_at - self.feed.last_checked_at, timedelta(hours=2))

    def test_a_failure_waits_as_long_as_the_server_asks(self):
        with answering(429, **{"retry-after": "7200"}), capture_logs():
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        assert self.feed.last_checked_at and self.feed.next_check_at
        self.assertGreaterEqual(
            self.feed.next_check_at - self.feed.last_checked_at, timedelta(hours=2)
        )
