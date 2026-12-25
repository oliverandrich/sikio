# SPDX-License-Identifier: AGPL-3.0-or-later
"""Parses the RSS of podcasts, PeerTube, MediathekViewWeb, DjangoTV and media.ccc.de, and YouTube
Atom.

Feed documents are untrusted, so a document with a DTD or entity declaration is refused.
Expat reads the document without namespace processing: elements keep their prefix, such as
`itunes:image`, and an undeclared prefix, which some feeds have, is no error.
YouTube Atom must come from a YouTube host. Generic blog feeds are refused, because the player
cannot play them.
"""

import hashlib
import re
from collections.abc import Callable, Iterable
from typing import Protocol
from dataclasses import dataclass, field
from itertools import islice
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import SplitResult, parse_qs, quote, unquote, urlsplit
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from sikio.feeds import http
from sikio.models import DescriptionFormat, FeedKind

ATOM = "http://www.w3.org/2005/Atom"
YOUTUBE_HOSTS = ("www.youtube.com", "youtube.com")
YOUTUBE_CHANNEL = re.compile(r"\AUC[A-Za-z0-9_-]{22}\Z")
YOUTUBE_VIDEO = re.compile(r"\A[A-Za-z0-9_-]{11}\Z")
YOUTUBE_EMBED_HOSTS = (*YOUTUBE_HOSTS, "www.youtube-nocookie.com")
# Embeds of a playlist and of a channel's live stream, which look like video ids.
YOUTUBE_EMBED_NAMES = ("videoseries", "live_stream")
MAX_ENTRIES = 500
MAX_CHAPTERS = 500
MAX_VALUE = 512
MAX_NOTES = 20_000
MAX_EXCERPT = 300
# Text read for an excerpt, before whitespace collapses; and HTML fed to the parser at once.
EXCERPT_SOURCE = MAX_EXCERPT + 100
EXCERPT_CHUNK = 2000
# A guid longer than this is hashed: the external id has an index, and long ids differ at the end.
MAX_EXTERNAL_ID = 2000
# Upper bound for runtimes and chapter starts.
LONGEST_RUNTIME = 7 * 24 * 60 * 60
PLAY_TIME_PART = re.compile(r"\A\d{1,6}(\.\d*)?\Z")
DURATION_PART = re.compile(r"\A\d{1,10}\Z")
MEDIATHEK_PUBLIC = "https://mediathekviewweb.de"
MEDIATHEK_HOST = "mediathekviewweb.de"
# Copies for audio description, plain language or sign language, and trailers.
MEDIATHEK_VARIANT = re.compile(
    r"Audiodeskription|Hörfassung|klare Sprache|Gebärdensprache|\bTrailer\b", re.IGNORECASE
)
# The ARD marks blocked files with /geo/, ZDF and 3sat with /de/, ORF with cms-austria.
GEO_BLOCKED = re.compile(r"/geo/|/de/|cms-austria")
DJANGOTV_HOSTS = ("djangotv.com", "www.djangotv.com")
# The items a DjangoTV feed lists at most.
DJANGOTV_FULL = 20
DJANGOTV_TITLE = re.compile(r"\A(?:Latest )?videos from ", re.IGNORECASE)
CCC_PUBLIC = "https://media.ccc.de"
CCC_HOST = "media.ccc.de"
# A conference's feed of its talks as MP4 files, which every browser plays.
CCC_FEED = re.compile(r"\A/c/([^/]+)/podcast/mp4-hq\.xml\Z")
# The descriptions of some conferences hold HTML. These tags break a line, the others do not.
LINE_TAGS = r"blockquote|br|h[1-6]|li|ol|p|pre|ul"
MARKUP = re.compile(rf"</?(?:a|b|code|em|i|strong|{LINE_TAGS})(?:\s[^<>]*)?/?>", re.IGNORECASE)
LINE_MARKUP = re.compile(rf"</?(?:{LINE_TAGS})(?:\s[^<>]*)?/?>", re.IGNORECASE)
CCC_TITLE = re.compile(r"\AChaos Computer Club - | \(high quality mp4\)\Z")


class InvalidFeedError(Exception):
    pass


