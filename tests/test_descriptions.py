# SPDX-License-Identifier: AGPL-3.0-or-later
from unittest import mock

import httpx2
from django.core.cache import cache
from django.test import TestCase
from model_bakery import baker

from sikio.feeds import descriptions
from sikio.models import DescriptionFormat, Entry, Feed, FeedKind
from tests.feed_fixtures import described
from tests.test_feeds_discovery import serve
from tests.test_item import WATCH


class DescriptionTest(TestCase):
    def setUp(self):
        cache.clear()
        self.feed = baker.make(
            Feed,
            kind=FeedKind.YOUTUBE,
            url="https://www.youtube.com/feeds/videos.xml?channel_id=UC1",
        )
        # Built from oEmbed, as an import builds a video its channel's feed no longer lists.
        self.video = baker.make(
            Entry, feed=self.feed, title="An older video", video_id="abcdefghijk", description=""
        )

    def test_only_a_video_without_a_description_waits_for_one(self):
        self.assertTrue(descriptions.pending(self.video))
        described_video = baker.make(Entry, feed=self.feed, video_id="bcdefghijkl", description="x")
        podcast = baker.make(Entry, feed=baker.make(Feed, kind=FeedKind.PODCAST), description="")
        for entry in (described_video, podcast):
            with self.subTest(entry=entry.title):
                self.assertFalse(descriptions.pending(entry))

    def test_the_watch_page_fills_the_description_and_its_search_text(self):
        with serve({WATCH: described("Why the older video matters.")}):
            descriptions.load(self.video)
        stored = Entry.objects.get(pk=self.video.pk)
        self.assertEqual(stored.description, "Why the older video matters.")
        self.assertEqual(stored.description_format, DescriptionFormat.TEXT)
        self.assertEqual(stored.excerpt, "Why the older video matters.")
        self.assertIn("matters", stored.search_text)
        self.assertEqual(self.video.description, "Why the older video matters.")
        self.assertFalse(descriptions.pending(self.video))

    def test_a_failed_page_waits_an_hour_and_one_without_a_description_longer(self):
        cases = (
            ("failed", httpx2.Response(503), descriptions.RETRY_AFTER),
            # A video without a description would otherwise cost a fetch on every view.
            ("empty", described(""), descriptions.EMPTY_AFTER),
        )
        for case, answer, wait in cases:
            with self.subTest(case):
                cache.clear()
                with (
                    serve({WATCH: answer}),
                    mock.patch.object(cache, "add", wraps=cache.add) as add,
                ):
                    descriptions.load(self.video)
                self.assertEqual(add.call_args.args[2], wait)
                self.assertEqual(Entry.objects.get(pk=self.video.pk).description, "")
                self.assertFalse(descriptions.pending(self.video))

    def test_a_description_a_refresh_wrote_meanwhile_stays(self):
        Entry.objects.filter(pk=self.video.pk).update(description="From the feed.")
        with serve({WATCH: described("From the page.")}):
            descriptions.load(self.video)
        self.assertEqual(Entry.objects.get(pk=self.video.pk).description, "From the feed.")
        # The detail shows what the entry holds.
        self.assertEqual(self.video.description, "From the feed.")
