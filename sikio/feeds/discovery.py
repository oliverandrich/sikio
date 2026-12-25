# SPDX-License-Identifier: AGPL-3.0-or-later
"""Resolves a pasted link or a search term into feeds to subscribe to.

A link may name a feed, a podcast's website, a page that embeds an episode of Podigee, a YouTube
channel, handle or video, a video's page on DjangoTV or PyVideo, a conference or talk on
media.ccc.de, or a show in Apple Podcasts. No personal API key is required.
"""

import json
import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import cached_property
from datetime import UTC, datetime
from html.parser import HTMLParser
from operator import itemgetter
from typing import Any, Literal
from urllib.parse import parse_qs, parse_qsl, quote, unquote, urlencode, urlsplit

from django.conf import settings
from django.utils.translation import gettext as _

from sikio.feeds import http, refresh, search_rank
from sikio.feeds.parser import (
    CCC_HOST,
    CCC_PUBLIC,
    DJANGOTV_HOSTS,
    YOUTUBE_CHANNEL,
    YOUTUBE_HOSTS,
    YOUTUBE_VIDEO,
    MAX_VALUE,
    MEDIATHEK_PUBLIC,
    MEDIATHEK_VARIANT,
    ParsedEntry,
    MAX_NOTES,
    ParsedFeed,
    ccc_feed,
    ccc_page,
    duration,
    embedded_video,
    external_id,
    excerpt,
    mediathek_feed,
    mediathek_id,
    one_per_programme,
    parse_date,
    split_link,
)
from sikio.models import DescriptionFormat, Feed, FeedKind

# Hosts of YouTube links people paste; parser.YOUTUBE_HOSTS serve the pages and feeds.
YOUTUBE_LINK_HOSTS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtu.be",
)
# The consent choice "reject all". In the EU, YouTube answers every page with a consent page
# without it.
YOUTUBE_CONSENT = {"Cookie": "SOCS=CAI"}
# Sites that index videos of YouTube channels. Any other page may embed a video beside its feed.
VIDEO_INDEX_HOSTS = (*DJANGOTV_HOSTS, "pyvideo.org", "www.pyvideo.org")
# The feeds of a conference on media.ccc.de in one of its video formats.
CCC_VIDEO_FEED = re.compile(r"\A(?:mp4|webm|av1)(?:-[hl]q)?\.xml\Z")
# The conference a link in one of its pages names.
CCC_CONFERENCE_LINK = re.compile(r'href="(?:https://media\.ccc\.de)?/c/([^/?#"]+)')
APPLE_HOSTS = ("podcasts.apple.com", "itunes.apple.com")
APPLE_ORIGIN = "https://itunes.apple.com"
# A link has a scheme, or is one word with a dot and two or more letters, like a host.
HOST_LIKE = re.compile(r"\A[^\s/]+\.[a-z]{2,}(?:[/?#:]\S*)?\Z", re.IGNORECASE)
FEED_TYPES = ("application/rss+xml", "application/atom+xml")
FEED_PATH = re.compile(r"(?:\.(?:rss|xml)|/(?:feed|rss)/?)\Z", re.IGNORECASE)
INITIAL_DATA = re.compile(r"(?:var\s+)?ytInitialData\s*=\s*(\{.*\});?\s*\Z", re.DOTALL)
# The configuration of Podigee's player: the episode's page, then `/embed`.
PODIGEE_EPISODE = re.compile(r"\A(https://[^/?#\s]+/[^?#\s]+)/embed(?:[?#]|\Z)")
APPLE_ID = re.compile(r"/id(\d+)(?:/|\Z)")
# Link discovery fetches at most this many candidates, to bound requests to a third party.
MAX_CANDIDATES = 5
SEARCH_HITS = 50
# Seconds to look up a conference the list of media.ccc.de leaves out.
CCC_LOOKUP_SECONDS = 2
YOUTUBE_HITS = 20
# YouTube's result filters for channels and for videos.
YOUTUBE_CHANNELS = "EgIQAg=="
YOUTUBE_VIDEOS = "EgIQAQ=="
JSON_BYTES = 1_000_000
# A page read for its pictures: a broadcaster's page or a website's head.
PAGE_BYTES = 2_000_000
# The picture view holds one of a few slots while it reads a page, so a hanging page is cut off.
PAGE_TIMEOUT = 5
# The width in an icon's `sizes`, such as "180x180". Pages are untrusted, so only ASCII digits.
ICON_SIZE = re.compile(r"\A([0-9]{1,5})[xX]")
# One page per Mediathek search; its maintainer asks for sparing use. Variants take part of it.
MEDIATHEK_HITS = 75
MEDIATHEK_BYTES = 2_000_000
# A series feed asks for one page of this many programmes.
MEDIATHEK_PAGE = 20
# A series subscribed with every present item is fetched once with this many.
MEDIATHEK_WHOLE = 100
# A programme's description travels in the page's signed token, so it is capped.
MEDIATHEK_BLURB = 2000
# PeerTube's feed of an instance's videos; a query narrows it to a channel or an account.
PEERTUBE_FEED = "/feeds/videos.xml"
# The tallest video the player asks for; the dock shows no more.
MAX_VIDEO_HEIGHT = 1080