class NoTalksError(InvalidFeedError):
    """What media.ccc.de answers for a conference without talks, and for an unknown one."""


@dataclass
class ParsedEntry:
    external_id: str
    title: str
    description_format: DescriptionFormat
    media_url: str = ""
    # A PeerTube video's audio-only file and its embed, which names the video for the API.
    audio_url: str = ""
    embed_url: str = ""
    video_id: str = ""
    page_url: str = ""
    image_url: str = ""
    chapters_url: str = ""
    description: str = ""
    excerpt: str = ""
    published_at: datetime | None = None
    duration: int | None = None
    # A list of {"at": seconds, "title": text}, or None to leave room for the chapters file.
    chapters: list[dict] | None = None
    # A YouTube Short; only the channel's Shorts playlist marks them.
    short: bool = False


@dataclass
class ParsedFeed:
    url: str
    title: str
    kind: FeedKind
    page_url: str = ""
    icon_url: str = ""
    # The https URL the feed names for itself, on its own host; discovery fetches that instead.
    self_url: str = ""
    # Minutes the channel may be cached, from <ttl>.
    ttl: int | None = None
    # A DjangoTV feed that lists as many items as it can, so an import can exceed it.
    full: bool = False
    entries: list[ParsedEntry] = field(default_factory=list)


def parse(body: bytes | str, url: str) -> ParsedFeed:
    """Parses a fetched document. Raises InvalidFeedError for anything but a playable feed."""

    root = _tree(body.encode() if isinstance(body, str) else body)
    if root.tag == "rss":
        feed = _rss(root, url)
    elif root.tag == "feed":
        feed = _youtube(root, url)
    elif root.tag == "hash" and ccc_conference(url):
        raise NoTalksError(root.tag)
    else:
        raise InvalidFeedError(root.tag)

    if not feed.title:
        raise InvalidFeedError("no title")
    return feed


def _first_entries(items: Iterable[Element], read: Callable[[Element], ParsedEntry | None]):
    """The first MAX_ENTRIES entries that `read` accepts. Later items are never read."""

    return list(islice(filter(None, map(read, items)), MAX_ENTRIES))


def _refuse_declaration(*args) -> None:
    raise InvalidFeedError("document type declaration")


def reader() -> expat.XMLParserType:
    """An expat parser that refuses a document with a DTD, which could declare entities.

    The refusal raises InvalidFeedError. Every reader of an untrusted document starts here.
    """

    created = expat.ParserCreate()
    # Expat reports a DOCTYPE before it reads any declaration in it, in whatever encoding.
    created.StartDoctypeDeclHandler = _refuse_declaration
    return created


def _tree(data: bytes) -> Element:
    parsing = reader()
    builder = TreeBuilder()
    parsing.StartElementHandler = builder.start
    parsing.EndElementHandler = builder.end
    parsing.CharacterDataHandler = builder.data
    try:
        parsing.Parse(data, True)
    except expat.ExpatError as error:
        raise InvalidFeedError(str(error)) from error

    return builder.close()


def _rss(root: Element, url: str) -> ParsedFeed:
    channel = _child(root, "channel")
    if channel is None:
        raise InvalidFeedError("no channel")

    items = _children(channel, "item")
    if mediathek_feed(url):
        return _mediathek(channel, items, url)
    if _djangotv_feed(url):
        return _djangotv(channel, items, url)
    if ccc_conference(url):
        return _ccc(channel, items, url)

    kind = _rss_kind(root, channel, items)
    read = _peertube_entry if kind == FeedKind.PEERTUBE else _podcast_entry
    return ParsedFeed(
        url=url,
        title=_value(channel, "title"),
        kind=kind,
        page_url=_page(channel, url),
        icon_url=_image(channel, url),
        self_url=_self_url(root, channel, url),
        ttl=_ttl(channel),
        entries=_first_entries(items, lambda item: read(item, url)),
    )


