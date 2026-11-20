# SPDX-License-Identifier: AGPL-3.0-or-later
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from typing import cast

from asgiref.sync import sync_to_async
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles.views import serve
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseBase,
    HttpResponseNotAllowed,
    HttpResponseRedirect,
    QueryDict,
    StreamingHttpResponse,
)
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
from django_htmx.middleware import HtmxDetails

from sikio import library as library_queries
from sikio import detail, paths, pictures, playback, rows, sidebar
from sikio.library import Filters
from sikio.models import Entry, PlaybackStatus, SubscriptionsShown, User


def favicon(request: HttpRequest) -> HttpResponseRedirect:
    """Safari asks for /favicon.ico whatever the page links; send it to the hashed file.

    Temporary, not permanent: the hashed name changes with the icon. Resolved per request,
    since the manifest storage needs its manifest to name the file.
    """
    return HttpResponseRedirect(static("images/favicon.ico"))


async def serve_static(request: HttpRequest, path: str) -> HttpResponseBase:
    """staticfiles' serve() for DEBUG, with a body Django's ASGI handler streams without a warning.

    serve() answers with a FileResponse over a synchronous file iterator, and the handler warns
    about every such response. granian serves STATIC_ROOT outside DEBUG.
    """
    response = await sync_to_async(serve)(request, path)
    if isinstance(response, StreamingHttpResponse):
        content = response.streaming_content
        if isinstance(content, Iterable):
            response.streaming_content = _read(iter(content))
    return response


async def _read(chunks: Iterator[bytes]) -> AsyncIterator[bytes]:
    # Each read runs in a thread; the file object stays on the response, which closes it.
    while (chunk := await sync_to_async(next)(chunks, None)) is not None:
        yield chunk


@login_required
def picture(request: HttpRequest, reference: str) -> HttpResponse:
    """The first picture of a signed reference that loads, else a redirect to its fallback."""
    signed = pictures.verify(reference)
    if not signed:
        raise Http404
    urls, fallback = signed
    found = pictures.fetch(urls)
    if not found:
        return HttpResponseRedirect(static(fallback))
    # The body stays under pictures.MAX_BYTES, so no streaming response is needed.
    response = HttpResponse(found.body, content_type=found.type)
    # The picture behind a signed reference does not change after the first fetch.
    patch_cache_control(response, private=True, max_age=pictures.BROWSER_MAX_AGE)
    return response


# htmx names a request's target by its tag and id.
DETAIL_TARGET = "#item-detail"


def _start(user: User) -> dict[str, str]:
    """The filters of the account's start page, which `/` shows."""
    # The foreign key's value, without fetching the tag.
    if tag := User._meta.get_field("start_tag").value_from_object(user):
        return {"tag": str(tag), "status": "inbox"}
    return {"status": user.start_view}


def _place(
    user: User,
    query: Mapping[str, str],
    zone: str,
    *,
    status: str | None,
    feed: int | None,
    tag: int | None,
) -> tuple[Filters, str]:
    """The filters and title of a library list, from its URL's arguments and query.

    Raises Http404 for a feed or tag out of the account's reach.
    """
    if status is None and feed is None and tag is None:
        params = _start(user)
    else:
        # Within a feed or tag, no list segment means its unfinished items.
        params = {"status": "inbox" if status is None else status}
        params |= {"feed": str(feed or ""), "tag": str(tag or "")}
    params |= {key: query.get(key, "") for key in ("q", "day")}
    filters = Filters.read(params, zone)
    if filters.feed is None and filters.tag is None:
        return filters, sidebar.list_title(filters)
    if (title := library_queries.place_name(user, filters)) is None:
        raise Http404
    return filters, title


class HtmxHttpRequest(HttpRequest):
    """A request through HtmxMiddleware, as django-htmx documents for type checkers."""

    htmx: HtmxDetails