class DiscoveryError(Exception):
    """A link or search that gave no feed. `reason` names why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Found:
    """A feed ready for `store.store()`, with the validators of its response."""

    feed: ParsedFeed
    etag: str = ""
    last_modified: str = ""
    # The other URLs that led to the feed.
    aliases: tuple[str, ...] = ()
    # Entries a poll never sees, such as a longer page of a series; see store.store().
    backfill: bool = False
    # Built from a search's data without a fetch; a stored feed keeps its state.
    preview: bool = False
    # The YouTube video the link's page embeds; see _webpage().
    video_id: str = ""
    # The external id of the episode the link's page is about; see _webpage().
    episode: str = ""


@dataclass(frozen=True)
class SearchResult:
    """A hit of a search: the feed a subscription polls, and what the hit shows of it.

    A video's hit names the video; `url` is its channel's feed and `author` the channel.
    `link` is the hit's own address, which tells two hits apart; empty, it is `url`.
    """

    url: str
    title: str
    author: str
    icon_url: str
    kind: Literal[
        "podcast",
        "channel",
        "video",
        "peertube-channel",
        "peertube-video",
        "mediathek-series",
        "mediathek-programme",
        "ccc-conference",
        "ccc-talk",
    ] = "podcast"
    link: str = ""
    # A Mediathek programme, which is saved on its own; see mediathek_item().
    programme: Programme | None = None


@dataclass(frozen=True)
class Programme:
    """A programme the Mediathek search found, with what its entry needs."""

    id: str
    title: str
    channel: str
    topic: str
    description: str
    # Unix seconds.
    published_at: int
    duration: int | None
    media_url: str
    page_url: str

    @property
    def external_id(self) -> str:
        return mediathek_id(self.page_url, self.title, self.id)

    @cached_property
    def series(self) -> tuple[str, str]:
        """The URL and title of its series' feed: the topic on its channel, or the channel.

        Commas join a topic's words; spaces would also match topics holding only some of them.
        The query's form matches the Elixir version's, so a moved library finds its series.
        """

        if self.topic:
            words = ",".join(word for word in re.split(r"[ ,]", self.topic) if word)
            selector, title = f"!{self.channel} #{words}", f"{self.topic} · {self.channel}"
        else:
            selector, title = f"!{self.channel}", self.channel

        query = {"everywhere": "false", "future": "false", "query": selector}
        return f"{MEDIATHEK_PUBLIC}/feed?{urlencode(query | {'size': MEDIATHEK_PAGE})}", title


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
        return [_youtube(url)]
    if host in APPLE_HOSTS:
        return [_apple_link(url)]
    if host == CCC_HOST and (found := _ccc(url)) is not None:
        return [found]

    # refresh.poll() asks the configured MediathekViewWeb instance.
    if mediathek_feed(url):
        return [fetch(url)]
    return _webpage(url)


@dataclass(frozen=True)
class Item:
    """One video or episode: the feed that holds it, and its external id there."""

    found: Found
    external_id: str

    @property
    def entry(self) -> ParsedEntry:
        return next(e for e in self.found.feed.entries if e.external_id == self.external_id)


def item(url: str) -> Item:
    """The single video or episode a link leads to. Raises DiscoveryError; see item_in()."""

    return item_in(url, discover(url))


def item_in(url: str, found: list[Found]) -> Item:
    """The single video or episode a link leads to, among the feeds discover() found for it.

    A link to a channel, a show or another page raises "not_an_item". A video missing from its
    channel's feed, which lists only the newest, is built from what YouTube states about it.
    """

    if found and (embedded := found[0].video_id):
        return _video_item(found[0], embedded, short=False)

    parts = urlsplit(http.normalize(url))
    path = [part for part in parts.path.split("/") if part]
    if parts.hostname in YOUTUBE_LINK_HOSTS:
        video_id = _video_id(parts.hostname or "", path, parse_qs(parts.query))
        if not YOUTUBE_VIDEO.match(video_id):
            raise DiscoveryError("not_an_item")
        return _video_item(found[0], video_id, short=path[:1] == ["shorts"])
    if parts.hostname in APPLE_HOSTS:
        return _apple_item(found[0], parts)

    # A watch link names its video by id; a page of another site may link a PeerTube feed too.
    if (video_id := _watched(path)) and found and found[0].feed.kind == FeedKind.PEERTUBE:
        try:
            return _peertube_item(found[0], video_id)
        except DiscoveryError:
            pass

    for each in found:
        if each.episode:
            return Item(each, each.episode)

    if (item := _entry_at(found, parts.geturl())) is not None:
        return item

    raise DiscoveryError("not_an_item")


def _entry_at(found: list[Found], *urls: str) -> Item | None:
    """The episode whose page is at one of `urls`: the entry of its show's feed that links it.

    A feed's or a show's page finds no such entry.
    """

    pages = {_same_page(url) for url in urls}
    for each in found:
        for entry in each.feed.entries:
            if entry.page_url and _same_page(entry.page_url) in pages:
                return Item(each, entry.external_id)

    return None


def _video_item(found: Found, video_id: str, *, short: bool) -> Item:
    held = f"yt:video:{video_id}"
    if not any(entry.external_id == held for entry in found.feed.entries):
        oembed = _oembed(video_id)
        watch = _watch_url(video_id)
        try:
            seen = video_page(video_id)
        except DiscoveryError:
            seen = VideoPage()

        found.feed.entries.insert(
            0,
            ParsedEntry(
                external_id=held,
                title=str(oembed.get("title") or video_id)[:512],
                description_format=DescriptionFormat.TEXT,
                description=seen.description,
                excerpt=excerpt(seen.description, DescriptionFormat.TEXT),
                video_id=video_id,
                page_url=watch,
                image_url=http.resolve(str(oembed.get("thumbnail_url") or ""), watch) or "",
                published_at=seen.published_at,
                short=short,
            ),
        )

    return Item(found, held)


@dataclass(frozen=True)
class VideoPage:
    """What a video's watch page states beyond oEmbed."""

    # None without a stated date: an undated video beats an invented date.
    published_at: datetime | None = None
    # Plain text, as the video's description reads on YouTube.
    description: str = ""


def video_page(video_id: str) -> VideoPage:
    """The watch page's publishing time and description. Raises DiscoveryError."""

    found = _youtube_page(_watch_url(video_id))
    try:
        published = datetime.fromisoformat(found.published).astimezone(UTC)
    except ValueError:
        published = None
    return VideoPage(published, found.description()[:MAX_NOTES])


def _apple_item(found: Found, parts) -> Item:
    """An Apple Podcasts episode link: the lookup API names the episode's guid in its feed."""

    show = APPLE_ID.search(parts.path)
    episode = parse_qs(parts.query).get("i", [""])[0]
    if not show or not episode:
        raise DiscoveryError("not_an_item")

    query = urlencode({"id": show[1], "entity": "podcastEpisode", "limit": 200})
    try:
        results = _json(f"{APPLE_ORIGIN}/lookup?{query}")["results"]
        guid = next(hit["episodeGuid"] for hit in results if str(hit.get("trackId")) == episode)
    except (DiscoveryError, AttributeError, KeyError, TypeError, StopIteration) as error:
        raise DiscoveryError("not_found") from error

    held = external_id(str(guid))
    if not any(entry.external_id == held for entry in found.feed.entries):
        raise DiscoveryError("not_found")
    return Item(found, held)


def _same_page(url: str) -> str:
    """Two addresses of one page differ at most in a fragment or a trailing slash."""

    parts = urlsplit(url)
    return parts._replace(fragment="", path=parts.path.rstrip("/")).geturl()


def fetch(url: str, aliases: Sequence[str] = (), *, whole: bool = False) -> Found:
    """Fetches a known feed URL, adding `aliases`, such as those an earlier discovery found.

    With `whole`, a Mediathek series is asked once for MEDIATHEK_WHOLE programmes; see
    _whole_series(). Raises DiscoveryError with the reason of the failed poll.
    """

    whole = whole and mediathek_feed(url)
    polled = refresh.poll(_whole_series(url) if whole else url)
    if polled.feed is None:
        raise DiscoveryError(polled.error)

    if whole:
        # Its refreshes ask `url`, so validators of the longer page must not answer them.
        assert polled.feed is not None
        polled = replace(polled, feed=replace(polled.feed, url=url), etag="", last_modified="")

    found = replace(_settled(polled, url), backfill=whole)
    known = dict.fromkeys([*found.aliases, *aliases])
    return replace(found, aliases=tuple(alias for alias in known if alias != found.feed.url))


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


def _settled(polled: refresh.Polled, requested: str) -> Found:
    """The feed at its self URL when that holds it, with the other URLs as aliases."""

    assert polled.feed is not None
    found = Found(polled.feed, polled.etag, polled.last_modified)
    named = _at_self_url(found, requested)

    # A page or a directory may link the requested URL or the redirect target, so both stay.
    aliases = dict.fromkeys(url for url in (requested, found.feed.url) if url != named.feed.url)
    return replace(named, aliases=tuple(aliases))