def _rss_kind(root: Element, channel: Element, items: list[Element]) -> FeedKind:
    """PeerTube by its generator, else by the items, where audio wins.

    PeerTube RSS declares the podcast namespace, so the generator is read first. A podcast with
    one video episode stays a podcast; read as PeerTube, its audio episodes would be dropped.
    """

    if _value(channel, "generator").startswith("PeerTube"):
        return FeedKind.PEERTUBE
    if any(_podcast_item(item) for item in items):
        return FeedKind.PODCAST
    if any(_peertube_item(item) for item in items):
        return FeedKind.PEERTUBE

    # A show that has not published yet looks like a blog whose items were all refused.
    if {"xmlns:itunes", "xmlns:podcast"} & set(root.keys()):
        return FeedKind.PODCAST
    raise InvalidFeedError("no playable items")


def mediathek_feed(url: str) -> bool:
    """A search feed of the public MediathekViewWeb instance.

    Its items look like neither podcast nor PeerTube items, so the address marks it. Another
    instance's feed is parsed under the public address; see `refresh.poll()`.
    """

    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        return False

    # An imported address keeps the case its file wrote.
    return (
        parts.scheme == "https"
        and parts.hostname == MEDIATHEK_HOST
        and port is None
        and parts.username is None
        and parts.path == "/feed"
    )


def _mediathek(channel: Element, items: list[Element], url: str) -> ParsedFeed:
    """A series: the topic and broadcaster as the first item names them, else its search."""

    first = items[0] if items else None
    topic, broadcaster = _value(first, "category"), _value(first, "dc:creator")
    title = " · ".join(filter(None, (topic, broadcaster))) if topic else _searched(url)
    entries = filter(None, map(_mediathek_entry, items))
    return ParsedFeed(
        url=url,
        title=title[:MAX_VALUE],
        kind=FeedKind.MEDIATHEK,
        ttl=_ttl(channel),
        # Every item is read: a later item may be the open copy of an earlier one.
        entries=one_per_programme(entries)[:MAX_ENTRIES],
    )


def search_words(url: str) -> list[str]:
    """The words of a Mediathek feed's search, such as `!ard` and `#Die,Sendung`."""

    return " ".join(parse_qs(urlsplit(url).query).get("query", [])).split()


def _searched(url: str) -> str:
    """The topic and channel of a search such as `!ard #Die,Sendung`."""

    words = search_words(url)
    channels = " ".join(word[1:] for word in words if word.startswith("!"))
    topics = " ".join(
        word.removeprefix("#").replace(",", " ") for word in words if not word.startswith("!")
    )
    return " · ".join(filter(None, (topics, channels)))


