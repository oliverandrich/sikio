# SPDX-License-Identifier: AGPL-3.0-or-later
"""What every module of discovery shares: its results, its error and reading JSON."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from sikio.feeds import http
from sikio.feeds.parser import ParsedEntry, ParsedFeed, split_link

if TYPE_CHECKING:
    # mediathek imports this module.
    from sikio.feeds.discovery.mediathek import Programme

SEARCH_HITS = 50
JSON_BYTES = 1_000_000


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
    # The YouTube video the link's page embeds; see webpage().
    video_id: str = ""
    # The external id of the episode the link's page is about; see webpage().
    episode: str = ""


@dataclass(frozen=True)
class Item:
    """One video or episode: the feed that holds it, and its external id there."""

    found: Found
    external_id: str

    @property
    def entry(self) -> ParsedEntry:
        return next(e for e in self.found.feed.entries if e.external_id == self.external_id)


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
class Stream:
    """A video file or HLS playlist for the <video>, an audio-only file and a views endpoint.

    The last two are "" when there is none.
    """

    video: str
    audio: str = ""
    views: str = ""


def term_of(term: str) -> str:
    """The trimmed term, which every search requires to hold 2 to 120 characters.

    Raises DiscoveryError "invalid_search" for another.
    """

    term = term.strip()
    if not 2 <= len(term) <= 120:
        raise DiscoveryError("invalid_search")
    return term


def read_json(url: str, *, body: object = None, max_bytes: int = JSON_BYTES) -> dict:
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


def string(value: object) -> str:
    """A value of untrusted JSON as text; "" for anything else."""

    return value if isinstance(value, str) else ""


def is_https(url: str) -> bool:
    """Whether a media URL is HTTPS, the only scheme the content security policy admits."""

    return split_link(url).scheme == "https"


def fitting_picture(sized: list[tuple[int, str]]) -> str:
    """Of (width, url) pairs, the smallest that fills a 48 px row at twice the density, else the
    largest; "" for none."""

    if not sized:
        return ""
    filling = [each for each in sized if each[0] >= 96]
    _width, url = min(filling) if filling else max(sized)
    return url
