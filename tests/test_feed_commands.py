# SPDX-License-Identifier: AGPL-3.0-or-later
import tempfile
from pathlib import Path

import httpx2
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from model_bakery import baker

from sikio.models import (
    Delivery,
    Entry,
    Feed,
    FeedAlias,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Platforms,
    Subscription,
    User,
)
from tests.feed_fixtures import (
    MEDIATHEK_FEED_URL,
    MEDIATHEK_FILE,
    PEERTUBE_AUDIO,
    PEERTUBE_EMBED,
    PEERTUBE_FEED_URL,
    PEERTUBE_ORIGIN,
    mediathek,
    podcast,
)
from tests.test_feeds_discovery import instance, serve
from tests.utils import feed_server

FEED_URL = "https://example.org/feed.xml"
OTHER_URL = "https://example.org/other.xml"
SITE_URL = "https://example.org/"
SITE = f"""<html><head>
<link rel="alternate" type="application/rss+xml" href="{FEED_URL}">
<link rel="alternate" type="application/rss+xml" href="{OTHER_URL}">
</head></html>"""


ROUTES = {
    FEED_URL: lambda: httpx2.Response(200, text=podcast(), headers={"ETag": '"v1"'}),
    OTHER_URL: lambda: httpx2.Response(200, text=podcast("Other Show")),
    SITE_URL: lambda: httpx2.Response(200, text=SITE, headers={"Content-Type": "text/html"}),
}


def answer(request: httpx2.Request) -> httpx2.Response:
    route = ROUTES.get(str(request.url))
    return route() if route else httpx2.Response(404)


class CommandTestCase(TestCase):
    def setUp(self):
        base_dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(override_settings(BASE_DIR=base_dir))
        self.enterContext(feed_server(answer))

    def run_command(self, *args, **options) -> str:
        name = args[0]
        with self.assertLogs(name, "INFO") as logs:
            call_command(*args, **options)
        return "\n".join(logs.output)


class SubscribeTest(CommandTestCase):
    def setUp(self):
        super().setUp()
        self.user = baker.make(User, username="alice")

    def test_subscribes_an_account_to_a_feed(self):
        output = self.run_command("subscribe", "alice", FEED_URL)
        feed = Feed.objects.get(url=FEED_URL)
        self.assertEqual(feed.title, "Small Hours")
        self.assertEqual(feed.etag, '"v1"')
        self.assertTrue(Entry.objects.filter(feed=feed).exists())

        subscription = Subscription.objects.get(user=self.user, feed=feed)
        self.assertEqual(subscription.delivery, Delivery.INBOX)
        self.assertIn("Small Hours", output)

    def test_a_second_subscribe_changes_nothing(self):
        self.run_command("subscribe", "alice", FEED_URL)
        output = self.run_command("subscribe", "alice", FEED_URL, delivery="queue")
        self.assertIn("was already subscribed", output)
        self.assertEqual(Subscription.objects.get().delivery, Delivery.INBOX)

    def test_delivery_and_existing_reach_the_library(self):
        self.run_command("subscribe", "alice", FEED_URL, delivery="queue")
        self.assertEqual(Subscription.objects.get().delivery, Delivery.QUEUE)
        self.assertEqual(PlaybackState.objects.get().queue_rank, 1)

        Subscription.objects.all().delete()
        PlaybackState.objects.all().delete()
        self.run_command("subscribe", "alice", FEED_URL, existing="none")
        self.assertEqual(PlaybackState.objects.get().status, PlaybackStatus.ARCHIVED)

    def test_a_page_with_several_feeds_lists_them(self):
        with self.assertRaisesMessage(CommandError, "--pick") as raised:
            call_command("subscribe", "alice", SITE_URL)
        self.assertIn(f"1. Small Hours {FEED_URL}", str(raised.exception))
        self.assertIn(f"2. Other Show {OTHER_URL}", str(raised.exception))
        self.assertFalse(Feed.objects.exists())

    def test_pick_chooses_one_of_several_feeds(self):
        self.run_command("subscribe", "alice", SITE_URL, pick=2)
        self.assertEqual(Subscription.objects.get().feed.url, OTHER_URL)

    def test_a_pick_out_of_range_is_refused(self):
        with self.assertRaisesMessage(CommandError, "--pick"):
            call_command("subscribe", "alice", SITE_URL, pick=3)
        self.assertFalse(Feed.objects.exists())

    def test_the_url_the_feed_was_found_under_becomes_an_alias(self):
        def moved(request):
            if request.url.path == "/old.xml":
                return httpx2.Response(301, headers={"Location": FEED_URL})
            return answer(request)

        with feed_server(moved):
            self.run_command("subscribe", "alice", "https://example.org/old.xml")

        self.assertEqual(
            list(FeedAlias.objects.values_list("url", flat=True)), ["https://example.org/old.xml"]
        )

    def test_the_username_is_normalized_as_at_sign_in(self):
        self.run_command("subscribe", " Alice ", FEED_URL)
        self.assertEqual(Subscription.objects.get().user, self.user)

    def test_an_unknown_account_is_refused(self):
        with self.assertRaisesMessage(CommandError, "bob"):
            call_command("subscribe", "bob", FEED_URL)

    def test_a_link_without_a_feed_is_refused_with_the_reason(self):
        with self.assertRaisesMessage(CommandError, "gone"):
            call_command("subscribe", "alice", "https://example.org/missing.xml")
        self.assertFalse(Feed.objects.exists())

    def test_a_platform_that_is_off_takes_no_new_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        with self.assertRaisesMessage(CommandError, "podcast"):
            call_command("subscribe", "alice", FEED_URL)
        self.assertFalse(Subscription.objects.exists())