def _mediathek_entry(item: Element) -> ParsedEntry | None:
    """A programme with an https file. The content security policy admits media from https only."""

    title = _value(item, "title")
    media_url = http.resolve(_attr(_child(item, "enclosure"), "url"), MEDIATHEK_PUBLIC) or ""
    guid = _text(_child(item, "guid")).strip()
    if (
        not title
        or MEDIATHEK_VARIANT.search(title)
        or not media_url.startswith("https:")
        or not guid
    ):
        return None

    page = _page(item, MEDIATHEK_PUBLIC, "websiteUrl")
    notes, kind = _notes(item, [("description", DescriptionFormat.TEXT)])
    return ParsedEntry(
        external_id=mediathek_id(page, title, guid),
        title=title,
        media_url=media_url,
        page_url=page,
        published_at=parse_date(_value(item, "pubDate")),
        duration=duration(_value(item, "duration")),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def mediathek_id(page: str, title: str, guid: str) -> str:
    """A programme's external id: its page and title, else MediathekViewWeb's guid.

    The guid changes between fetches. A page may hold several programmes.
    """

    return external_id(f"{page} {title}" if page else guid)


class Copy(Protocol):
    """A copy of a programme, in a feed or in a search."""

    @property
    def external_id(self) -> str: ...

    @property
    def media_url(self) -> str: ...


def one_per_programme[T: Copy](entries: Iterable[T]) -> list[T]:
    """One copy of each programme in the order of its first copy, the open one if any.

    MediathekViewWeb lists a copy blocked outside Germany, Austria or Switzerland beside the open
    one. Both carry the same external id.
    """

    kept: dict[str, T] = {}
    for entry in entries:
        first = kept.get(entry.external_id)
        if first is None or (
            GEO_BLOCKED.search(first.media_url) and not GEO_BLOCKED.search(entry.media_url)
        ):
            kept[entry.external_id] = entry
    return list(kept.values())


def _djangotv_feed(url: str) -> bool:
    """A feed of one conference, year, podcast or other channel on DjangoTV.

    Its items look like a blog's, so the address marks it. The site's own feed at `/feeds/`
    lists 10 items of all channels, fewer than an import can bring, so it does not count.
    """

    parts = urlsplit(url)
    return parts.hostname in DJANGOTV_HOSTS and parts.path.endswith("/feed/")


def _djangotv(channel: Element, items: list[Element], url: str) -> ParsedFeed:
    return ParsedFeed(
        url=url,
        title=DJANGOTV_TITLE.sub("", _value(channel, "title")),
        kind=FeedKind.DJANGOTV,
        page_url=_page(channel, url),
        ttl=_ttl(channel),
        # Counts the items without a YouTube video too. A year's feed holds all of its items.
        full=len(items) >= DJANGOTV_FULL and not urlsplit(url).path.startswith("/videos/"),
        entries=_first_entries(items, lambda item: _djangotv_entry(item, url)),
    )


def _djangotv_entry(item: Element, feed_url: str) -> ParsedEntry | None:
    title, page = _value(item, "title"), _page(item, feed_url)
    media = _child(item, "media:content")
    video_id = embedded_video(_attr(media, "url"))
    if not title or not video_id or urlsplit(page).hostname not in DJANGOTV_HOSTS:
        return None

    notes, kind = _notes(item, [("description", DescriptionFormat.TEXT)])
    return ParsedEntry(
        external_id=external_id(_text(_child(item, "guid")).strip() or page),
        title=title,
        video_id=video_id,
        page_url=page,
        published_at=parse_date(_value(item, "pubDate")),
        image_url=_image(item, feed_url),
        duration=duration(_attr(media, "duration")),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def ccc_conference(url: str) -> str:
    """The acronym of the conference whose feed on media.ccc.de `url` is, or "".

    The items look like neither podcast nor PeerTube items, so the address marks the feed.
    """

    parts = urlsplit(url)
    match = CCC_FEED.match(parts.path) if parts.hostname == CCC_HOST else None
    return unquote(match[1]) if match else ""


def ccc_page(conference: str) -> str:
    """The page of a conference on media.ccc.de, named by its acronym."""

    return f"{CCC_PUBLIC}/c/{quote(conference, safe='')}"


def ccc_feed(conference: str) -> str:
    """The feed of a conference on media.ccc.de, named by its acronym."""

    return f"{ccc_page(conference)}/podcast/mp4-hq.xml"


def no_talks(url: str, title: str) -> ParsedFeed:
    """The feed at `url` of a conference that has released no talk yet."""

    page = ccc_page(ccc_conference(url))
    return ParsedFeed(url=url, title=title[:MAX_VALUE], kind=FeedKind.CCC, page_url=page)


def _ccc(channel: Element, items: list[Element], url: str) -> ParsedFeed:
    return ParsedFeed(
        url=url,
        title=CCC_TITLE.sub("", _value(channel, "title")),
        kind=FeedKind.CCC,
        page_url=_page(channel, url),
        icon_url=_image(channel, url),
        ttl=_ttl(channel),
        entries=_first_entries(items, lambda item: _ccc_entry(item, url)),
    )


def _ccc_entry(item: Element, feed_url: str) -> ParsedEntry | None:
    """A talk with an https file. The content security policy admits media from https only.

    The guid names the file and the time of its upload, so it changes with a new upload. The
    identifier is the talk's own.
    """

    title = _value(item, "title").removesuffix(f"({ccc_conference(feed_url)})").strip()
    media_url = http.resolve(_attr(_child(item, "enclosure"), "url"), feed_url) or ""
    identifier = _text(_child(item, "dc:identifier")).strip()
    video = _enclosure_type(item).startswith("video/")
    if not title or not identifier or not video or not media_url.startswith("https:"):
        return None

    notes, kind = _notes(item, [("description", DescriptionFormat.TEXT)])
    if MARKUP.search(notes):
        notes, kind = _with_breaks(notes), DescriptionFormat.HTML

    return ParsedEntry(
        external_id=external_id(identifier),
        title=title,
        media_url=media_url,
        page_url=_page(item, feed_url),
        published_at=parse_date(_value(item, "pubDate")),
        image_url=_image(item, feed_url),
        duration=duration(_value(item, "itunes:duration")),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def _with_breaks(notes: str) -> str:
    """HTML whose plain line breaks still show: `<br>` after each line without a tag for one."""

    *lines, last = notes.splitlines()
    return "\n".join(
        [*(line if LINE_MARKUP.search(line) else f"{line}<br>" for line in lines), last]
    )


def split_link(href: str) -> SplitResult:
    """The parts of an untrusted link; empty ones for a malformed link."""

    try:
        return urlsplit(href)
    # An unclosed IPv6 bracket, for one.
    except ValueError:
        return urlsplit("")


def embedded_video(url: str) -> str:
    """The video id of a YouTube embed URL, or ""."""

    parts = split_link(url)
    match parts.path.split("/"):
        case ["", "embed", name] if parts.hostname in YOUTUBE_EMBED_HOSTS:
            if YOUTUBE_VIDEO.match(name) and name not in YOUTUBE_EMBED_NAMES:
                return name
    return ""


def _youtube(root: Element, url: str) -> ParsedFeed:
    channel_id = _value(root, "yt:channelId")
    # The feed's channel id may omit the UC prefix that entries and channel URLs carry.
    if len(channel_id) == 22:
        channel_id = "UC" + channel_id

    # The id is polled later, and any other server could name any channel.
    if not YOUTUBE_CHANNEL.match(channel_id) or urlsplit(url).hostname not in YOUTUBE_HOSTS:
        raise InvalidFeedError("not a YouTube channel feed")

    return ParsedFeed(
        url=url,
        title=_value(root, "title"),
        kind=FeedKind.YOUTUBE,
        # Built from the validated id, not from a link in the document.
        page_url=f"https://www.youtube.com/channel/{channel_id}",
        entries=_first_entries(_children(root, "entry"), lambda item: _youtube_entry(item, url)),
    )


def _enclosure_type(item: Element) -> str:
    return _attr(_child(item, "enclosure"), "type")


def _podcast_item(item: Element) -> bool:
    kind = _enclosure_type(item)
    return kind.startswith("audio/") or kind == "application/ogg"


def _peertube_item(item: Element) -> bool:
    embedded = _attr(_child(item, "media:embed"), "url") != ""
    return embedded and _enclosure_type(item).startswith("video/")


def _podcast_entry(item: Element, feed_url: str) -> ParsedEntry | None:
    title = _value(item, "title")
    media_url = http.resolve(_attr(_child(item, "enclosure"), "url"), feed_url)
    if not _podcast_item(item) or not title or not media_url:
        return None

    notes, kind = _notes(
        item,
        [
            ("content:encoded", DescriptionFormat.HTML),
            ("description", DescriptionFormat.HTML),
            ("itunes:summary", DescriptionFormat.TEXT),
        ],
    )
    return ParsedEntry(
        external_id=external_id(_text(_child(item, "guid")).strip() or media_url),
        title=title,
        media_url=media_url,
        page_url=_page(item, feed_url),
        chapters=_listed_chapters(item),
        chapters_url=_chapters_url(item, feed_url),
        published_at=parse_date(_value(item, "pubDate")),
        image_url=_image(item, feed_url),
        duration=duration(_value(item, "itunes:duration")),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def _peertube_entry(item: Element, feed_url: str) -> ParsedEntry | None:
    """A video without a file to play: its renditions are HLS fragments, not files.

    The instance's API names the playlist at play time, found through the embed URL. The feed
    gives that URL, so a later PeerTube release may change its format. The audio-only file has
    height 0 and plays as it is.
    """

    title = _value(item, "title")
    embed_url = http.resolve(_attr(_child(item, "media:embed"), "url"), feed_url)
    if not title or not embed_url:
        return None

    renditions = _children(_child(item, "media:group"), "media:content")
    audio = next((node for node in renditions if _attr(node, "height") == "0"), None)
    notes, kind = _notes(
        item,
        [("content:encoded", DescriptionFormat.HTML), ("description", DescriptionFormat.HTML)],
    )
    return ParsedEntry(
        external_id=external_id(_text(_child(item, "guid")).strip() or embed_url),
        title=title,
        audio_url=http.resolve(_attr(audio, "url"), feed_url) or "",
        embed_url=embed_url,
        page_url=_page(item, feed_url),
        chapters_url=_chapters_url(item, feed_url),
        published_at=parse_date(_value(item, "pubDate")),
        image_url=_image(item, feed_url),
        # Every rendition carries the same duration.
        duration=duration(next(filter(None, (_attr(node, "duration") for node in renditions)), "")),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def _youtube_entry(item: Element, feed_url: str) -> ParsedEntry | None:
    video_id = _value(item, "yt:videoId")
    title = _value(item, "title")
    if not YOUTUBE_VIDEO.match(video_id) or not title:
        return None

    group = _child(item, "media:group")
    notes, kind = _notes(group, [("media:description", DescriptionFormat.TEXT)])
    alternate = next(
        (
            _attr(link, "href")
            for link in _children(item, "link")
            if _attr(link, "rel") == "alternate"
        ),
        "",
    )
    return ParsedEntry(
        external_id=f"yt:video:{video_id}",
        title=title,
        video_id=video_id,
        page_url=http.resolve(alternate, feed_url) or "",
        published_at=parse_date(_value(item, "published")),
        image_url=_image(group, feed_url),
        description=notes,
        description_format=kind,
        excerpt=excerpt(notes, kind),
    )


def _self_url(root: Element, channel: Element, url: str) -> str:
    """The https URL in an Atom `<link rel="self">` on the feed's own host, or "".

    Feed content is shared between accounts, so a URL on another host is ignored. The port must
    match, or the feed came over http on port 80 and the URL names 443. Feeds bind Atom to
    `atom`, `atom10` or no prefix; an inner `xmlns` declaration overrides an outer one.
    """

    at = urlsplit(url)
    for node in channel:
        if node.tag == "link":
            key = "xmlns"
        elif node.tag.endswith(":link"):
            key = "xmlns:" + node.tag.removesuffix(":link")
        else:
            continue

        namespace = next(
            (scope.get(key) for scope in (node, channel, root) if key in scope.keys()), None
        )
        if namespace != ATOM or _attr(node, "rel").strip().lower() != "self":
            continue

        href = http.resolve(_attr(node, "href"), url)
        if not href:
            continue

        target = urlsplit(href)
        if target.scheme == "https" and target.hostname == at.hostname:
            port = target.port or http.default_port(target.scheme)
            fetched = at.port or http.default_port(at.scheme)
            over_http = at.scheme == "http" and fetched == 80
            if port == fetched or (over_http and port == 443):
                return href

    return ""


def _ttl(channel: Element) -> int | None:
    value = _value(channel, "ttl")
    return int(value) if value.isascii() and value.isdigit() and int(value) > 0 else None


def _page(node: Element, feed_url: str, name: str = "link") -> str:
    """The page from `<link>` or `name`, checked like artwork: it is untrusted and a link."""

    return http.resolve(_text(_child(node, name)), feed_url) or ""


def _image(node: Element | None, feed_url: str) -> str:
    """Artwork from one of the three elements publishers use."""

    href = (
        _attr(_child(node, "itunes:image"), "href")
        or _attr(_child(node, "media:thumbnail"), "url")
        or _value(_child(node, "image"), "url")
    )
    return http.resolve(href, feed_url) or ""


def _chapters_url(item: Element, feed_url: str) -> str:
    """Podcasting 2.0 links a JSON chapters file with `url`. Podigee writes `href`."""

    link = _child(item, "podcast:chapters")
    return http.resolve(_attr(link, "url") or _attr(link, "href"), feed_url) or ""


def _listed_chapters(item: Element) -> list[dict] | None:
    """Podlove Simple Chapters in time order. Fewer than two count as none."""

    chapters = [
        {"at": at, "title": title}
        for chapter in _children(_child(item, "psc:chapters"), "psc:chapter")
        if (at := play_time(_attr(chapter, "start"))) is not None
        and (title := _attr(chapter, "title").strip())
    ]
    chapters.sort(key=lambda chapter: chapter["at"])
    return chapters[:MAX_CHAPTERS] if len(chapters) >= 2 else None


def _clock(value: str, part: re.Pattern) -> float | None:
    """Seconds of SS, MM:SS or HH:MM:SS when every part matches `part`."""

    parts = value.strip().split(":")
    if len(parts) > 3 or not all(part.match(each) for each in parts):
        return None

    seconds = 0.0
    for each in parts:
        seconds = seconds * 60 + float(each)
    return seconds


def play_time(value: str) -> int | None:
    """Seconds of a Normal Play Time start, which may carry a fraction, up to one week."""

    seconds = _clock(value, PLAY_TIME_PART)
    return int(seconds) if seconds is not None and seconds <= LONGEST_RUNTIME else None


def duration(value: str) -> int | None:
    """Seconds of an `itunes:duration`, from one second to one week."""

    seconds = _clock(value, DURATION_PART)
    return int(seconds) if seconds is not None and 1 <= seconds <= LONGEST_RUNTIME else None


def parse_date(value: str) -> datetime | None:
    """ISO 8601 or RFC 2822 in any form the standard library reads. Without a zone, UTC."""

    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except TypeError, ValueError, IndexError:
            return None

    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def external_id(guid: str) -> str:
    if len(guid.encode()) > MAX_EXTERNAL_ID:
        return "sha256:" + hashlib.sha256(guid.encode()).hexdigest()
    return guid


def _notes(
    node: Element | None, names: list[tuple[str, DescriptionFormat]]
) -> tuple[str, DescriptionFormat]:
    """The first non-empty element and the format its specification defines. Never guessed."""

    for name, kind in names:
        if notes := _text(_child(node, name)).strip():
            return notes[:MAX_NOTES], kind
    return "", names[0][1]


class _TextOf(HTMLParser):
    SKIPPED = ("script", "style")

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs) -> None:
        self.skipping += tag in self.SKIPPED

    def handle_endtag(self, tag) -> None:
        if tag in self.SKIPPED and self.skipping:
            self.skipping -= 1

    def handle_data(self, data) -> None:
        if not self.skipping:
            self.parts.append(data)


def plain_text(html: str, separator: str = " ") -> str:
    """The text of `html` without scripts and styles, its text nodes joined with `separator`."""

    reader = _TextOf()
    reader.feed(html)
    reader.close()
    return separator.join(reader.parts)


def excerpt(notes: str, kind: str) -> str:
    """Plain text under a title in lists, at most 300 characters."""

    if kind == DescriptionFormat.HTML:
        reader = _TextOf()
        # Read in parts until enough text is in: an HTML parse of 20,000 characters is slow.
        # The parser holds text back until the next tag, so a part never splits a word.
        for start in range(0, len(notes), EXCERPT_CHUNK):
            reader.feed(notes[start : start + EXCERPT_CHUNK])
            if sum(map(len, reader.parts)) > EXCERPT_SOURCE:
                break

        reader.close()

        # Text nodes are joined with a space, so adjacent paragraphs do not merge into one word.
        notes = " ".join(reader.parts)

    text = re.sub(r"\s+", " ", notes[:EXCERPT_SOURCE])
    # The joining space also lands before punctuation after a link.
    text = re.sub(r" ([.,;:!?)\]])", r"\1", text)
    return text.strip()[:MAX_EXCERPT].rstrip()


def _children(node: Element | None, name: str) -> list[Element]:
    return [child for child in node if child.tag == name] if node is not None else []


def _child(node: Element | None, name: str) -> Element | None:
    return next((child for child in node if child.tag == name), None) if node is not None else None


def _text(node: Element | None) -> str:
    return "".join(node.itertext()) if node is not None else ""


def _value(node: Element | None, name: str) -> str:
    return _text(_child(node, name)).strip()[:MAX_VALUE]


def _attr(node: Element | None, name: str) -> str:
    return node.get(name, "") if node is not None else ""