def _at_self_url(found: Found, requested: str) -> Found:
    """Feeds are stored by URL, and a feed may answer at two URLs of its host.

    A new feed is fetched at its self URL, so both URLs lead to one row. A feed there with another
    self URL, kind or set of entries is another feed, and so is a self URL that redirects. A feed
    already stored at the requested or the redirected URL keeps that URL.
    """

    feed = found.feed
    if not feed.self_url or feed.self_url == feed.url:
        return found
    if Feed.objects.filter(url__in=[requested, feed.url]).exists():
        return found

    polled = refresh.poll(feed.self_url)
    named = polled.feed
    if (
        named is None
        or named.url != feed.self_url
        or named.self_url != feed.self_url
        or named.kind != feed.kind
        or _external_ids(named) != _external_ids(feed)
    ):
        return found
    return Found(named, polled.etag, polled.last_modified)


def _external_ids(feed: ParsedFeed) -> set[str]:
    return {entry.external_id for entry in feed.entries}


def _webpage(url: str) -> list[Found]:
    """A feed the URL answers with, else the feeds its page links.

    A video's page on one of VIDEO_INDEX_HOSTS leads to the channel of its YouTube video.
    """

    try:
        response = http.get(url)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    polled = refresh.answered(response)
    if polled.feed:
        return [_settled(polled, url)]
    if response.status != 200:
        raise DiscoveryError(polled.error)
    if urlsplit(response.url).hostname in VIDEO_INDEX_HOSTS:
        page = _Page.read(response.body)
        if page.video_id:
            return [replace(_video_channel(page.video_id), video_id=page.video_id)]
        return _linked_feeds(page, response.url)

    # Before link discovery: a PeerTube video page links its comment feed.
    if (feed_url := _peertube_feed(response.url)) is not None:
        # A channel's or an account's page leads to its feed for good, so it becomes an alias.
        path = [part for part in urlsplit(response.url).path.split("/") if part]
        return [fetch(feed_url, () if _watched(path) else (url, response.url))]
    page = _Page.read(response.body)
    try:
        linked = _linked_feeds(page, response.url)
    except DiscoveryError:
        if (embedded := _embedded_episode(page)) is None:
            raise
        return [replace(embedded, episode="") if _start_page(response.url, []) else embedded]

    if item := _entry_at(linked, url, response.url):
        listed = replace(item.found, episode=item.external_id)
        return [listed if each is item.found else each for each in linked]

    # A site may link an old feed and embed newer episodes of another one.
    if _start_page(response.url, linked) or (embedded := _embedded_episode(page)) is None:
        return linked

    same = [each for each in linked if each.feed.url == embedded.feed.url]
    aliases = dict.fromkeys(alias for each in (embedded, *same) for alias in each.aliases)
    others = [each for each in linked if each not in same]
    return [replace(embedded, aliases=tuple(aliases)), *others]


def _ccc(url: str) -> Found | None:
    """The conference a link of media.ccc.de leads to; None for another page or an audio feed.

    A talk's link names the talk as the episode, if the conference's feed lists it.
    """

    path = [unquote(part) for part in urlsplit(url).path.split("/") if part]
    match path:
        case ["v", slug, *_]:
            return _ccc_talk(slug)
        case ["c", conference, "podcast", name] if CCC_VIDEO_FEED.match(name):
            return fetch(ccc_feed(conference))
        case ["c", _, "podcast", *_]:
            return None
        case ["c", conference, *_]:
            return fetch(ccc_feed(conference), (ccc_page(conference),))
        case ["b", *_]:
            return _ccc_folder(url)
    return None


def _ccc_folder(url: str) -> Found:
    """The conference whose folder on media.ccc.de `url` is.

    A folder's page links every conference below it, so exactly one link names the conference.
    """

    try:
        response = http.get(url)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")

    linked = set(CCC_CONFERENCE_LINK.findall(response.body.decode("utf-8", "replace")))
    if len(linked) != 1:
        raise DiscoveryError("not_found")

    conference = unquote(linked.pop())
    return fetch(ccc_feed(conference), (ccc_page(conference),))


def _ccc_talk(slug: str) -> Found:
    try:
        talk = _json(f"{refresh.CCC_API}/events/{quote(slug, safe='')}")
    except DiscoveryError as error:
        raise DiscoveryError("not_found") from error

    conference = _ccc_acronym(talk)
    if not conference:
        raise DiscoveryError("not_found")

    found = fetch(ccc_feed(conference))
    held = external_id(_string(talk.get("guid")))
    return replace(found, episode=held) if held in _external_ids(found.feed) else found


def _ccc_acronym(talk: dict) -> str:
    """The acronym of a talk's conference, which the API names by its address."""

    return unquote(_string(talk.get("conference_url")).rpartition("/")[2])


def _start_page(url: str, linked: list[Found]) -> bool:
    """Whether a page is its site's or a linked show's start page, which is no episode's."""

    if urlsplit(url).path in ("", "/"):
        return True
    return any(
        each.feed.page_url and _same_page(each.feed.page_url) == _same_page(url) for each in linked
    )


def _embedded_episode(page: _Page) -> Found | None:
    """The feed of the one episode a page embeds in Podigee's player, or None.

    A page with several players, such as an overview, names no single episode.
    """

    if len(page.players) != 1:
        return None

    [player] = page.players
    if (configured := PODIGEE_EPISODE.match(player)) is None:
        return None

    url = configured[1]
    try:
        response = http.get(url)
        # Read directly, not through discover(), so players cannot lead from page to page.
        feeds = _linked_feeds(_Page.read(response.body), response.url)
    except http.FetchError, DiscoveryError:
        return None

    item = _entry_at(feeds, url, response.url)
    return replace(item.found, episode=item.external_id) if item else None


def _peertube_feed(url: str) -> str | None:
    """The feed a link of a PeerTube instance leads to; None for a host that runs other software.

    Any host may run PeerTube, so its NodeInfo decides. A link the routes do not know raises
    DiscoveryError("not_found"). Channels and accounts are named in links but numbered in feeds.
    """

    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if not _runs_peertube(origin):
        return None

    path = [part for part in parts.path.split("/") if part]
    if video_id := _watched(path):
        video = _peertube_api(origin, "videos", video_id)
        return _owner_feed(origin, "videoChannelId", video.get("channel"))

    match path:
        case [] | ["videos"]:
            return origin + PEERTUBE_FEED
        case ["c" | "video-channels", name, *_]:
            return _owner_feed(
                origin, "videoChannelId", _peertube_api(origin, "video-channels", name)
            )
        case ["a" | "accounts", name, *_]:
            return _owner_feed(origin, "accountId", _peertube_api(origin, "accounts", name))

    raise DiscoveryError("not_found")


def _watched(path: list[str]) -> str:
    """The video id of a PeerTube watch path, in its short or long spelling; else empty."""

    match path:
        case ["w", video_id, *_] | ["videos", "watch", video_id, *_]:
            return video_id
    return ""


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


def _runs_peertube(origin: str) -> bool:
    """Whether NodeInfo names PeerTube. Only its 2.0 document on the same host counts."""

    try:
        links = _json(f"{origin}/.well-known/nodeinfo").get("links")
        href = next(
            link["href"]
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict)
            and str(link.get("rel", "")).endswith("/schema/2.0")
            and isinstance(link.get("href"), str)
        )
        if urlsplit(href).hostname != urlsplit(origin).hostname:
            return False
        software = _json(href).get("software")
    # urlsplit() refuses a malformed address, such as an unclosed IPv6 bracket.
    except DiscoveryError, StopIteration, ValueError:
        return False

    return isinstance(software, dict) and str(software.get("name", "")).lower() == "peertube"


