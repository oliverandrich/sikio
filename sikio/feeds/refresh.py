# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetches a stored feed again with a conditional GET and stores the result."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlsplit

import structlog
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

from sikio.feeds import http, hub, parser, store
from sikio.feeds.parser import ParsedFeed
from sikio.models import Feed, FeedKind

logger = structlog.get_logger(__name__)

MAX_AGE = re.compile(r"(?:^|[,\s])max-age=(\d+)", re.IGNORECASE)
SHORTS_PLAYLIST = "https://www.youtube.com/feeds/videos.xml?playlist_id=UUSH"
CCC_API = "https://api.media.ccc.de/public"


@dataclass(frozen=True)
class Polled:
    """One fetch of a feed: a parsed feed, a 304, or an error."""

    feed: ParsedFeed | None = None
    not_modified: bool = False
    # The reason of a failed fetch, such as "gone", "unavailable" or an exception's name.
    error: str = ""
    # Seconds the server asked to wait before the next fetch.
    wait: int | None = None
    etag: str = ""
    last_modified: str = ""


def poll(url: str, etag: str = "", last_modified: str = "") -> Polled:
    """Fetches `url`, sending the stored validators, and parses a 200 response.

    A MediathekViewWeb feed under the public address is asked at `MEDIATHEK_URL`. It is parsed
    under the public address, after any redirect too, so subscriptions keep naming it.
    """

    if etag.endswith('-gzip"'):
        # Apache marks the ETag of a compressed answer, but compares it with the unmarked one.
        etag = f'{etag}, {etag.removesuffix('-gzip"')}"'

    headers = {"If-None-Match": etag, "If-Modified-Since": last_modified}
    mediathek = parser.mediathek_feed(url)
    asked = _mediathek_at(url) if mediathek else url
    try:
        response = http.get(
            asked, headers={name: value for name, value in headers.items() if value}
        )
    except http.FetchError as error:
        return Polled(error=type(error).__name__)

    return answered(response, url if mediathek else None)


def _without_talks(response: http.Response) -> Polled:
    """The empty feed of a conference that has released no talk; "gone" for an unknown one.

    The feed answers both alike, so the API of media.ccc.de decides.
    """

    conference = parser.ccc_conference(response.url)
    try:
        stated = http.get(f"{CCC_API}/conferences/{quote(conference, safe='')}")
        if stated.status != 200:
            return _refused(stated)
        title = json.loads(stated.body)["title"]
    except http.FetchError, ValueError, KeyError, TypeError:
        title = None

    if not isinstance(title, str) or not title.strip():
        return Polled(error="unavailable")
    return Polled(feed=parser.no_talks(response.url, title.strip()))


def _mediathek_at(url: str) -> str:
    """The public instance's feed address, moved to the configured instance."""

    instance = urlsplit(settings.MEDIATHEK_URL)
    return urlsplit(url)._replace(scheme=instance.scheme, netloc=instance.netloc).geturl()


def answered(response: http.Response, stored_as: str | None = None) -> Polled:
    """Reads a response to a feed request.

    `stored_as` names the feed when it was asked at another address. A conference on
    media.ccc.de without talks is an empty feed.
    """

    if response.status == 304:
        return Polled(not_modified=True, wait=_max_age(response))

    if response.status != 200:
        return _refused(response)

    try:
        # Relative links resolve against the URL that answered, after any redirect.
        # A feed asked at another address resolves against its stored one.
        parsed = parser.parse(response.body, stored_as or response.url)
    except parser.NoTalksError:
        return _without_talks(response)
    except parser.InvalidFeedError:
        return Polled(error="InvalidFeedError")

    _mark_shorts(parsed)

    ttl = parsed.ttl * 60 if parsed.ttl else None
    return Polled(
        feed=parsed,
        wait=max(filter(None, (_max_age(response), ttl)), default=None),
        etag=response.headers.get("etag", ""),
        last_modified=response.headers.get("last-modified", ""),
    )


