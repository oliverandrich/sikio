# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta
from functools import partial
from unittest import mock

import httpx2
from crontask import scheduler
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from model_bakery import baker

from sikio import tasks
from sikio.feeds import refresh
from sikio.models import Feed, FeedKind, Subscription
from tests.feed_fixtures import podcast
from tests.utils import feed_server


def subscribed_feed(*, paused: bool = False, **fields) -> Feed:
    feed = baker.make(Feed, kind=FeedKind.PODCAST, **fields)
    baker.make(Subscription, feed=feed, paused=paused)
    return feed


class ClaimDueFeedsTest(TestCase):
    def claim(self) -> list[int]:
        """Runs the cron task and returns the feeds it enqueued."""
        with self.captureOnCommitCallbacks() as callbacks:
            tasks.claim_due_feeds.call()
        # Each callback is a partial of refresh_feed.enqueue with the feed's id.
        enqueued = []
        for callback in callbacks:
            assert isinstance(callback, partial)
            self.assertEqual(callback.func, tasks.refresh_feed.enqueue)
            enqueued.append(callback.args[0])
        return enqueued

    def test_claims_due_and_new_feeds(self):
        now = timezone.now()
        new = subscribed_feed(next_check_at=None)
        due = subscribed_feed(next_check_at=now - timedelta(minutes=5))
        nearly = subscribed_feed(next_check_at=now + timedelta(seconds=30))
        subscribed_feed(next_check_at=now + timedelta(hours=1))
        self.assertEqual(sorted(self.claim()), sorted([new.pk, due.pk, nearly.pk]))
        claimed = Feed.objects.filter(refresh_claimed_at__isnull=False)
        self.assertEqual(
            sorted(claimed.values_list("pk", flat=True)), sorted([new.pk, due.pk, nearly.pk])
        )

    def test_skips_feeds_without_an_active_subscription(self):
        subscribed_feed(paused=True)
        baker.make(Feed, kind=FeedKind.PODCAST)
        self.assertEqual(self.claim(), [])

    def test_counts_one_feed_once_however_many_subscribe(self):
        feed = subscribed_feed()
        baker.make(Subscription, feed=feed)
        self.assertEqual(self.claim(), [feed.pk])

    def test_skips_a_claimed_feed_until_its_claim_runs_out(self):
        now = timezone.now()
        subscribed_feed(refresh_claimed_at=now - timedelta(minutes=59))
        lost = subscribed_feed(refresh_claimed_at=now - timedelta(minutes=61))
        self.assertEqual(self.claim(), [lost.pk])
        self.assertEqual(self.claim(), [])

    def test_skips_rows_another_scheduler_holds(self):
        subscribed_feed()
        with CaptureQueriesContext(connection) as queries:
            self.claim()
        self.assertTrue(any("FOR UPDATE SKIP LOCKED" in q["sql"] for q in queries))

    def test_the_enqueued_refresh_fetches_and_releases_the_feed(self):
        feed = subscribed_feed(url="https://example.org/feed.xml")
        with (
            feed_server(lambda request: httpx2.Response(200, text=podcast())),
            self.captureOnCommitCallbacks(execute=True),
        ):
            tasks.claim_due_feeds.call()
        feed.refresh_from_db()
        self.assertEqual(feed.title, "Small Hours")
        self.assertIsNone(feed.refresh_claimed_at)

    def test_runs_every_five_minutes(self):
        self.assertIn(tasks.claim_due_feeds.name, [job.name for job in scheduler.get_jobs()])


class RefreshFeedTest(TestCase):
    def test_refreshes_the_feed_and_releases_its_claim(self):
        feed = subscribed_feed(
            url="https://example.org/feed.xml", refresh_claimed_at=timezone.now()
        )
        with feed_server(lambda request: httpx2.Response(200, text=podcast())):
            tasks.refresh_feed.call(feed.pk)
        feed.refresh_from_db()
        self.assertEqual(feed.title, "Small Hours")
        self.assertIsNone(feed.refresh_claimed_at)

    def test_releases_the_claim_after_an_error(self):
        feed = subscribed_feed(refresh_claimed_at=timezone.now())
        with (
            mock.patch.object(refresh, "refresh", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            tasks.refresh_feed.call(feed.pk)
        feed.refresh_from_db()
        self.assertIsNone(feed.refresh_claimed_at)

    def test_skips_a_feed_paused_while_queued(self):
        feed = subscribed_feed(paused=True, refresh_claimed_at=timezone.now())
        with mock.patch.object(refresh, "refresh") as refreshed:
            tasks.refresh_feed.call(feed.pk)
        refreshed.assert_not_called()
        feed.refresh_from_db()
        self.assertIsNone(feed.refresh_claimed_at)

    def test_ignores_a_deleted_feed(self):
        tasks.refresh_feed.call(0)