def _peertube_api(origin: str, resource: str, name: str) -> dict:
    """What the instance's API states about a video, channel or account. A video takes either id."""

    try:
        return _json(f"{origin}/api/v1/{resource}/{quote(name, safe='')}")
    except DiscoveryError as error:
        raise DiscoveryError("not_found") from error


def _owner_feed(origin: str, parameter: str, owner: object) -> str:
    """The feed of a channel or an account, which the API numbers."""

    owner_id = owner.get("id") if isinstance(owner, dict) else None
    if type(owner_id) is not int:
        raise DiscoveryError("not_found")
    return f"{origin}{PEERTUBE_FEED}?{parameter}={owner_id}"


def _peertube_item(found: Found, video_id: str) -> Item:
    """A video of a PeerTube channel feed, which lists only the newest.

    The feed names a video by its short watch address at the instance's origin, which a pasted
    link may not share. A video the feed no longer lists is built from the API.
    """

    feed = urlsplit(found.feed.url)
    origin = f"{feed.scheme}://{feed.netloc}"
    video = _peertube_api(origin, "videos", video_id)
    short = video.get("shortUUID")
    if not isinstance(short, str) or not short:
        raise DiscoveryError("not_found")

    watch = f"{origin}/w/{quote(short, safe='')}"
    held = external_id(watch)
    if not any(entry.external_id == held for entry in found.feed.entries):
        found.feed.entries.insert(0, _peertube_api_entry(origin, watch, video))

    return Item(found, held)


def _peertube_api_entry(origin: str, watch: str, video: dict) -> ParsedEntry:
    """An entry from the API's answer, with what the feed would state of it."""

    audio = _audio_file(video)
    seconds = video.get("duration")
    return ParsedEntry(
        external_id=external_id(watch),
        title=str(video.get("name") or watch)[:512],
        description_format=DescriptionFormat.TEXT,
        description=str(video.get("description") or "")[:MAX_NOTES],
        audio_url=http.resolve(audio, origin) or "",
        embed_url=http.resolve(str(video.get("embedPath") or ""), origin) or "",
        page_url=watch,
        image_url=http.resolve(str(video.get("thumbnailPath") or ""), origin) or "",
        published_at=parse_date(str(video.get("publishedAt") or "")),
        duration=duration(str(seconds)) if type(seconds) is int else None,
    )


def _peertube_files(video: dict) -> list[tuple[int, str]]:
    """The API's files as their height and URL, lowest first; the audio-only file has 0."""

    files = video.get("files")
    return sorted(
        (each["resolution"]["id"], each["fileUrl"])
        for each in (files if isinstance(files, list) else [])
        if isinstance(each, dict)
        and isinstance(each.get("resolution"), dict)
        and type(each["resolution"].get("id")) is int
        and isinstance(each.get("fileUrl"), str)
    )


@dataclass(frozen=True)
class Stream:
    """A video file or HLS playlist for the <video>, an audio-only file and a views endpoint.

    The last two are "" when there is none.
    """

    video: str
    audio: str = ""
    views: str = ""


def _video_api(embed_url: str) -> tuple[str, str]:
    """The origin and the API address of an embed's video.

    Both are empty for an embed that is not HTTPS or names no video.
    """

    parts = urlsplit(embed_url)
    video_id = parts.path.rstrip("/").rpartition("/")[2]
    if parts.scheme != "https" or not parts.hostname or not video_id:
        return "", ""

    origin = f"{parts.scheme}://{parts.netloc}"
    return origin, f"{origin}/api/v1/videos/{quote(video_id, safe='')}"


def _audio_file(video: dict) -> str:
    """The audio-only file, which has resolution 0 as in the feed's renditions; else ""."""

    return next((url for height, url in _peertube_files(video) if height == 0), "")


def peertube_stream(embed_url: str, audio: str = "") -> Stream:
    """The HLS playlist or video file and the audio-only file the PeerTube API lists.

    Without an audio-only file there, `audio`, the feed's one, serves for sound only.

    A feed lists HLS fragments only, which a browser cannot play as files. Nothing is stored,
    since the instance may move or transcode a video again. Raises DiscoveryError; its reason
    is "unavailable" for a failed request, a status other than 200 or an invalid body.
    """

    origin, api = _video_api(embed_url)
    if not api:
        raise DiscoveryError("not_found")

    video = _json(api)
    playlists = video.get("streamingPlaylists")
    urls = [
        each["playlistUrl"]
        for each in (playlists if isinstance(playlists, list) else [])
        if isinstance(each, dict) and isinstance(each.get("playlistUrl"), str)
    ]

    playlist = http.resolve(urls[0], origin) if urls else None
    stream = playlist or _web_video(origin, video) or ""
    if not _https(stream):
        raise DiscoveryError("not_found")

    audio = http.resolve(_audio_file(video), origin) or audio
    return Stream(stream, audio if _https(audio) else "", f"{api}/views")


def _https(url: str) -> bool:
    """Whether a media URL is HTTPS, the only scheme the content security policy admits."""

    return split_link(url).scheme == "https"


def _web_video(origin: str, video: dict) -> str | None:
    """The tallest video file up to 1080p, else the smallest taller one.

    Taller files cost bandwidth without a visible gain in the dock. The audio-only file is
    skipped.
    """

    videos = [(height, url) for height, url in _peertube_files(video) if height > 0]
    fitting = [url for height, url in videos if height <= MAX_VIDEO_HEIGHT]
    # Without a fitting file, every file is taller and the first is the smallest.
    chosen = fitting[-1] if fitting else videos[0][1] if videos else None
    return http.resolve(chosen, origin) if chosen else None


def _linked_feeds(page: _Page, base: str) -> list[Found]:
    candidates = dict.fromkeys(filter(None, (http.resolve(href, base) for href in page.feed_hrefs)))
    urls = list(candidates)[:MAX_CANDIDATES]

    # The candidates are fetched at once, so discovery waits for the slowest, not their sum.
    with ThreadPoolExecutor(max_workers=MAX_CANDIDATES) as pool:
        answers = list(pool.map(http.in_context(refresh.poll), urls))

    # Two links may lead to one feed, such as through a redirect; it is settled once.
    fetched: dict[str, tuple[str, refresh.Polled]] = {}
    for url, polled in zip(urls, answers, strict=True):
        if polled.feed:
            fetched.setdefault(polled.feed.url, (url, polled))

    if not fetched:
        raise DiscoveryError("not_found")

    # Settling reads the database, so it runs here and not in the pool's threads.
    return [_settled(polled, url) for url, polled in fetched.values()]


def _youtube(url: str) -> Found:
    parts = urlsplit(url)
    path = [part for part in parts.path.split("/") if part]
    query = parse_qs(parts.query)
    match path:
        case ["feeds", "videos.xml"]:
            return _channel_feed(_youtube_feed_channel(url))
        case ["channel", channel_id, *_]:
            return _channel_feed(channel_id)
        case [handle, *_] if handle.startswith("@"):
            return _channel_page(f"https://www.youtube.com/{handle}")
        case ["c" | "user" as prefix, name, *_]:
            return _channel_page(f"https://www.youtube.com/{prefix}/{name}")

    return _video_channel(_video_id(parts.hostname or "", path, query))


def _video_id(host: str, path: list[str], query: dict[str, list[str]]) -> str:
    match path:
        case [video_id] if host in ("youtu.be", "www.youtu.be"):
            return video_id
        case ["shorts" | "live" | "embed", video_id, *_]:
            return video_id
        case ["watch"]:
            return query.get("v", [""])[0]
    return ""