@require_http_methods(["GET", "HEAD", "POST"])
@login_required
def library(
    request: HtmxHttpRequest,
    status: str | None = None,
    feed: int | None = None,
    tag: int | None = None,
    item: int | None = None,
) -> HttpResponse:
    """A list of the account's library, within a feed or tag or not.

    A POST to an item's URL runs an action on it; see `_act()`.
    """
    user = cast(User, request.user)
    zone = request.COOKIES.get("tz", "")
    filters, title = _place(user, request.GET, zone, status=status, feed=feed, tag=tag)
    if request.method == "POST":
        if item is None:
            return HttpResponseNotAllowed(["GET", "HEAD"])
        if request.POST.get("action") == "move":
            return _move(request, user, item)
        return _act(request, user, filters, title, item)
    context = {"filters": filters, "title": title, "sortable": rows.sortable(filters)}
    if "after" in request.GET or "before" in request.GET:
        # A sentinel loads the batch past one end of the list; an unknown cursor ends it.
        after, before = request.GET.get("after"), request.GET.get("before")
        window = rows.batch(user, filters, after=after, before=before)
        context |= {"window": window, "rows": rows.rows(window, filters, name=title, selected=item)}
        return render(request, "library.html#rows", context)
    selected = None
    if item is not None and (selected := library_queries.entry(user, item)) is None:
        raise Http404
    context |= {
        "detail": selected and detail.read(selected, filters),
        "list_url": paths.library_path(filters, name=title),
        "item_url": paths.library_path(filters, name=title, item=selected),
    }
    if (request.htmx.target or "").endswith(DETAIL_TARGET):
        # A row loads its detail beside the list, which stays as it is.
        response = render(request, "item_detail.html", context)
        patch_vary_headers(response, ("HX-Target",))
        return response
    window = rows.around(user, filters, selected) if selected else rows.first(user, filters)
    context |= {
        "window": window,
        "rows": rows.rows(window, filters, name=title, selected=item),
        "empty": None if window.entries else rows.nothing(filters),
        "total": library_queries.count(user, filters),
        "sidebar": sidebar.sidebar(user, filters),
    }
    response = render(request, "library.html", context)
    patch_vary_headers(response, ("HX-Target",))
    return response


# The actions on an item: each runs a playback function on the account, the id and the form.
ACTIONS: dict[str, Callable[[User, int, QueryDict], object]] = {
    "queue": lambda user, pk, form: playback.enqueue(user, pk, "last"),
    "dequeue": lambda user, pk, form: playback.dequeue(user, pk),
    "mark": lambda user, pk, form: playback.mark(user, pk, str(form["status"])),
    "star": lambda user, pk, form: playback.favourite(
        user, pk, starred=form.get("starred") == "true"
    ),
    "remove": lambda user, pk, form: playback.remove_entry(user, pk),
}
MARKS = (PlaybackStatus.NEW, PlaybackStatus.HEARD, PlaybackStatus.ARCHIVED)


def _move(request: HttpRequest, user: User, pk: int) -> HttpResponse:
    """Moves a queued item to a 0-based index; the page has moved its row already."""
    index = request.POST.get("index", "")
    if not (index.isascii() and index.isdigit()):
        return HttpResponseBadRequest()
    try:
        playback.move(user, pk, int(index))
    except Entry.DoesNotExist:
        raise Http404 from None
    except playback.NotQueuedError:
        return HttpResponse(status=409)
    return HttpResponse(status=204)


def _act(
    request: HtmxHttpRequest, user: User, filters: Filters, title: str, pk: int
) -> HttpResponse:
    """Runs the posted action on an item, then answers with the detail the list shows next.

    An item that leaves the list gives way to its neighbour. Without htmx the answer
    redirects to the list.
    """
    action = request.POST.get("action", "")
    if action not in ACTIONS or (action == "mark" and request.POST.get("status") not in MARKS):
        return HttpResponseBadRequest()
    list_url = paths.library_path(filters, name=title)
    context = {
        "filters": filters,
        "title": title,
        "list_url": list_url,
        "sortable": rows.sortable(filters),
    }
    # The neighbour is found by the item's place in the list before the action.
    before = library_queries.entry(user, pk) if request.htmx else None
    try:
        ACTIONS[action](user, pk, request.POST)
    except Entry.DoesNotExist:
        return render(request, "item_action.html", context | {"missing": True}, status=404)
    if not request.htmx:
        return HttpResponseRedirect(list_url, status=303)
    after = library_queries.filtered(user, filters).filter(pk=pk).first()
    shown = after or (before and rows.neighbour(user, filters, before))
    item_url = paths.library_path(filters, name=title, item=shown)
    context |= {
        "gone": None if after else rows.row_id(pk),
        "row": after and rows.rows(rows.Window([after]), filters, name=title, selected=pk)[-1],
        "detail": shown and detail.read(shown, filters),
        "item_url": item_url,
        "total": library_queries.count(user, filters),
        "sidebar": sidebar.sidebar(user, filters),
    }
    response = render(request, "item_action.html", context)
    if after is None:
        response["HX-Push-Url"] = item_url
    return response


@require_POST
@login_required
def subscriptions_shown(request: HttpRequest) -> HttpResponseRedirect:
    """Saves which subscriptions the sidebar lists, then returns to the page."""
    user = cast(User, request.user)
    shown = request.POST.get("shown", "")
    if shown in SubscriptionsShown.values:
        user.subscriptions_shown = shown
        user.save(update_fields=["subscriptions_shown"])
    target = request.POST.get("next", "")
    safe = url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )
    return HttpResponseRedirect(target if safe else reverse("library:start"))
