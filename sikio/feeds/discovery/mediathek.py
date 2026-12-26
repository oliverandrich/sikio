# SPDX-License-Identifier: AGPL-3.0-or-later
"""The media libraries of the German public broadcasters, through MediathekViewWeb."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.conf import settings

from sikio.feeds import http
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    Item,
    SEARCH_HITS,
    SearchResult,
    read_json,
    string,
    term_of,
)
from sikio.feeds.parser import (
    MAX_VALUE,
    MEDIATHEK_PUBLIC,
    MEDIATHEK_VARIANT,
    ParsedEntry,
    ParsedFeed,
    duration,
    excerpt,
    mediathek_id,
    one_per_programme,
)
from sikio.models import DescriptionFormat, FeedKind

# One page per Mediathek search; its maintainer asks for sparing use. Variants take part of it.
MEDIATHEK_HITS = 75
MEDIATHEK_BYTES = 2_000_000
# A series feed asks for one page of this many programmes.
MEDIATHEK_PAGE = 20
# A series subscribed with every present item is fetched once with this many.
MEDIATHEK_WHOLE = 100
# A programme's description travels in the page's signed token, so it is capped.
MEDIATHEK_BLURB = 2000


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
        found = read_json(
            f"{settings.MEDIATHEK_URL}/api/query", body=query, max_bytes=MEDIATHEK_BYTES
        )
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


def _programme(hit: object) -> Programme | None:
    """A hit with a title, an id, a date and an https file; None for a variant."""

    if not isinstance(hit, dict):
        return None

    title, guid, at = string(hit.get("title")).strip(), hit.get("id"), hit.get("timestamp")
    if not title or MEDIATHEK_VARIANT.search(title) or not isinstance(guid, str) or not guid:
        return None
    if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at < 2**33:
        return None

    # The content security policy admits media from https only.
    files = (
        http.resolve(string(hit.get(name)), MEDIATHEK_PUBLIC)
        for name in ("url_video_hd", "url_video")
    )
    media_url = next((url for url in files if url and url.startswith("https:")), None)
    if media_url is None:
        return None

    seconds = hit.get("duration")
    programme = Programme(
        id=guid[:MAX_VALUE],
        title=title[:MAX_VALUE],
        channel=string(hit.get("channel")).strip()[:MAX_VALUE],
        topic=string(hit.get("topic")).strip()[:MAX_VALUE],
        description=string(hit.get("description")).strip()[:MEDIATHEK_BLURB],
        published_at=at,
        duration=duration(str(seconds)) if isinstance(seconds, int) else None,
        media_url=media_url,
        page_url=http.resolve(string(hit.get("url_website")), MEDIATHEK_PUBLIC) or "",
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


def whole_series(url: str) -> str:
    """A series feed's URL for one page of MEDIATHEK_WHOLE programmes."""

    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True)) | {"size": str(MEDIATHEK_WHOLE)}
    return parts._replace(query=urlencode(query)).geturl()
