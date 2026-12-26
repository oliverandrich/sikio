# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the feeds a web page is, links or embeds."""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import urlsplit

from sikio.feeds import http, refresh
from sikio.feeds.discovery.base import DiscoveryError, Found, Item
from sikio.feeds.discovery.page import Page
from sikio.feeds.discovery.peertube import peertube_feed, watched_video
from sikio.feeds.discovery.polling import fetch, settled
from sikio.feeds.discovery.youtube import video_channel
from sikio.feeds.parser import DJANGOTV_HOSTS

# Sites that index videos of YouTube channels. Any other page may embed a video beside its feed.
VIDEO_INDEX_HOSTS = (*DJANGOTV_HOSTS, "pyvideo.org", "www.pyvideo.org")
# The configuration of Podigee's player: the episode's page, then `/embed`.
PODIGEE_EPISODE = re.compile(r"\A(https://[^/?#\s]+/[^?#\s]+)/embed(?:[?#]|\Z)")
# Link discovery fetches at most this many candidates, to bound requests to a third party.
MAX_CANDIDATES = 5


def webpage(url: str) -> list[Found]:
    """A feed the URL answers with, else the feeds its page links.

    A video's page on one of VIDEO_INDEX_HOSTS leads to the channel of its YouTube video.
    """

    try:
        response = http.get(url)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    polled = refresh.answered(response)
    if polled.feed:
        return [settled(polled, url)]
    if response.status != 200:
        raise DiscoveryError(polled.error)
    if urlsplit(response.url).hostname in VIDEO_INDEX_HOSTS:
        page = Page.read(response.body)
        if page.video_id:
            return [replace(video_channel(page.video_id), video_id=page.video_id)]
        return _linked_feeds(page, response.url)

    # Before link discovery: a PeerTube video page links its comment feed.
    if (feed_url := peertube_feed(response.url)) is not None:
        # A channel's or an account's page leads to its feed for good, so it becomes an alias.
        path = [part for part in urlsplit(response.url).path.split("/") if part]
        return [fetch(feed_url, () if watched_video(path) else (url, response.url))]
    page = Page.read(response.body)
    try:
        linked = _linked_feeds(page, response.url)
    except DiscoveryError:
        if (embedded := _embedded_episode(page)) is None:
            raise
        return [replace(embedded, episode="") if _start_page(response.url, []) else embedded]

    if item := entry_at(linked, url, response.url):
        listed = replace(item.found, episode=item.external_id)
        return [listed if each is item.found else each for each in linked]

    # A site may link an old feed and embed newer episodes of another one.
    if _start_page(response.url, linked) or (embedded := _embedded_episode(page)) is None:
        return linked

    same = [each for each in linked if each.feed.url == embedded.feed.url]
    aliases = dict.fromkeys(alias for each in (embedded, *same) for alias in each.aliases)
    others = [each for each in linked if each not in same]
    return [replace(embedded, aliases=tuple(aliases)), *others]


def entry_at(found: list[Found], *urls: str) -> Item | None:
    """The episode whose page is at one of `urls`: the entry of its show's feed that links it.

    A feed's or a show's page finds no such entry.
    """

    pages = {_same_page(url) for url in urls}
    for each in found:
        for entry in each.feed.entries:
            if entry.page_url and _same_page(entry.page_url) in pages:
                return Item(each, entry.external_id)

    return None


def _same_page(url: str) -> str:
    """Two addresses of one page differ at most in a fragment or a trailing slash."""

    parts = urlsplit(url)
    return parts._replace(fragment="", path=parts.path.rstrip("/")).geturl()


def _start_page(url: str, linked: list[Found]) -> bool:
    """Whether a page is its site's or a linked show's start page, which is no episode's."""

    if urlsplit(url).path in ("", "/"):
        return True
    return any(
        each.feed.page_url and _same_page(each.feed.page_url) == _same_page(url) for each in linked
    )


def _embedded_episode(page: Page) -> Found | None:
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
        feeds = _linked_feeds(Page.read(response.body), response.url)
    except http.FetchError, DiscoveryError:
        return None

    item = entry_at(feeds, url, response.url)
    return replace(item.found, episode=item.external_id) if item else None


def _linked_feeds(page: Page, base: str) -> list[Found]:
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
    return [settled(polled, url) for url, polled in fetched.values()]