def _video_channel(video_id: str) -> Found:
    """The channel that published a video, as oEmbed names it.

    The watch page also links recommended channels, so reading it could pick the wrong one.
    """

    if not YOUTUBE_VIDEO.match(video_id):
        raise DiscoveryError("not_found")
    return _oembed_channel(_oembed(video_id))


def _oembed(video_id: str) -> dict:
    """What YouTube's oEmbed states about a video: its title, picture and channel."""

    query = urlencode({"url": _watch_url(video_id), "format": "json"})
    try:
        return _json(f"https://www.youtube.com/oembed?{query}")
    except DiscoveryError as error:
        raise DiscoveryError("youtube_unavailable") from error


def _watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _oembed_channel(oembed: dict) -> Found:
    """The channel oEmbed names as a video's author."""

    try:
        author = http.normalize(str(oembed["author_url"]))
    except (http.UnsafeURLError, KeyError) as error:
        raise DiscoveryError("youtube_unavailable") from error

    parts = urlsplit(author)
    if parts.hostname not in YOUTUBE_HOSTS or not parts.path.startswith(
        ("/channel/", "/@", "/user/", "/c/")
    ):
        raise DiscoveryError("youtube_unavailable")
    return _youtube(author)


def _channel_page(url: str) -> Found:
    try:
        page = _youtube_page(url)
    except DiscoveryError as error:
        raise DiscoveryError("youtube_unavailable") from error

    if not (channel_id := page.channel_id()):
        raise DiscoveryError("youtube_unavailable")
    return _channel_feed(channel_id, page.picture(url))


def _channel_feed(channel_id: str, picture: str | None = None) -> Found:
    """The channel's feed. YouTube's feed has no artwork, so it comes from the channel page.

    A caller that already read that page passes its picture, so the page is not read twice.
    """

    if not YOUTUBE_CHANNEL.match(channel_id):
        raise DiscoveryError("not_found")

    feed_url = _channel_feed_url(channel_id)
    if picture is not None:
        found = fetch(feed_url)
    else:
        # The page is read beside the feed fetch; neither waits for the other.
        with ThreadPoolExecutor(max_workers=1) as pool:
            reading = pool.submit(http.in_context(_channel_picture), channel_id)
            found = fetch(feed_url)
            picture = reading.result()

    found.feed.icon_url = picture
    return found


def _channel_picture(channel_id: str) -> str:
    """The picture is optional; a failure gives none, and the subscription proceeds."""

    url = f"https://www.youtube.com/channel/{channel_id}"
    try:
        return _youtube_page(url).picture(url)
    except DiscoveryError:
        return ""


def _apple_link(url: str) -> Found:
    """The feed of an Apple Podcasts show, which the lookup API names; the page holds none."""

    if not (match := APPLE_ID.search(urlsplit(url).path)):
        raise DiscoveryError("not_found")

    try:
        feed_url = _json(f"{APPLE_ORIGIN}/lookup?id={match[1]}")["results"][0]["feedUrl"]
    except (DiscoveryError, KeyError, IndexError, TypeError) as error:
        raise DiscoveryError("not_found") from error
    return fetch(str(feed_url))


def term_of(term: str) -> str:
    """The trimmed term, which every search requires to hold 2 to 120 characters.

    Raises DiscoveryError "invalid_search" for another.
    """

    term = term.strip()
    if not 2 <= len(term) <= 120:
        raise DiscoveryError("invalid_search")
    return term


def search(term: str) -> list[SearchResult]:
    """Podcasts in Apple's directory whose names match `term`, each feed once."""

    term = term_of(term)
    try:
        hits = _directory(term)
    except DiscoveryError as error:
        raise DiscoveryError("directory_unavailable") from error

    results: dict[str, SearchResult] = {}
    for result in filter(None, map(_search_result, hits)):
        results.setdefault(result.url, result)

    return list(results.values())[:SEARCH_HITS]


def _search_result(hit: Any) -> SearchResult | None:
    try:
        url = http.normalize(hit["feedUrl"])
        title = hit["collectionName"]
    except http.UnsafeURLError, KeyError, TypeError, AttributeError:
        return None

    if not isinstance(title, str):
        return None

    return SearchResult(
        url=url,
        title=title[:512],
        author=str(hit.get("artistName") or ""),
        # The 100 px cover fills a 48 px row at twice the pixel density.
        icon_url=_directory_picture(hit.get("artworkUrl100")),
    )


def youtube_channel_search(term: str) -> list[SearchResult]:
    """YouTube channels whose names match `term`, at most YOUTUBE_HITS.

    YouTube offers no search without an API key, so this reads its results page. A consent page,
    a bot check or changed markup raises DiscoveryError "youtube_unavailable".
    """

    return _youtube_search(term, "channelRenderer", YOUTUBE_CHANNELS, _youtube_channel)


def youtube_video_search(term: str) -> list[SearchResult]:
    """YouTube videos that match `term`, as youtube_channel_search() finds channels.

    Live and upcoming videos have no length and are left out.
    """

    return _youtube_search(term, "videoRenderer", YOUTUBE_VIDEOS, _youtube_video)


def _youtube_search(
    term: str, renderer: str, only: str, read: Callable[[dict], SearchResult | None]
) -> list[SearchResult]:
    """The hits `renderer` lists on YouTube's results page with the filter `only`."""

    query = urlencode({"search_query": term_of(term), "sp": only})
    try:
        data = _youtube_page(f"https://www.youtube.com/results?{query}").data()
        sections = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"][
            "sectionListRenderer"
        ]["contents"]
    except (DiscoveryError, KeyError, TypeError) as error:
        raise DiscoveryError("youtube_unavailable") from error

    # Only the hits listed in the result sections; shelves such as "People also watched" nest
    # their renderers deeper.
    hits = [
        item[renderer]
        for section in sections
        if isinstance(section, dict)
        for item in (section.get("itemSectionRenderer") or {}).get("contents") or []
        if isinstance(item, dict) and isinstance(item.get(renderer), dict)
    ]

    found: dict[str, SearchResult] = {}
    for result in filter(None, map(read, hits)):
        # A video's url is its channel's feed, so the video's own address keys it.
        found.setdefault(result.link or result.url, result)

    return list(found.values())[:YOUTUBE_HITS]


def _youtube_channel(hit: dict) -> SearchResult | None:
    channel_id, title = hit.get("channelId"), (hit.get("title") or {}).get("simpleText")
    if not (isinstance(channel_id, str) and YOUTUBE_CHANNEL.match(channel_id)):
        return None
    if not isinstance(title, str):
        return None

    return SearchResult(
        url=_channel_feed_url(channel_id),
        title=title[:512],
        author="",
        icon_url=_thumbnail(hit),
        kind="channel",
    )


