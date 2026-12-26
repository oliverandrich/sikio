# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube: links to channels, handles and videos, watch pages and the search."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlencode, urlsplit

from sikio.feeds import http
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    Item,
    SearchResult,
    fitting_picture,
    read_json,
    term_of,
)
from sikio.feeds.discovery.page import Page, youtube_feed_channel
from sikio.feeds.discovery.polling import fetch
from sikio.feeds.parser import (
    YOUTUBE_CHANNEL,
    YOUTUBE_HOSTS,
    YOUTUBE_VIDEO,
    ParsedEntry,
    MAX_NOTES,
    excerpt,
)
from sikio.models import DescriptionFormat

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
YOUTUBE_HITS = 20
# YouTube's result filters for channels and for videos.
YOUTUBE_CHANNELS = "EgIQAg=="
YOUTUBE_VIDEOS = "EgIQAQ=="


def youtube_link(url: str) -> Found:
    parts = urlsplit(url)
    path = [part for part in parts.path.split("/") if part]
    query = parse_qs(parts.query)
    match path:
        case ["feeds", "videos.xml"]:
            return _channel_feed(youtube_feed_channel(url))
        case ["channel", channel_id, *_]:
            return _channel_feed(channel_id)
        case [handle, *_] if handle.startswith("@"):
            return _channel_page(f"https://www.youtube.com/{handle}")
        case ["c" | "user" as prefix, name, *_]:
            return _channel_page(f"https://www.youtube.com/{prefix}/{name}")

    return video_channel(video_id_in(parts.hostname or "", path, query))


def video_id_in(host: str, path: list[str], query: dict[str, list[str]]) -> str:
    match path:
        case [video_id] if host in ("youtu.be", "www.youtu.be"):
            return video_id
        case ["shorts" | "live" | "embed", video_id, *_]:
            return video_id
        case ["watch"]:
            return query.get("v", [""])[0]
    return ""


def video_channel(video_id: str) -> Found:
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
        return read_json(f"https://www.youtube.com/oembed?{query}")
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
    return youtube_link(author)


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


def video_item(found: Found, video_id: str, *, short: bool) -> Item:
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
    """A hit's picture; see fitting_picture(). Channel avatars come without a scheme."""

    sized = [
        (picture["width"], picture["url"])
        for picture in (hit.get("thumbnail") or {}).get("thumbnails") or []
        if isinstance(picture, dict)
        and isinstance(picture.get("width"), int)
        and isinstance(picture.get("url"), str)
    ]
    return http.resolve(fitting_picture(sized), "https://www.youtube.com") or ""


def _youtube_page(url: str) -> Page:
    """A YouTube page read for what its head and scripts name. Raises DiscoveryError."""

    try:
        response = http.get(url, headers=YOUTUBE_CONSENT)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")
    return Page.read(response.body)