def _refused(response: http.Response) -> Polled:
    """The failure a status other than 200 or 304 stands for."""

    # 404 and 410 are permanent, unlike a temporary outage.
    if response.status in (404, 410):
        return Polled(error="gone")
    if response.status in (429, 503):
        return Polled(error="unavailable", wait=_retry_after(response))
    return Polled(error="unavailable")


def refresh(feed: Feed) -> Polled:
    """Polls `feed` and stores the result, a 304 or the failure. Returns the poll.

    A hub's push during the poll leaves the feed due, since this poll may predate the video.
    """

    started = timezone.now()
    polled = _refresh(feed)
    if hub.announced_since(feed, started):
        Feed.objects.filter(pk=feed.pk).update(next_check_at=timezone.now())
    return polled


def _refresh(feed: Feed) -> Polled:
    polled = poll(feed.url, feed.etag, feed.last_modified)
    if polled.feed:
        # A redirect leaves the feed at the URL it was subscribed under.
        polled.feed.url = feed.url
        store.store(
            polled.feed, wait=polled.wait, etag=polled.etag, last_modified=polled.last_modified
        )
        return polled

    now = timezone.now()
    if polled.not_modified:
        last_error, next_check = "", store.next_check_at(feed, now, polled.wait)
        store.continue_search(feed)
    else:
        # A private feed URL may carry a token, so the log names only its host.
        logger.warning(
            "feed refresh failed",
            feed_id=feed.pk,
            feed_title=feed.title,
            host=urlsplit(feed.url).hostname,
            reason=polled.error,
        )

        # A failure carries no publishing date, so the retry waits the base interval.
        last_error = polled.error
        next_check = store.next_check_at(feed, now, polled.wait, paced=False)

    Feed.objects.filter(pk=feed.pk).update(
        last_checked_at=now, last_error=last_error, next_check_at=next_check
    )
    return polled


def _mark_shorts(parsed: ParsedFeed) -> None:
    """Marks the Shorts of a YouTube channel feed, which the feed itself does not mark.

    The channel's Shorts playlist has its own feed. A failed fetch of it marks nothing.
    """

    if parsed.kind != FeedKind.YOUTUBE:
        return

    # The parser builds the page URL from the validated channel id, "UC" and 22 characters.
    channel_id = parsed.page_url.rpartition("/")[2]
    shorts = _poll_shorts(SHORTS_PLAYLIST + channel_id.removeprefix("UC"))
    for entry in parsed.entries:
        entry.short = entry.video_id in shorts


def _poll_shorts(url: str) -> set[str]:
    try:
        response = http.get(url)
        return {entry.video_id for entry in parser.parse(response.body, response.url).entries}
    except http.FetchError, parser.InvalidFeedError:
        return set()


def _max_age(response: http.Response) -> int | None:
    match = MAX_AGE.search(",".join(response.headers.get_list("cache-control")))
    return int(match[1]) if match else None


def _retry_after(response: http.Response) -> int | None:
    """`Retry-After` as seconds from now; the header holds seconds or an HTTP date."""

    value = response.headers.get("retry-after", "").strip()
    if value.isdigit():
        return int(value)

    try:
        at: datetime = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    return max(int((at - timezone.now()).total_seconds()), 0) if at.tzinfo else None


def explain(reason: str) -> str:
    """A failed poll's reason in words, for the account whose subscription it concerns; "" for
    none."""

    match reason:
        case "":
            return ""
        case "InvalidFeedError" | "UnsupportedEncodingError":
            return _("The address no longer serves a feed Sikio can read.")
        case "gone":
            return _("The address no longer exists on its server.")
        case "TooLargeError":
            return _("The feed is larger than Sikio reads.")
        case "TooManyRedirectsError":
            return _("The address redirects too often.")
        case "UnsafeURLError":
            return _("The address leads somewhere Sikio does not fetch from.")
        case _:
            return _("The server could not be reached. Sikio will try again.")