def _youtube_video(hit: dict) -> SearchResult | None:
    try:
        video_id = hit["videoId"]
        title = hit["title"]["runs"][0]["text"]
        hit["lengthText"]["simpleText"]
        owner = hit["ownerText"]["runs"][0]
        channel, channel_id = (
            owner["text"],
            owner["navigationEndpoint"]["browseEndpoint"]["browseId"],
        )
    except KeyError, IndexError, TypeError:
        return None

    texts = (video_id, title, channel, channel_id)
    if not all(isinstance(text, str) for text in texts):
        return None
    if not (YOUTUBE_VIDEO.match(video_id) and YOUTUBE_CHANNEL.match(channel_id)):
        return None

    return SearchResult(
        url=_channel_feed_url(channel_id),
        title=title[:512],
        author=channel[:512],
        icon_url=_thumbnail(hit),
        kind="video",
        link=f"https://www.youtube.com/watch?v={video_id}",
    )


def _channel_feed_url(channel_id: str) -> str:
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def _thumbnail(hit: dict) -> str:
    """A hit's picture; see _fitting(). Channel avatars come without a scheme."""

    sized = [
        (picture["width"], picture["url"])
        for picture in (hit.get("thumbnail") or {}).get("thumbnails") or []
        if isinstance(picture, dict)
        and isinstance(picture.get("width"), int)
        and isinstance(picture.get("url"), str)
    ]
    return http.resolve(_fitting(sized), "https://www.youtube.com") or ""


def _fitting(sized: list[tuple[int, str]]) -> str:
    """Of (width, url) pairs, the smallest that fills a 48 px row at twice the density, else the
    largest; "" for none."""

    if not sized:
        return ""
    filling = [each for each in sized if each[0] >= 96]
    _width, url = min(filling) if filling else max(sized)
    return url


def peertube_channel_search(term: str) -> list[SearchResult]:
    """PeerTube channels whose names match `term`, from the index PEERTUBE_SEARCH_URL names.

    The index answers PeerTube's search API across instances. A hit names the channel's page;
    its feed needs the channel's id on its instance, so subscribing resolves the page.
    """

    return _peertube_search(term, "video-channels", {}, _peertube_channel)


def peertube_video_search(term: str) -> list[SearchResult]:
    """PeerTube videos that match `term`, as the channel search finds channels.

    A hit subscribes to the video's channel. Sensitive and live videos are left out.
    """

    filters = {"nsfw": "false", "isLive": "false"}
    return _peertube_search(term, "videos", filters, _peertube_video)


def mediathek_search(term: str) -> list[SearchResult]:
    """Programmes of the German public broadcasters' media libraries that match `term`.

    MediathekViewWeb at MEDIATHEK_URL searches titles and topics, newest first. The hits are
    each series in the order of its first programme, then the programmes themselves.
    Variants and copies are left out. A programme's file is the HD one where there is one.
    """

    query = {
        "queries": [{"fields": ["title", "topic"], "query": term_of(term)}],
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": 0,
        "size": MEDIATHEK_HITS,
    }
    try:
        found = _json(f"{settings.MEDIATHEK_URL}/api/query", body=query, max_bytes=MEDIATHEK_BYTES)
    except DiscoveryError as error:
        raise DiscoveryError("mediathek_unavailable") from error

    result = found.get("result")
    results = result.get("results") if isinstance(result, dict) else None
    if not isinstance(results, list):
        raise DiscoveryError("mediathek_unavailable")

    programmes = one_per_programme(filter(None, map(_programme, results)))[:SEARCH_HITS]
    series: dict[str, SearchResult] = {}
    hits = []
    for programme in programmes:
        url, title = programme.series
        if programme.topic and url not in series:
            series[url] = SearchResult(url, title, programme.title, "", "mediathek-series")

        hits.append(
            SearchResult(
                url, programme.title, title, "", "mediathek-programme", programme=programme
            )
        )

    return [*series.values(), *hits]


def ccc_conference_search(term: str) -> list[SearchResult]:
    """Conferences on media.ccc.de with every word of `term` in their title or acronym.

    The API lists every conference with talks and has no search for them. One without talks
    is asked for by its acronym.
    """

    term = term_of(term)
    words = search_rank.normalized(term).split()
    if not words:
        return []

    hits = []
    for hit in filter(None, map(_ccc_conference_hit, _ccc_list("conferences", "conferences"))):
        text = search_rank.normalized(f"{hit.title} {hit.author}")
        if all(word in text for word in words):
            hits.append(hit)

    # An acronym such as 40c3 or gpn22 holds a digit; other words are not asked for.
    listed = any(hit.author.lower() == term.lower() for hit in hits)
    if not listed and re.fullmatch(r"(?=.*\d)[\w-]+", term, re.ASCII):
        hits += _ccc_unlisted(term)

    hits.sort(key=lambda hit: -search_rank.score(term, hit.title, hit.author))
    return hits[:SEARCH_HITS]


def _ccc_unlisted(acronym: str) -> list[SearchResult]:
    """The conference with this acronym, asked for as typed and then in lower case.

    The API tells the cases apart. A failure finds nothing, so the listed ones still count.
    """

    with http.deadline(CCC_LOOKUP_SECONDS):
        for name in dict.fromkeys((acronym, acronym.lower())):
            try:
                hit = _ccc_conference_hit(_json(f"{refresh.CCC_API}/conferences/{name}"))
            except DiscoveryError:
                continue
            if hit:
                return [hit]

    return []


def _ccc_conference_hit(conference: dict) -> SearchResult | None:
    acronym, title = _string(conference.get("acronym")), _string(conference.get("title"))
    if not acronym or not title:
        return None

    logo = http.resolve(_string(conference.get("logo_url")), CCC_PUBLIC) or ""
    return SearchResult(
        url=ccc_feed(acronym),
        title=title[:MAX_VALUE],
        author=acronym,
        # The picture cache takes no SVG.
        icon_url="" if logo.endswith(".svg") else logo,
        kind="ccc-conference",
    )


def ccc_talk_search(term: str) -> list[SearchResult]:
    """Talks on media.ccc.de that match `term` and have an MP4 file, best match first."""

    query = urlencode({"q": term_of(term)})
    return list(filter(None, map(_ccc_talk_hit, _ccc_list(f"events/search?{query}", "events"))))


def _ccc_talk_hit(talk: dict) -> SearchResult | None:
    slug, title = _string(talk.get("slug")), _string(talk.get("title")).strip()
    conference = _ccc_acronym(talk)
    if not slug or not title or not conference or not _ccc_files(talk, "video/mp4"):
        return None

    return SearchResult(
        url=ccc_feed(conference),
        title=title[:MAX_VALUE],
        author=_string(talk.get("conference_title")),
        icon_url=http.resolve(_string(talk.get("thumb_url")), CCC_PUBLIC) or "",
        kind="ccc-talk",
        link=f"{CCC_PUBLIC}/v/{quote(slug, safe='')}",
    )


def _ccc_list(path: str, name: str) -> list[dict]:
    """The objects in the list `name` of the API's answer to `path`."""

    try:
        found = _json(f"{refresh.CCC_API}/{path}").get(name)
    except DiscoveryError as error:
        raise DiscoveryError("ccc_unavailable") from error

    if not isinstance(found, list):
        raise DiscoveryError("ccc_unavailable")
    return _dicts(found)


def _ccc_files(talk: dict, kind: str) -> dict[str, str]:
    """The https files of a talk with the MIME type `kind`, each with its first language.

    Files of high quality come first. Recordings of the slides alone are left out.
    """

    recordings = _dicts(talk.get("recordings"))
    files = {}
    for each in sorted(recordings, key=lambda each: each.get("high_quality") is not True):
        url = _string(each.get("recording_url"))
        slides = _string(each.get("folder")).startswith("slides")
        if each.get("mime_type") == kind and _https(url) and not slides:
            files[url] = _string(each.get("language")).split("-")[0]

    return files


