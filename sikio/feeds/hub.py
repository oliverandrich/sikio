# SPDX-License-Identifier: AGPL-3.0-or-later
"""WebSub subscriptions of YouTube channel feeds at Google's hub.

YouTube's feeds name no hub; Google documents its hub and a topic URL per channel instead.
Podcasts, playlists and PeerTube offer none and keep polling. A shared feed has one
subscription, whatever the number of accounts that follow it. A push only brings the feed's
next check forward; the refresh reads the feed itself.
"""

import hmac
import re
import secrets
from datetime import datetime, timedelta
from typing import Literal

from django.conf import settings
from django.db.models import Exists, F, OuterRef, Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from sikio.feeds import http
from sikio.models import Entry, Feed, HubState, HubSubscription, Subscription

HUB = "https://pubsubhubbub.appspot.com/subscribe"
TOPIC = "https://www.youtube.com/xml/feeds/videos.xml?channel_id="
# The spec's suggested default; the hub grants its own lease when it verifies.
LEASE = timedelta(days=10)
# The longest lease taken from a hub, so a wild value cannot overflow a timestamp.
MAX_LEASE = timedelta(days=30)
# A pending subscription is asked again after a day; an unreachable callback never verifies.
RETRY = timedelta(days=1)
# YouTube pushes one entry of a few kilobytes; a larger body is no push.
MAX_PUSH = 1_000_000
HUB_TIMEOUT = 15.0
ALGORITHMS = frozenset({"sha1", "sha256", "sha384", "sha512"})
HEX = re.compile(r"[0-9a-fA-F]+")
VIDEO_ID = re.compile(rb"<yt:videoId>([A-Za-z0-9_-]{11})</yt:videoId>")

Pace = Literal["live", "awaiting", "polling"]


def enabled() -> bool:
    """Whether this instance subscribes at hubs; WEBSUB turns it off."""

    return settings.WEBSUB


def topic(feed: Feed) -> str:
    return TOPIC + (feed.channel_id or "")


def sync(now: datetime) -> list[HubSubscription]:
    """Brings the subscriptions in line with the followed channel feeds and asks the hub for
    those due. Returns the subscriptions it asked for.

    Unfollowed feeds lose their subscription, and a later push to its token gets 410. A lapsed
    lease makes a subscription pending again. Pending ones are asked again after a day, active
    ones at four fifths of their lease. A denial is final.
    """

    if not enabled():
        return []

    HubSubscription.objects.exclude(Exists(_followed("feed"))).delete()
    HubSubscription.objects.filter(state=HubState.ACTIVE, lease_expires_at__lt=now).update(
        state=HubState.PENDING
    )

    # Channel feeds only: a playlist's feed has no topic at the hub.
    missing = Feed.objects.filter(
        Exists(_followed("pk")),
        kind="youtube",
        url__contains="channel_id=",
        hub_subscription__isnull=True,
    )
    HubSubscription.objects.bulk_create(
        [HubSubscription(feed=feed, token=_random(), secret=_random()) for feed in missing],
        ignore_conflicts=True,
    )

    due = HubSubscription.objects.filter(
        Q(state=HubState.PENDING, requested_at__isnull=True)
        | Q(state=HubState.PENDING, requested_at__lte=now - RETRY)
        # Asked once per lease: a request after renew_at waits for the next verification.
        | Q(state=HubState.ACTIVE, renew_at__lte=now)
        & (Q(requested_at__isnull=True) | Q(requested_at__lt=F("renew_at")))
    ).select_related("feed")
    return [each for each in due if _request(each, now)]


def _followed(feed: str) -> QuerySet[Subscription]:
    """An unpaused subscription of the feed that OuterRef(`feed`) names."""

    return Subscription.objects.filter(feed=OuterRef(feed), paused=False)


def _request(subscription: HubSubscription, now: datetime) -> bool:
    """Asks the hub to subscribe; it answers at once and verifies the callback later."""

    callback = settings.SITE_URL + reverse("websub", args=[subscription.token])
    form = {
        "hub.mode": "subscribe",
        "hub.topic": topic(subscription.feed),
        "hub.callback": callback,
        "hub.secret": subscription.secret,
        "hub.lease_seconds": str(int(LEASE.total_seconds())),
    }
    try:
        answer = http.post(HUB, form, timeout=HUB_TIMEOUT)
    except http.FetchError:
        return False

    if not 200 <= answer.status < 300:
        return False

    HubSubscription.objects.filter(pk=subscription.pk).update(requested_at=now)
    subscription.requested_at = now
    return True


