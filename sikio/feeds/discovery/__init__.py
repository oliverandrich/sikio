# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resolves a pasted link or a search term into feeds to subscribe to.

A link may name a feed, a podcast's website, a page that embeds an episode of Podigee, a YouTube
channel, handle or video, a video's page on DjangoTV or PyVideo, a conference or talk on
media.ccc.de, or a show in Apple Podcasts. No personal API key is required.

Each platform has a module of its own; website.py reads any other page. Code outside this package
uses only the names in __all__.
"""

import re
from urllib.parse import parse_qs, urlsplit

from django.utils.translation import gettext as _

from sikio.feeds import http
from sikio.feeds.discovery.apple import (
    APPLE_HOSTS,
    apple_item,
    apple_link,
    directory_artwork,
    search,
)
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    Item,
    SearchResult,
    Stream,
    term_of,
)
from sikio.feeds.discovery.ccc import (
    ccc_conference_search,
    ccc_link,
    ccc_stream,
    ccc_talk_search,
)
from sikio.feeds.discovery.mediathek import Programme, mediathek_item, mediathek_search
from sikio.feeds.discovery.page import page_picture, site_icon
from sikio.feeds.discovery.peertube import (
    peertube_channel_search,
    peertube_item,
    peertube_stream,
    peertube_video_search,
    watched_video,
)
from sikio.feeds.discovery.polling import fetch
from sikio.feeds.discovery.website import entry_at, webpage
from sikio.feeds.discovery.youtube import (
    YOUTUBE_LINK_HOSTS,
    video_id_in,
    video_item,
    video_page,
    youtube_channel_search,
    youtube_link,
    youtube_video_search,
)
from sikio.feeds.parser import CCC_HOST, YOUTUBE_VIDEO, mediathek_feed
from sikio.models import FeedKind

__all__ = [
    "DiscoveryError",
    "Found",
    "Item",
    "Programme",
    "SearchResult",
    "Stream",
    "ccc_conference_search",
    "ccc_stream",
    "ccc_talk_search",
    "directory_artwork",
    "discover",
    "explain",
    "fetch",
    "intent",
    "item",
    "item_in",
    "mediathek_item",
    "mediathek_search",
    "page_picture",
    "peertube_channel_search",
    "peertube_page",
    "peertube_stream",
    "peertube_video_search",
    "search",
    "site_icon",
    "term_of",
    "video_page",
    "youtube_channel_search",
    "youtube_video_search",
]

# A link has a scheme, or is one word with a dot and two or more letters, like a host.
HOST_LIKE = re.compile(r"\A[^\s/]+\.[a-z]{2,}(?:[/?#:]\S*)?\Z", re.IGNORECASE)


def intent(text: str) -> tuple[str, str] | None:
    """Classifies one input line as ("link", address), ("search", term) or None when empty."""

    text = text.strip()
    if not text:
        return None
    if "://" in text or HOST_LIKE.match(text):
        return ("link", text)
    return ("search", text)


def discover(url: str) -> list[Found]:
    """The feeds a pasted link leads to. Raises DiscoveryError."""

    try:
        url = http.normalize(url)
    except http.UnsafeURLError as error:
        raise DiscoveryError(type(error).__name__) from error

    host = urlsplit(url).hostname
    if host in YOUTUBE_LINK_HOSTS:
        return [youtube_link(url)]
    if host in APPLE_HOSTS:
        return [apple_link(url)]
    if host == CCC_HOST and (found := ccc_link(url)) is not None:
        return [found]

    # refresh.poll() asks the configured MediathekViewWeb instance.
    if mediathek_feed(url):
        return [fetch(url)]
    return webpage(url)


def item(url: str) -> Item:
    """The single video or episode a link leads to. Raises DiscoveryError; see item_in()."""

    return item_in(url, discover(url))


def item_in(url: str, found: list[Found]) -> Item:
    """The single video or episode a link leads to, among the feeds discover() found for it.

    A link to a channel, a show or another page raises "not_an_item". A video missing from its
    channel's feed, which lists only the newest, is built from what YouTube states about it.
    """

    if found and (embedded := found[0].video_id):
        return video_item(found[0], embedded, short=False)

    parts = urlsplit(http.normalize(url))
    path = [part for part in parts.path.split("/") if part]
    if parts.hostname in YOUTUBE_LINK_HOSTS:
        video_id = video_id_in(parts.hostname or "", path, parse_qs(parts.query))
        if not YOUTUBE_VIDEO.match(video_id):
            raise DiscoveryError("not_an_item")
        return video_item(found[0], video_id, short=path[:1] == ["shorts"])
    if parts.hostname in APPLE_HOSTS:
        return apple_item(found[0], parts)

    # A watch link names its video by id; a page of another site may link a PeerTube feed too.
    if (video_id := watched_video(path)) and found and found[0].feed.kind == FeedKind.PEERTUBE:
        try:
            return peertube_item(found[0], video_id)
        except DiscoveryError:
            pass

    for each in found:
        if each.episode:
            return Item(each, each.episode)

    if (item := entry_at(found, parts.geturl())) is not None:
        return item

    raise DiscoveryError("not_an_item")


def peertube_page(url: str) -> Found:
    """The feed of a PeerTube channel's page that a search index named. Raises DiscoveryError.

    The index is untrusted, and the row showed its title, not the feed's. Only a PeerTube feed on
    the page's own host counts, so a row cannot lead to an unrelated feed.
    """

    host = urlsplit(http.normalize(url)).hostname
    for found in discover(url):
        if found.feed.kind == FeedKind.PEERTUBE and urlsplit(found.feed.url).hostname == host:
            return found
    raise DiscoveryError("not_found")


def explain(reason: str) -> str:
    """A DiscoveryError's reason in words, for the person who pasted the link."""

    match reason:
        case "UnsafeURLError":
            return _(
                "Please use a public http or https URL. Local and private addresses cannot be "
                "imported."
            )
        case "not_found" | "gone":
            return _(
                "No podcast, YouTube, PeerTube or Mediathek feed found. Try the show's RSS URL or "
                "the channel's URL."
            )
        case "youtube_unavailable":
            return _(
                "YouTube did not reveal this channel. Try its channel URL; private or unavailable "
                "videos cannot be resolved."
            )
        case "InvalidFeedError":
            return _("This source is not a supported podcast, YouTube, PeerTube or Mediathek feed.")
        case "TooLargeError":
            return _("This page or feed is too large to import. Try a direct feed URL.")
        case _:
            return _("Could not read this source. Please check the link or try again later.")
