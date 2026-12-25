# SPDX-License-Identifier: AGPL-3.0-or-later
import hashlib
import hmac
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs

import httpx2
from django.test import TestCase
from django.utils import timezone
from model_bakery import baker

from sikio import tasks
from sikio.feeds import hub, store
from sikio.models import Entry, Feed, HubSubscription, Subscription
from tests.test_feeds_discovery import CHANNEL, CHANNEL_FEED
from tests.utils import feed_server

TOPIC = f"https://www.youtube.com/xml/feeds/videos.xml?channel_id={CHANNEL}"
DAY = timedelta(days=1)


def channel(**fields) -> Feed:
    return baker.make(Feed, url=CHANNEL_FEED, kind="youtube", **fields)


def followed(feed: Feed, **fields) -> Feed:
    baker.make(Subscription, feed=feed, **fields)
    return feed


class HubServer:
    """Answers the hub's subscribe endpoint and keeps the forms it received."""

    def __init__(self, status: int = 202) -> None:
        self.status = status
        self.forms: list[dict[str, str]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == hub.HUB, request.url
        form = parse_qs(request.content.decode())
        self.forms.append({key: values[0] for key, values in form.items()})
        return httpx2.Response(self.status)


class SyncTest(TestCase):
    def sync(self, server: HubServer | None = None, now=None):
        with feed_server(server or HubServer()):
            return hub.sync(now or timezone.now())

    def test_a_followed_channel_gets_a_subscription_and_the_hub_is_asked(self):
        feed = followed(channel())
        server = HubServer()
        [asked] = self.sync(server)
        subscription = HubSubscription.objects.get(feed=feed)
        self.assertEqual((asked.pk, subscription.state), (subscription.pk, "pending"))
        self.assertIsNotNone(subscription.requested_at)

        [form] = server.forms
        self.assertEqual(form["hub.mode"], "subscribe")
        self.assertEqual(form["hub.topic"], TOPIC)
        self.assertEqual(form["hub.callback"], f"https://testserver/websub/{subscription.token}")
        self.assertEqual(form["hub.secret"], subscription.secret)
        self.assertEqual(form["hub.lease_seconds"], "864000")

    def test_podcasts_playlists_and_paused_or_unfollowed_feeds_get_none(self):
        followed(baker.make(Feed, kind="podcast", url="https://example.org/feed.xml"))
        playlist = "https://www.youtube.com/feeds/videos.xml?playlist_id=UUSHabc"
        followed(baker.make(Feed, kind="youtube", url=playlist))
        followed(channel(), paused=True)
        self.sync()

        self.assertFalse(HubSubscription.objects.exists())

    def test_an_unfollowed_feed_loses_its_subscription(self):
        feed = channel()
        baker.make(HubSubscription, feed=feed, state="active")
        self.sync()
        self.assertFalse(HubSubscription.objects.exists())

    def test_the_hub_is_asked_again_when_due_and_never_after_a_denial(self):
        now = timezone.now()
        feed = followed(channel())
        pending = baker.make(HubSubscription, feed=feed, requested_at=now - DAY / 2)
        self.assertEqual(self.sync(now=now), [])

        HubSubscription.objects.filter(pk=pending.pk).update(requested_at=now - DAY)
        self.assertEqual(len(self.sync(now=now)), 1)

        HubSubscription.objects.filter(pk=pending.pk).update(
            state="active",
            requested_at=now - DAY * 9,
            lease_expires_at=now + DAY,
            renew_at=now - timedelta(seconds=1),
        )
        self.assertEqual(len(self.sync(now=now)), 1)

        HubSubscription.objects.filter(pk=pending.pk).update(state="denied", requested_at=None)
        self.assertEqual(self.sync(now=now), [])

    def test_a_lapsed_lease_makes_the_subscription_pending(self):
        now = timezone.now()
        feed = followed(channel())
        baker.make(
            HubSubscription,
            feed=feed,
            state="active",
            requested_at=now,
            lease_expires_at=now - timedelta(seconds=1),
            renew_at=now + DAY,
        )

        self.sync(now=now)

        self.assertEqual(HubSubscription.objects.get().state, "pending")

    def test_an_unreachable_hub_leaves_the_subscription_unasked(self):
        followed(channel())
        self.assertEqual(self.sync(HubServer(status=500)), [])
        self.assertIsNone(HubSubscription.objects.get().requested_at)

    def test_switched_off_nothing_happens(self):
        followed(channel())
        with self.settings(WEBSUB=False):
            self.assertEqual(self.sync(), [])
        self.assertFalse(HubSubscription.objects.exists())

    def test_the_hourly_task_syncs(self):
        followed(channel())
        with feed_server(HubServer()):
            tasks.sync_hub.call()
        self.assertIsNotNone(HubSubscription.objects.get().requested_at)


class VerifyTest(TestCase):
    def setUp(self):
        self.subscription = baker.make(HubSubscription, feed=channel())

    def test_the_hub_s_verification_activates_the_lease(self):
        now = timezone.now()
        hub.verify(self.subscription.token, TOPIC, 1000, now)
        self.subscription.refresh_from_db()

        self.assertEqual(self.subscription.state, "active")
        self.assertEqual(self.subscription.lease_expires_at, now + timedelta(seconds=1000))
        self.assertEqual(self.subscription.renew_at, now + timedelta(seconds=800))

    def test_a_lease_defaults_to_ten_days_and_is_capped_at_thirty(self):
        now = timezone.now()
        for lease, days in ((None, 10), (100 * 86_400, 30)):
            with self.subTest(lease=lease):
                hub.verify(self.subscription.token, TOPIC, lease, now)
                self.subscription.refresh_from_db()
                self.assertEqual(self.subscription.lease_expires_at, now + timedelta(days=days))

    def test_a_wild_lease_is_capped_without_failing(self):
        now = timezone.now()
        hub.verify(self.subscription.token, TOPIC, 10**15, now)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.lease_expires_at, now + timedelta(days=30))

    def test_another_topic_a_denied_subscription_or_an_unknown_token_is_refused(self):
        self.assertIsNone(hub.verify(self.subscription.token, TOPIC + "x", None))
        self.assertIsNone(hub.verify("unknown", TOPIC, None))

        hub.deny(self.subscription.token, TOPIC)
        self.assertIsNone(hub.verify(self.subscription.token, TOPIC, None))

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.state, "denied")


