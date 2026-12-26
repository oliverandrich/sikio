# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetches a feed discovery found, at the URL it is stored by."""

from collections.abc import Sequence
from dataclasses import replace

from sikio.feeds import refresh
from sikio.feeds.discovery.base import DiscoveryError, Found
from sikio.feeds.discovery.mediathek import whole_series
from sikio.feeds.parser import ParsedFeed, mediathek_feed
from sikio.models import Feed


def fetch(url: str, aliases: Sequence[str] = (), *, whole: bool = False) -> Found:
    """Fetches a known feed URL, adding `aliases`, such as those an earlier discovery found.

    With `whole`, a Mediathek series is asked once for MEDIATHEK_WHOLE programmes; see
    whole_series(). Raises DiscoveryError with the reason of the failed poll.
    """

    whole = whole and mediathek_feed(url)
    polled = refresh.poll(whole_series(url) if whole else url)
    if polled.feed is None:
        raise DiscoveryError(polled.error)

    if whole:
        # Its refreshes ask `url`, so validators of the longer page must not answer them.
        assert polled.feed is not None
        polled = replace(polled, feed=replace(polled.feed, url=url), etag="", last_modified="")

    found = replace(settled(polled, url), backfill=whole)
    known = dict.fromkeys([*found.aliases, *aliases])
    return replace(found, aliases=tuple(alias for alias in known if alias != found.feed.url))


def settled(polled: refresh.Polled, requested: str) -> Found:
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
        or external_ids(named) != external_ids(feed)
    ):
        return found
    return Found(named, polled.etag, polled.last_modified)


def external_ids(feed: ParsedFeed) -> set[str]:
    return {entry.external_id for entry in feed.entries}