class PeerTubeSubscribeTest(CommandTestCase):
    CHANNEL = f"{PEERTUBE_ORIGIN}/c/talks/videos"

    def setUp(self):
        super().setUp()
        self.user = baker.make(User, username="alice")
        self.enterContext(serve({self.CHANNEL: "<html></html>", **instance()}))

    def test_subscribes_an_account_to_a_channel(self):
        self.run_command("subscribe", "alice", self.CHANNEL)
        feed = Feed.objects.get(url=PEERTUBE_FEED_URL)
        self.assertEqual(feed.kind, FeedKind.PEERTUBE)

        entry = Entry.objects.get(feed=feed)
        self.assertEqual((entry.embed_url, entry.audio_url), (PEERTUBE_EMBED, PEERTUBE_AUDIO))
        self.assertTrue(Subscription.objects.filter(user=self.user, feed=feed).exists())

    def test_peertube_switched_off_takes_no_new_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"peertube": False})
        with self.assertRaisesMessage(CommandError, "peertube"):
            call_command("subscribe", "alice", self.CHANNEL)
        self.assertFalse(Subscription.objects.exists())


class MediathekSubscribeTest(CommandTestCase):
    def setUp(self):
        super().setUp()
        self.user = baker.make(User, username="alice")
        self.enterContext(serve({MEDIATHEK_FEED_URL: mediathek()}))

    def test_subscribes_an_account_to_a_search_feed(self):
        self.run_command("subscribe", "alice", MEDIATHEK_FEED_URL)
        feed = Feed.objects.get(url=MEDIATHEK_FEED_URL)

        self.assertEqual(
            (feed.kind, feed.title), (FeedKind.MEDIATHEK, "Die Sendung mit der Maus · ARD")
        )
        self.assertEqual(Entry.objects.get(feed=feed).media_url, MEDIATHEK_FILE)
        self.assertTrue(Subscription.objects.filter(user=self.user, feed=feed).exists())

    def test_the_mediathek_switched_off_takes_no_new_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"mediathek": False})
        with self.assertRaisesMessage(CommandError, "mediathek"):
            call_command("subscribe", "alice", MEDIATHEK_FEED_URL)
        self.assertFalse(Subscription.objects.exists())


class RefreshTest(CommandTestCase):
    def setUp(self):
        super().setUp()
        baker.make(User, username="alice")
        self.run_command("subscribe", "alice", FEED_URL)
        self.feed = Feed.objects.get()
        Entry.objects.all().delete()

    def test_refreshes_a_feed_by_id(self):
        output = self.run_command("refresh", str(self.feed.pk))
        self.assertTrue(Entry.objects.filter(feed=self.feed).exists())
        self.assertIn("ok, 1 entries", output)

    def test_refreshes_a_feed_by_its_url_or_an_alias(self):
        FeedAlias.objects.create(feed=self.feed, url="https://example.org/old.xml")

        for url in (FEED_URL, "https://example.org/old.xml"):
            with self.subTest(url):
                Entry.objects.all().delete()
                self.run_command("refresh", url)
                self.assertTrue(Entry.objects.filter(feed=self.feed).exists())

    def test_a_not_modified_feed(self):
        with feed_server(lambda _: httpx2.Response(304)):
            output = self.run_command("refresh", str(self.feed.pk))
        self.assertIn("not modified", output)

    def test_a_failure_is_reported(self):
        with feed_server(lambda _: httpx2.Response(410)):
            output = self.run_command("refresh", str(self.feed.pk))
        self.assertIn("gone", output)
        self.feed.refresh_from_db()
        self.assertEqual(self.feed.last_error, "gone")

    def test_an_unknown_feed_is_refused(self):
        for key in ("999999", "https://example.org/unknown.xml"):
            with self.subTest(key), self.assertRaisesMessage(CommandError, key):
                call_command("refresh", key)