def ccc_stream(talk_id: str, stored: str) -> Stream:
    """The MP4 file of a talk in its original language, and the MP3 file in the same one.

    A conference's feeds name a translation for some talks, so the API is asked. `stored`, the
    feed's file, plays when it is an original, or when the API names none or fails.
    """

    try:
        talk = _json(f"{refresh.CCC_API}/events/{quote(talk_id, safe='')}")
    except DiscoveryError:
        return Stream(stored)

    original = _string(talk.get("original_language"))
    videos = _ccc_files(talk, "video/mp4")
    video = stored if videos.get(stored) == original else _spoken(videos, original) or stored
    return Stream(video, _spoken(_ccc_files(talk, "audio/mpeg"), videos.get(video, "")))


def _spoken(files: dict[str, str], language: str) -> str:
    """The first of the files in `language`; "" without one or without a language."""

    return next((url for url, spoken in files.items() if language and spoken == language), "")


def _dicts(value: object) -> list[dict]:
    """The objects in a list of an API's answer; none for any other value."""

    return [each for each in value if isinstance(each, dict)] if isinstance(value, list) else []


def _programme(hit: object) -> Programme | None:
    """A hit with a title, an id, a date and an https file; None for a variant."""

    if not isinstance(hit, dict):
        return None

    title, guid, at = _string(hit.get("title")).strip(), hit.get("id"), hit.get("timestamp")
    if not title or MEDIATHEK_VARIANT.search(title) or not isinstance(guid, str) or not guid:
        return None
    if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at < 2**33:
        return None

    # The content security policy admits media from https only.
    files = (
        http.resolve(_string(hit.get(name)), MEDIATHEK_PUBLIC)
        for name in ("url_video_hd", "url_video")
    )
    media_url = next((url for url in files if url and url.startswith("https:")), None)
    if media_url is None:
        return None

    seconds = hit.get("duration")
    programme = Programme(
        id=guid[:MAX_VALUE],
        title=title[:MAX_VALUE],
        channel=_string(hit.get("channel")).strip()[:MAX_VALUE],
        topic=_string(hit.get("topic")).strip()[:MAX_VALUE],
        description=_string(hit.get("description")).strip()[:MEDIATHEK_BLURB],
        published_at=at,
        duration=duration(str(seconds)) if isinstance(seconds, int) else None,
        media_url=media_url,
        page_url=http.resolve(_string(hit.get("url_website")), MEDIATHEK_PUBLIC) or "",
    )

    # A feed is stored by its URL, which has a bounded length.
    return programme if len(programme.series[0]) <= http.MAX_URL_LENGTH else None


def mediathek_item(programme: Programme) -> Item:
    """A programme of the search as an item of its series, saved without a fetch."""

    url, title = programme.series
    entry = ParsedEntry(
        external_id=programme.external_id,
        title=programme.title,
        description_format=DescriptionFormat.TEXT,
        media_url=programme.media_url,
        page_url=programme.page_url,
        description=programme.description,
        excerpt=excerpt(programme.description, DescriptionFormat.TEXT),
        published_at=datetime.fromtimestamp(programme.published_at, UTC),
        duration=programme.duration,
    )
    feed = ParsedFeed(url=url, title=title[:MAX_VALUE], kind=FeedKind.MEDIATHEK, entries=[entry])
    return Item(Found(feed, preview=True), entry.external_id)


def _whole_series(url: str) -> str:
    """A series feed's URL for one page of MEDIATHEK_WHOLE programmes."""

    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True)) | {"size": str(MEDIATHEK_WHOLE)}
    return parts._replace(query=urlencode(query)).geturl()


def _peertube_search(
    term: str, kind: str, filters: dict, read: Callable[[dict, str], SearchResult | None]
) -> list[SearchResult]:
    base = settings.PEERTUBE_SEARCH_URL
    query = urlencode({"search": term_of(term), "count": SEARCH_HITS, **filters})
    try:
        hits = _json(f"{base}/api/v1/search/{kind}?{query}").get("data")
    except DiscoveryError as error:
        raise DiscoveryError("peertube_unavailable") from error

    if not isinstance(hits, list):
        raise DiscoveryError("peertube_unavailable")

    results: dict[str, SearchResult] = {}
    for hit in hits:
        if isinstance(hit, dict) and (result := read(hit, base)):
            results.setdefault(result.link or result.url, result)

    return list(results.values())[:SEARCH_HITS]


def _peertube_channel(hit: dict, base: str) -> SearchResult | None:
    title, host = hit.get("displayName"), hit.get("host")
    url = http.resolve(_string(hit.get("url")), base)
    if not url or not isinstance(title, str):
        return None

    avatars = hit.get("avatars")
    # Older instances name the file `url`, or only its `path` on the instance.
    sized = [
        (avatar["width"], avatar.get("fileUrl") or avatar.get("url") or avatar.get("path"))
        for avatar in (avatars if isinstance(avatars, list) else [])
        if isinstance(avatar, dict) and isinstance(avatar.get("width"), int)
    ]
    picture = _fitting([(width, link) for width, link in sized if isinstance(link, str)])

    return SearchResult(
        url=url,
        title=title[:512],
        author=_string(host)[:512],
        icon_url=http.resolve(picture, url) or "",
        kind="peertube-channel",
    )


def _string(value: object) -> str:
    """A value of untrusted JSON as text; "" for anything else."""

    return value if isinstance(value, str) else ""


def _peertube_video(hit: dict, base: str) -> SearchResult | None:
    """A video's hit; it names its channel, which a subscription follows."""

    title, owner = hit.get("name"), hit.get("channel")
    if not isinstance(title, str) or not isinstance(owner, dict):
        return None

    channel = owner.get("displayName")
    link = http.resolve(_string(hit.get("url")), base)
    url = http.resolve(_string(owner.get("url")), base)
    if not link or not url or not isinstance(channel, str):
        return None

    return SearchResult(
        url=url,
        title=title[:512],
        author=channel[:512],
        icon_url=http.resolve(_string(hit.get("thumbnailUrl")), link) or "",
        kind="peertube-video",
        link=link,
    )


def directory_artwork(title: str, feed_url: str) -> str:
    """The artwork Apple's directory lists for the podcast at `feed_url`, or "" when none.

    Only a show with the same normalised feed URL counts, so a namesake's artwork never lands on
    the feed. Raises DiscoveryError "unavailable" when the directory did not answer.
    """

    term = title.strip()[:120]
    if len(term) < 2:
        return ""

    try:
        feed_url = http.normalize(feed_url)
    except http.UnsafeURLError:
        return ""

    for hit in _directory(term):
        result = _search_result(hit)
        if result and result.url == feed_url:
            return _directory_picture(hit.get("artworkUrl600"))

    return ""


def _directory(term: str) -> list:
    query = urlencode(
        {
            "term": term,
            "media": "podcast",
            "entity": "podcast",
            "country": "DE",
            "limit": SEARCH_HITS,
        }
    )
    results = _json(f"{APPLE_ORIGIN}/search?{query}").get("results")
    if not isinstance(results, list):
        raise DiscoveryError("unavailable")
    return results