class AuthenticTest(TestCase):
    def test_each_algorithm_the_header_names_is_checked(self):
        subscription = baker.make(HubSubscription, feed=channel())
        body = b"<feed/>"
        for name in ("sha1", "sha256", "sha384", "sha512"):
            digest = hmac.new(subscription.secret.encode(), body, getattr(hashlib, name))
            with self.subTest(name=name):
                self.assertTrue(hub.authentic(subscription, f"{name}={digest.hexdigest()}", body))
                self.assertFalse(hub.authentic(subscription, f"{name}={digest.hexdigest()}", b"x"))

        for header in (None, "", "md5=00", "sha1", "sha1=zz", "sha1=\xe9\xe9"):
            with self.subTest(header=header):
                self.assertFalse(hub.authentic(subscription, header, body))


class PaceTest(TestCase):
    def setUp(self):
        self.feed = channel()
        now = timezone.now()
        self.subscription = baker.make(
            HubSubscription,
            feed=self.feed,
            state="active",
            lease_expires_at=now + DAY,
            renew_at=now + DAY / 2,
        )

    def test_an_announced_video_is_awaited_until_the_feed_holds_it(self):
        self.assertEqual(hub.pace(self.feed), "live")

        hub.announce(self.subscription, "abcdefghijk")
        self.feed.refresh_from_db()
        assert self.feed.next_check_at
        self.assertLessEqual(self.feed.next_check_at, timezone.now())
        self.assertEqual(hub.pace(self.feed), "awaiting")

        baker.make(Entry, feed=self.feed, external_id="yt:video:abcdefghijk")
        self.assertEqual(hub.pace(self.feed), "live")

    def test_a_push_without_a_video_keeps_the_awaited_one(self):
        hub.announce(self.subscription, "abcdefghijk")
        hub.announce(self.subscription, "")
        self.assertEqual(hub.pace(self.feed), "awaiting")

    def test_a_push_during_a_refresh_keeps_the_feed_due(self):
        from sikio.feeds import refresh

        def pushed_while_fetching(*args, **kwargs):
            hub.announce(self.subscription, "abcdefghijk")
            return refresh.Polled(not_modified=True)

        with mock.patch.object(refresh, "poll", side_effect=pushed_while_fetching):
            refresh.refresh(self.feed)

        self.feed.refresh_from_db()
        assert self.feed.next_check_at
        self.assertLessEqual(self.feed.next_check_at, timezone.now())

    def test_without_an_active_lease_or_with_the_hub_off_the_feed_polls(self):
        with self.settings(WEBSUB=False):
            self.assertEqual(hub.pace(self.feed), "polling")
        HubSubscription.objects.update(lease_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(hub.pace(self.feed), "polling")

    def test_a_live_feed_is_checked_once_a_day_and_an_awaiting_one_at_the_base_interval(self):
        now = timezone.now()
        baker.make(Entry, feed=self.feed, published_at=now - timedelta(minutes=5))
        live = store.next_check_at(self.feed, now, None)
        self.assertGreaterEqual(live - now, timedelta(hours=24))

        hub.announce(self.subscription, "abcdefghijk")
        awaiting = store.next_check_at(self.feed, now, None)
        self.assertLess(awaiting - now, timedelta(hours=2))


class CallbackTest(TestCase):
    def setUp(self):
        self.subscription = baker.make(HubSubscription, feed=channel())
        self.url = f"/websub/{self.subscription.token}"

    def verification(self, mode="subscribe", topic=TOPIC, url=None):
        params = {"hub.mode": mode, "hub.topic": topic, "hub.challenge": "c-1"}
        return self.client.get(url or self.url, params | {"hub.lease_seconds": "1000"})

    def push(self, body: bytes, signature: str | None = None, url=None):
        headers = {"X-Hub-Signature": signature} if signature else {}
        return self.client.post(
            url or self.url, body, content_type="application/atom+xml", headers=headers
        )

    def signed(self, body: bytes) -> str:
        secret = self.subscription.secret.encode()
        return "sha1=" + hmac.new(secret, body, hashlib.sha1).hexdigest()

    def test_a_verification_answers_the_challenge(self):
        answer = self.verification()
        self.assertEqual((answer.status_code, answer.content), (200, b"c-1"))
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.state, "active")

    def test_a_denial_is_recorded_and_anything_else_is_not_ours(self):
        self.assertEqual(self.verification(mode="denied").status_code, 200)

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.state, "denied")
        self.assertEqual(self.verification(mode="unsubscribe").status_code, 404)
        self.assertEqual(self.verification(topic="https://elsewhere").status_code, 404)
        self.assertEqual(self.verification(url="/websub/unknown").status_code, 404)

    def test_a_signed_push_announces_its_video(self):
        self.verification()
        body = b"<feed><entry><yt:videoId>abcdefghijk</yt:videoId></entry></feed>"
        answer = self.push(body, self.signed(body))
        self.assertEqual(answer.status_code, 204)

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.awaiting, "abcdefghijk")

    def test_an_unsigned_push_or_one_to_a_pending_subscription_is_ignored(self):
        body = b"<yt:videoId>abcdefghijk</yt:videoId>"
        self.assertEqual(self.push(body, self.signed(body)).status_code, 204)

        self.verification()
        self.assertEqual(self.push(body, "sha1=00").status_code, 204)

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.awaiting, "")

    def test_an_unknown_token_answers_gone_and_a_huge_body_too_large(self):
        self.assertEqual(self.push(b"<feed/>", url="/websub/unknown").status_code, 410)
        self.verification()
        self.assertEqual(self.push(b"x" * (hub.MAX_PUSH + 1)).status_code, 413)


class SubscriptionsPageTest(TestCase):
    def test_a_channel_says_whether_its_hub_announces_videos(self):
        alice = baker.make("sikio.User")
        self.client.force_login(alice)
        live = followed(channel(title="Live channel"), user=alice)
        now = timezone.now()
        baker.make(
            HubSubscription, feed=live, state="active", lease_expires_at=now + DAY, renew_at=now
        )
        other = f"https://www.youtube.com/feeds/videos.xml?channel_id=UC{'b' * 22}"
        followed(baker.make(Feed, url=other, kind="youtube", title="Polled"), user=alice)
        followed(baker.make(Feed, url="https://example.org/f.xml", kind="podcast"), user=alice)
        page = self.client.get("/subscriptions/").content.decode()

        self.assertEqual(page.count('data-hub="live"'), 1)
        self.assertEqual(page.count('data-hub="polling"'), 1)
