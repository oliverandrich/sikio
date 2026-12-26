# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apple Podcasts: links to shows and episodes, the search and artwork of its directory."""

import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from sikio.feeds import http
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    Item,
    SEARCH_HITS,
    SearchResult,
    read_json,
    term_of,
)
from sikio.feeds.discovery.polling import fetch
from sikio.feeds.parser import external_id

APPLE_HOSTS = ("podcasts.apple.com", "itunes.apple.com")
APPLE_ORIGIN = "https://itunes.apple.com"
APPLE_ID = re.compile(r"/id(\d+)(?:/|\Z)")


def apple_link(url: str) -> Found:
    """The feed of an Apple Podcasts show, which the lookup API names; the page holds none."""

    if not (match := APPLE_ID.search(urlsplit(url).path)):
        raise DiscoveryError("not_found")

    try:
        feed_url = read_json(f"{APPLE_ORIGIN}/lookup?id={match[1]}")["results"][0]["feedUrl"]
    except (DiscoveryError, KeyError, IndexError, TypeError) as error:
        raise DiscoveryError("not_found") from error
    return fetch(str(feed_url))


def apple_item(found: Found, parts) -> Item:
    """An Apple Podcasts episode link: the lookup API names the episode's guid in its feed."""

    show = APPLE_ID.search(parts.path)
    episode = parse_qs(parts.query).get("i", [""])[0]
    if not show or not episode:
        raise DiscoveryError("not_an_item")

    query = urlencode({"id": show[1], "entity": "podcastEpisode", "limit": 200})
    try:
        results = read_json(f"{APPLE_ORIGIN}/lookup?{query}")["results"]
        guid = next(hit["episodeGuid"] for hit in results if str(hit.get("trackId")) == episode)
    except (DiscoveryError, AttributeError, KeyError, TypeError, StopIteration) as error:
        raise DiscoveryError("not_found") from error

    held = external_id(str(guid))
    if not any(entry.external_id == held for entry in found.feed.entries):
        raise DiscoveryError("not_found")
    return Item(found, held)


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
    results = read_json(f"{APPLE_ORIGIN}/search?{query}").get("results")
    if not isinstance(results, list):
        raise DiscoveryError("unavailable")
    return results


def _directory_picture(url: Any) -> str:
    """A picture URL from Apple's directory, or "" for a missing or unsafe one."""

    return http.resolve(url, APPLE_ORIGIN) or "" if isinstance(url, str) else ""
