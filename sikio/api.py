# SPDX-License-Identifier: AGPL-3.0-or-later
"""The browser extension's API under `/api/v1/`, with the contract of sikio-extension.

Requests carry a bearer token (RFC 6750) instead of a session, so the views are exempt from
CSRF: a browser attaches no bearer token on its own. Errors are JSON objects with `error`;
docs/api.md lists them.

The extension detects pages itself and asks `match` which of their sources the account
follows. It calls `lookup` only for a page it detected, and adds with `subscribe` and `items`.
These resolve the page with sikio.feeds.discovery, as `/add/` does.
"""

import re
from collections.abc import Callable
from functools import wraps
from typing import Any

from urllib.parse import urlsplit

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from ithibati.payload import json_body
from sikio import extensions, library, pictures
from sikio.feeds import discovery, http
from sikio.feeds.discovery import DiscoveryError, Found, Item
from sikio.models import Feed, FeedAlias, PlaybackStatus, Subscription, User

# The scheme is case-insensitive.
BEARER = re.compile(r"bearer\s+(\S+)\s*", re.IGNORECASE)


def error(code: str, status: int) -> JsonResponse:
    return JsonResponse({"error": code}, status=status)


def extension_api(view: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Serves `view` to a connected extension's token only, with its account as `request.user`.

    A session alone does not count, so a page of another site cannot use the signed-in browser.
    """

    @csrf_exempt
    @never_cache
    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        found = BEARER.fullmatch(request.headers.get("Authorization", ""))
        account = found and extensions.authenticate(found[1])
        if not account:
            refused = error("invalid_token", 401)
            refused["WWW-Authenticate"] = "Bearer"
            return refused

        request.user = account
        return view(request, *args, **kwargs)

    return wrapper


@csrf_exempt
@never_cache
@require_POST
def token(request: HttpRequest) -> JsonResponse:
    """Exchanges an authorization code and its PKCE verifier for a token. Errors follow RFC 6749."""

    match json_body(request):
        case {"code": str(code), "code_verifier": str(verifier), "redirect_uri": str(uri)}:
            issued = extensions.exchange(code, verifier, uri)
        case _:
            issued = None
    if issued is None:
        return error("invalid_grant", 400)
    return JsonResponse({"token": issued})


# Discovery fetches pages and feeds; together they end within this many seconds.
DEADLINE = 30.0
# A page links a handful of feeds; `match` takes at most this many of each kind.
MATCH_LIMIT = 50


@extension_api
@require_http_methods(["GET", "POST"])
def subscriptions(request: HttpRequest) -> JsonResponse:
    """GET lists the account's sources; POST subscribes to one, see _subscribe()."""

    if request.method == "POST":
        return _subscribe(request)
    return _listed(request)


def _listed(request: HttpRequest) -> JsonResponse:
    """The account's sources with the identifiers the extension matches pages against."""

    feeds = list(
        Feed.objects.filter(subscriptions__user=request.user).order_by(
            "-subscriptions__created_at", "-subscriptions__pk"
        )
    )
    aliases = _aliases([feed.pk for feed in feeds])
    listed = [_identifiers(feed, aliases.get(feed.pk, [])) for feed in feeds]
    return JsonResponse({"subscriptions": listed})


@extension_api
@require_POST
def match(request: HttpRequest) -> JsonResponse:
    """The sent feed URLs and channel ids that name a source the account follows, as sent.

    A feed URL matches a followed feed's URL or one of its aliases, in _feed_key() form.
    """

    match json_body(request):
        case {"feed_urls": list(urls), "channel_ids": list(ids)} if _strings(urls) and _strings(
            ids
        ):
            pass
        case _:
            return error("invalid_request", 400)

    followed = list(Feed.objects.filter(subscriptions__user=request.user))
    aliases = _aliases([feed.pk for feed in followed])
    keys = {_feed_key(url) for feed in followed for url in (feed.url, *aliases.get(feed.pk, []))}
    channels = {feed.channel_id for feed in followed} - {None}
    return JsonResponse(
        {
            "feed_urls": [url for url in urls if _feed_key(url) in keys],
            "channel_ids": [each for each in ids if each in channels],
        }
    )


@extension_api
@require_POST
def lookup(request: HttpRequest) -> JsonResponse:
    """What a page offers and where the account has its item. A page that cannot be read in
    time offers nothing."""

    match json_body(request):
        case {"url": str(url)}:
            pass
        case _:
            return error("invalid_request", 400)

    user = request.user
    assert isinstance(user, User)
    found, item = _within(_resolve, url) or ([], None)

    # A feed counts as followed under any URL that led to it, as on /add/.
    urls = [address for each in found for address in (each.feed.url, *each.aliases)]
    followed = set(
        Subscription.objects.filter(user=user, feed__url__in=urls).values_list(
            "feed__url", flat=True
        )
    )

    sources = [
        {
            "feed_url": each.feed.url,
            "kind": each.feed.kind,
            "title": each.feed.title,
            "icon_url": each.feed.icon_url,
            "picture_url": _picture(pictures.source_icons(each.feed)),
            "subscribed": not followed.isdisjoint((each.feed.url, *each.aliases)),
        }
        for each in found
    ]

    return JsonResponse({"sources": sources, "item": item and _page_item(user, item)})


def _page_item(user: User, item: Item) -> dict:
    """The page's item for `lookup`, with what the popup shows of it."""

    entry = item.entry
    return {
        "title": entry.title,
        "source": item.found.feed.title,
        "picture_url": _picture(pictures.item_candidates(entry, item.found.feed)),
        "published": entry.published_at.isoformat() if entry.published_at else None,
        "duration": entry.duration,
        "place": _place(user, item.found.feed.url, item.external_id),
    }


def _picture(candidates: list[str]) -> str | None:
    """The path of `picture` for the first of `candidates` that loads, or None without any."""

    return reverse("api-picture", args=[pictures.reference(candidates)]) if candidates else None


@extension_api
@require_GET
def picture(request: HttpRequest, reference: str) -> HttpResponse:
    """A picture that `lookup` names. Sikio fetches it, so the publisher never sees the browser."""

    signed = pictures.verify(reference)
    found = signed and pictures.fetch(signed[0])
    if not found:
        return error("not_found", 404)
    return HttpResponse(found.body, content_type=found.type)


def _subscribe(request: HttpRequest) -> JsonResponse:
    """Subscribes to the feed at the sent URL or one of its aliases, never another feed the
    page at that URL offers. A new subscription answers 201, one the account had 200."""

    match json_body(request):
        case {"feed_url": str(url)}:
            pass
        case _:
            return error("invalid_request", 400)

    user = request.user
    assert isinstance(user, User)
    found = _within(_offered, url)
    if found is None:
        return error("not_found", 404)

    try:
        subscription, created = library.subscribe(user, found)
    except library.PlatformOffError:
        return error("platform_off", 403)

    feed = subscription.feed
    identifiers = _identifiers(feed, _aliases([feed.pk]).get(feed.pk, []))
    return JsonResponse({"subscription": identifiers}, status=201 if created else 200)


@extension_api
@require_POST
def items(request: HttpRequest) -> JsonResponse:
    """Saves the page's episode or video to the inbox or the queue."""

    match json_body(request):
        case {"url": str(url), "at": "inbox" | "queue" as at}:
            pass
        case _:
            return error("invalid_request", 400)

    user = request.user
    assert isinstance(user, User)
    resolved = _within(_resolve, url)
    if resolved is None or resolved[1] is None:
        return error("not_found", 404)

    item = resolved[1]
    try:
        entry = library.save(user, item, at)
    except DiscoveryError:
        return error("not_found", 404)
    except library.PlatformOffError:
        return error("platform_off", 403)

    place = _place(user, item.found.feed.url, item.external_id)
    return JsonResponse({"item": {"title": entry.title, "place": place}}, status=201)


def _within[T](resolve: Callable[[str], T], url: str) -> T | None:
    """What `resolve` makes of `url` within DEADLINE, or None for a page it cannot read."""

    try:
        with http.deadline(DEADLINE):
            return resolve(url)
    except DiscoveryError, http.FetchError:
        return None


def _resolve(url: str) -> tuple[list[Found], Item | None]:
    """The feeds a page offers and its single item, from one fetch of the page."""

    found = discovery.discover(url)
    try:
        return found, discovery.item_in(url, found)
    except DiscoveryError:
        return found, None


def _offered(url: str) -> Found | None:
    wanted = http.normalize(url)
    for each in discovery.discover(wanted):
        if wanted in (http.normalize(each.feed.url), *each.aliases):
            return each
    return None


def _identifiers(feed: Feed, aliases: list[str]) -> dict[str, Any]:
    return {
        "feed_url": feed.url,
        "aliases": aliases,
        "kind": feed.kind,
        "title": feed.title,
        "page_url": feed.page_url,
        "channel_id": feed.channel_id,
    }


def _aliases(feed_ids: list[int]) -> dict[int, list[str]]:
    """The other URLs each feed was fetched at, by feed id."""

    found: dict[int, list[str]] = {}
    rows = FeedAlias.objects.filter(feed_id__in=feed_ids).order_by("url")
    for feed_id, url in rows.values_list("feed_id", "url"):
        found.setdefault(feed_id, []).append(url)
    return found


def _strings(values: list) -> bool:
    return len(values) <= MATCH_LIMIT and all(isinstance(each, str) for each in values)


def _feed_key(url: str) -> str:
    """A feed URL without what pages write differently: the scheme, the host's case, a default
    port, a trailing slash, an empty query and a fragment."""

    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return url

    host = (parts.hostname or "").lower()
    if port is not None and port != http.default_port(parts.scheme.lower()):
        host = f"{host}:{port}"

    query = f"?{parts.query}" if parts.query else ""
    return f"{host}{parts.path.rstrip('/')}{query}"


def _place(user: User, feed_url: str, external_id: str) -> str | None:
    """The list that holds the account's entry: queue, inbox, heard or all; None without it."""

    entry = (
        library.visible(user)
        .filter(feed__url=feed_url, external_id=external_id)
        .values("state_status", "state_queue_rank")
        .first()
    )
    if entry is None:
        return None
    if entry["state_queue_rank"] is not None:
        return "queue"

    match entry["state_status"]:
        case PlaybackStatus.NEW:
            return "inbox"
        case PlaybackStatus.HEARD:
            return "heard"

    return "all"