def verify(
    token: str, requested_topic: str | None, lease_seconds: int | None, now: datetime | None = None
) -> HubSubscription | None:
    """Activates the subscription when the hub verifies it for its own topic; None otherwise.

    The lease starts now and `renew_at` lies four fifths into it. A denied one stays denied.
    """

    subscription = _for_topic(token, requested_topic)
    if subscription is None or subscription.state == HubState.DENIED:
        return None

    now = now or timezone.now()

    # Clamped as seconds, since a wild value overflows timedelta.
    seconds = min(lease_seconds or int(LEASE.total_seconds()), int(MAX_LEASE.total_seconds()))
    lease = timedelta(seconds=seconds)

    subscription.state = HubState.ACTIVE
    subscription.verified_at = now
    subscription.lease_expires_at = now + lease
    subscription.renew_at = now + lease * 4 / 5
    subscription.save(update_fields=["state", "verified_at", "lease_expires_at", "renew_at"])
    return subscription


def deny(token: str, requested_topic: str | None) -> HubSubscription | None:
    """Marks the subscription denied when the hub refuses its topic."""

    subscription = _for_topic(token, requested_topic)
    if subscription is not None:
        subscription.state = HubState.DENIED
        subscription.save(update_fields=["state"])
    return subscription


def _for_topic(token: str, requested_topic: str | None) -> HubSubscription | None:
    # A verification names its topic; another topic is not this subscription's request.
    subscription = HubSubscription.objects.filter(token=token).select_related("feed").first()
    if subscription is None or requested_topic != topic(subscription.feed):
        return None
    return subscription


def authentic(subscription: HubSubscription, signature: str | None, body: bytes) -> bool:
    """Whether `signature`, the X-Hub-Signature header, signs `body` with the secret.

    The header names its algorithm: sha1, sha256, sha384 or sha512.
    """

    method, _, given = (signature or "").partition("=")
    if method not in ALGORITHMS or not HEX.fullmatch(given):
        return False
    expected = hmac.new(subscription.secret.encode(), body, method).hexdigest()
    return hmac.compare_digest(expected, given.lower())


def announce(subscription: HubSubscription, video_id: str, now: datetime | None = None) -> None:
    """Records the video a push announced and brings the feed's next check forward.

    A push without a video id keeps an awaited one, which the feed may still lack.
    """

    now = now or timezone.now()
    Feed.objects.filter(pk=subscription.feed_id).update(next_check_at=now)

    subscription.announced_at = now
    fields = ["announced_at"]
    if video_id:
        subscription.awaiting = video_id
        fields.append("awaiting")
    subscription.save(update_fields=fields)


def announced_since(feed: Feed, started: datetime) -> bool:
    """Whether a push arrived for `feed` since `started`, such as during its refresh."""

    return HubSubscription.objects.filter(feed=feed, announced_at__gte=started).exists()


def video_id(body: bytes) -> str:
    """The id of the video a push names, or ""."""

    found = VIDEO_ID.search(body)
    return found[1].decode() if found else ""


def pace(feed: Feed) -> Pace:
    """How often the feed polls: "live" once a day, since its hub announces new videos;
    "awaiting" at the base interval, since an announced video is not stored yet; "polling" as
    usual, without an active, unexpired subscription or with the hub turned off."""

    # A podcast or a playlist has no subscription, so it costs no query.
    if not enabled() or feed.channel_id is None:
        return "polling"

    subscription = HubSubscription.objects.all().live().filter(feed=feed).first()
    if subscription is None:
        return "polling"
    if (
        subscription.awaiting
        and not Entry.objects.filter(
            feed=feed, external_id=f"yt:video:{subscription.awaiting}"
        ).exists()
    ):
        return "awaiting"
    return "live"


def live(feed_ids: list[int]) -> set[int]:
    """Which of `feed_ids` have an active, unexpired subscription."""

    if not enabled():
        return set()
    live = HubSubscription.objects.all().live().filter(feed_id__in=feed_ids)
    return set(live.values_list("feed_id", flat=True))


def _random() -> str:
    # 32 random bytes, URL-safe, so a token is a path segment nobody guesses.
    return secrets.token_urlsafe(32)
