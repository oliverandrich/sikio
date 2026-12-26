# SPDX-License-Identifier: AGPL-3.0-or-later
"""PeerTube: links to an instance, its videos' files and the search across instances."""

from collections.abc import Callable
from urllib.parse import quote, urlencode, urlsplit

from django.conf import settings

from sikio.feeds import http
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    Item,
    SEARCH_HITS,
    SearchResult,
    Stream,
    fitting_picture,
    is_https,
    read_json,
    string,
    term_of,
)
from sikio.feeds.parser import ParsedEntry, MAX_NOTES, duration, external_id, parse_date
from sikio.models import DescriptionFormat

# PeerTube's feed of an instance's videos; a query narrows it to a channel or an account.
PEERTUBE_FEED = "/feeds/videos.xml"
# The tallest video the player asks for; the dock shows no more.
MAX_VIDEO_HEIGHT = 1080


def peertube_feed(url: str) -> str | None:
    """The feed a link of a PeerTube instance leads to; None for a host that runs other software.

    Any host may run PeerTube, so its NodeInfo decides. A link the routes do not know raises
    DiscoveryError("not_found"). Channels and accounts are named in links but numbered in feeds.
    """

    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if not _runs_peertube(origin):
        return None

    path = [part for part in parts.path.split("/") if part]
    if video_id := watched_video(path):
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


def watched_video(path: list[str]) -> str:
    """The video id of a PeerTube watch path, in its short or long spelling; else empty."""

    match path:
        case ["w", video_id, *_] | ["videos", "watch", video_id, *_]:
            return video_id
    return ""


def _runs_peertube(origin: str) -> bool:
    """Whether NodeInfo names PeerTube. Only its 2.0 document on the same host counts."""

    try:
        links = read_json(f"{origin}/.well-known/nodeinfo").get("links")
        href = next(
            link["href"]
            for link in (links if isinstance(links, list) else [])
            if isinstance(link, dict)
            and str(link.get("rel", "")).endswith("/schema/2.0")
            and isinstance(link.get("href"), str)
        )
        if urlsplit(href).hostname != urlsplit(origin).hostname:
            return False
        software = read_json(href).get("software")
    # urlsplit() refuses a malformed address, such as an unclosed IPv6 bracket.
    except DiscoveryError, StopIteration, ValueError:
        return False

    return isinstance(software, dict) and str(software.get("name", "")).lower() == "peertube"


def _peertube_api(origin: str, resource: str, name: str) -> dict:
    """What the instance's API states about a video, channel or account. A video takes either id."""

    try:
        return read_json(f"{origin}/api/v1/{resource}/{quote(name, safe='')}")
    except DiscoveryError as error:
        raise DiscoveryError("not_found") from error


def _owner_feed(origin: str, parameter: str, owner: object) -> str:
    """The feed of a channel or an account, which the API numbers."""

    owner_id = owner.get("id") if isinstance(owner, dict) else None
    if type(owner_id) is not int:
        raise DiscoveryError("not_found")
    return f"{origin}{PEERTUBE_FEED}?{parameter}={owner_id}"


def peertube_item(found: Found, video_id: str) -> Item:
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

    video = read_json(api)
    playlists = video.get("streamingPlaylists")
    urls = [
        each["playlistUrl"]
        for each in (playlists if isinstance(playlists, list) else [])
        if isinstance(each, dict) and isinstance(each.get("playlistUrl"), str)
    ]

    playlist = http.resolve(urls[0], origin) if urls else None
    stream = playlist or _web_video(origin, video) or ""
    if not is_https(stream):
        raise DiscoveryError("not_found")

    audio = http.resolve(_audio_file(video), origin) or audio
    return Stream(stream, audio if is_https(audio) else "", f"{api}/views")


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


def _peertube_search(
    term: str, kind: str, filters: dict, read: Callable[[dict, str], SearchResult | None]
) -> list[SearchResult]:
    base = settings.PEERTUBE_SEARCH_URL
    query = urlencode({"search": term_of(term), "count": SEARCH_HITS, **filters})
    try:
        hits = read_json(f"{base}/api/v1/search/{kind}?{query}").get("data")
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
    url = http.resolve(string(hit.get("url")), base)
    if not url or not isinstance(title, str):
        return None

    avatars = hit.get("avatars")
    # Older instances name the file `url`, or only its `path` on the instance.
    sized = [
        (avatar["width"], avatar.get("fileUrl") or avatar.get("url") or avatar.get("path"))
        for avatar in (avatars if isinstance(avatars, list) else [])
        if isinstance(avatar, dict) and isinstance(avatar.get("width"), int)
    ]
    picture = fitting_picture([(width, link) for width, link in sized if isinstance(link, str)])

    return SearchResult(
        url=url,
        title=title[:512],
        author=string(host)[:512],
        icon_url=http.resolve(picture, url) or "",
        kind="peertube-channel",
    )


def _peertube_video(hit: dict, base: str) -> SearchResult | None:
    """A video's hit; it names its channel, which a subscription follows."""

    title, owner = hit.get("name"), hit.get("channel")
    if not isinstance(title, str) or not isinstance(owner, dict):
        return None

    channel = owner.get("displayName")
    link = http.resolve(string(hit.get("url")), base)
    url = http.resolve(string(owner.get("url")), base)
    if not link or not url or not isinstance(channel, str):
        return None

    return SearchResult(
        url=url,
        title=title[:512],
        author=channel[:512],
        icon_url=http.resolve(string(hit.get("thumbnailUrl")), link) or "",
        kind="peertube-video",
        link=link,
    )