def _directory_picture(url: Any) -> str:
    """A picture URL from Apple's directory, or "" for a missing or unsafe one."""

    return http.resolve(url, APPLE_ORIGIN) or "" if isinstance(url, str) else ""


def _json(url: str, *, body: object = None, max_bytes: int = JSON_BYTES) -> dict:
    """A JSON object from `url`, or from posting `body` as JSON there."""

    try:
        if body is None:
            response = http.get(url, max_bytes=max_bytes)
        else:
            response = http.post(url, json=body, max_bytes=max_bytes)
        if response.status != 200:
            raise DiscoveryError("unavailable")
        data = json.loads(response.body)
    except (http.FetchError, ValueError) as error:
        raise DiscoveryError("unavailable") from error

    if not isinstance(data, dict):
        raise DiscoveryError("unavailable")
    return data


def _youtube_page(url: str) -> _Page:
    """A YouTube page read for what its head and scripts name. Raises DiscoveryError."""

    try:
        response = http.get(url, headers=YOUTUBE_CONSENT)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")
    return _Page.read(response.body)


class _Page(HTMLParser):
    """The parts of an HTML page discovery reads: feed links, pictures and YouTube metadata."""

    def __init__(self) -> None:
        super().__init__()

        # Feed links in document order: `<link rel=alternate>` with a feed type, or an `<a>`
        # whose path looks like a feed.
        self.feed_hrefs: list[str] = []
        # Open Graph images come before `image_src`, wherever each stands.
        self.og_images: list[str] = []
        self.image_srcs: list[str] = []
        self.channel_ids: list[str] = []
        # Icons for home screens, and PNG icons, each as (size, href).
        self.touch_icons: list[tuple[int, str]] = []
        self.png_icons: list[tuple[int, str]] = []
        self.initial_data = ""
        # A watch page's publishing time, from its microdata.
        self.published = ""
        # The first YouTube video in a frame or in the Open Graph data.
        self.video_id = ""
        # The configurations of Podigee's players. One may name a script's variable instead of an
        # address; it still counts as a player.
        self.players: set[str] = set()
        self._script: list[str] | None = None

    @classmethod
    def read(cls, body: bytes) -> _Page:
        page = cls()
        page.feed(body.decode("utf-8", "replace"))
        page.close()
        return page

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: (value or "").strip() for name, value in attrs}
        rel = values.get("rel", "").lower().split()
        href = values.get("href", "")
        if tag == "link" and "alternate" in rel:
            if values.get("type", "").lower() in FEED_TYPES:
                self.feed_hrefs.append(href)
            self.channel_ids.append(_youtube_feed_channel(href))
        elif tag == "a" and FEED_PATH.search(split_link(href).path):
            self.feed_hrefs.append(href)
        elif tag == "link" and "image_src" in rel:
            self.image_srcs.append(href)
        elif tag == "link" and {"apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel):
            self.touch_icons.append((_icon_size(values), href))
        elif tag == "link" and "icon" in rel:
            # The picture view takes raster images, not SVG or ICO.
            png = split_link(href).path.lower().endswith(".png")
            if png or values.get("type", "").lower() == "image/png":
                self.png_icons.append((_icon_size(values), href))
        elif tag == "iframe":
            self._embed(values.get("src", ""))
        elif tag == "meta":
            if values.get("property") == "og:video":
                self._embed(values.get("content", ""))
            # The Open Graph property is meant for `property`; some pages name it with `name`.
            if "og:image" in (values.get("property"), values.get("name")):
                self.og_images.append(values.get("content", ""))
            if values.get("itemprop") == "channelId":
                self.channel_ids.append(values.get("content", ""))
            if values.get("itemprop") == "datePublished" and not self.published:
                self.published = values.get("content", "")
        if tag == "script" and "podigee-podcast-player" in values.get("class", "").split():
            self.players.add(values.get("data-configuration", ""))
        elif tag == "script" and not self.initial_data:
            # Only YouTube's `ytInitialData` script is read; after it, scripts are skipped.
            self._script = []

    def _embed(self, src: str) -> None:
        if not self.video_id:
            self.video_id = embedded_video(src)

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            text = "".join(self._script)
            if not self.initial_data and "ytInitialData" in text:
                self.initial_data = text
            self._script = None

    def picture(self, base: str) -> str:
        return next(
            filter(None, (http.resolve(href, base) for href in self.og_images + self.image_srcs)),
            "",
        )

    def channel_id(self) -> str:
        """The channel id from the feed link, the metadata tag or `ytInitialData`, in that order."""

        return next(filter(None, self.channel_ids), "") or self._metadata_id()

    def _metadata_id(self) -> str:
        try:
            channel_id = self.data()["metadata"]["channelMetadataRenderer"]["externalId"]
        except KeyError, TypeError:
            return ""
        return channel_id if isinstance(channel_id, str) else ""

    def description(self) -> str:
        """A watch page's video description from `ytInitialData`, or ""."""

        try:
            parts = self.data()["contents"]["twoColumnWatchNextResults"]["results"]["results"]
            text = next(
                part["videoSecondaryInfoRenderer"]["attributedDescription"]["content"]
                for part in parts["contents"]
                if "videoSecondaryInfoRenderer" in part
            )
        except KeyError, TypeError, StopIteration:
            return ""

        return text if isinstance(text, str) else ""

    def data(self) -> dict:
        """YouTube's `ytInitialData`, or {} when the page holds none or it does not parse."""

        if not (match := INITIAL_DATA.search(self.initial_data.strip())):
            return {}

        try:
            data = json.loads(match[1])
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


def _icon_size(values: dict[str, str]) -> int:
    """The width an icon's `sizes` names, such as 180 for "180x180"; 0 without a plain one."""

    found = ICON_SIZE.match(values.get("sizes", ""))
    return int(found[1]) if found else 0


def page_picture(url: str) -> str:
    """The preview picture a web page names, such as a broadcaster's page of a programme.

    Raises DiscoveryError "unavailable" when the page may answer later, else "not_found".
    """

    found, base = _head_page(url)
    if picture := found.picture(base):
        return picture
    raise DiscoveryError("not_found")


def site_icon(url: str) -> str:
    """The icon a website names for home screens: its largest `apple-touch-icon`.

    Without one, its largest PNG icon stands in, else `/apple-touch-icon.png`, where many sites
    serve one unnamed. Raises DiscoveryError as page_picture() does.
    """

    found, base = _head_page(url)
    for icons in (found.touch_icons, found.png_icons):
        ranked = sorted(icons, key=itemgetter(0), reverse=True)
        if icon := next(filter(None, (http.resolve(href, base) for _size, href in ranked)), None):
            return icon
    return http.resolve("/apple-touch-icon.png", base) or ""


def _head_page(url: str) -> tuple[_Page, str]:
    """A page read for what its head names, and the URL that answered."""

    try:
        response = http.get(url, max_bytes=PAGE_BYTES, timeout=PAGE_TIMEOUT)
    except http.FetchError as error:
        raise DiscoveryError("unavailable" if http.transient(error) else "not_found") from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")
    return _Page.read(response.body), response.url


def _youtube_feed_channel(href: str) -> str:
    """The channel id of a YouTube channel feed URL, or ""."""

    parts = split_link(href)
    if parts.hostname in YOUTUBE_HOSTS and parts.path == "/feeds/videos.xml":
        return parse_qs(parts.query).get("channel_id", [""])[0]
    return ""
