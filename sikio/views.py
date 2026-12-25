# SPDX-License-Identifier: AGPL-3.0-or-later
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Mapping
from dataclasses import replace
from datetime import date
from typing import Any, cast

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles.views import serve
from django.db import connection
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseBase,
    HttpResponseRedirect,
    QueryDict,
    StreamingHttpResponse,
)
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers
from django_browser_reload.views import events as browser_reload_events
from django_htmx.http import HttpResponseLocation
from django_htmx.middleware import HtmxDetails

import sikio
from sikio import library as library_queries
from sikio import detail, dialogs, head, paths, pictures, playback, rows, sidebar
from sikio.library import Filters
from sikio.models import Entry, PlaybackStatus, SubscriptionsShown, User, concrete_field


def reload_events(request: HttpRequest) -> HttpResponseBase:
    """django-browser-reload's stream, without the connection the middleware's queries took.

    Under ASGI a request keeps its connection until the response ends, and this one ends with
    its page. Ten open pages would otherwise use up the pool. close() returns it to the pool.
    """

    connection.close()
    return browser_reload_events(request)


def about(request: HttpRequest) -> HttpResponse:
    """Names the running version and its license, and links its source; see about.html."""

    context = {"version": sikio.__version__, "source_url": settings.SOURCE_URL}
    return render(request, "about.html", context)


def favicon(request: HttpRequest) -> HttpResponseRedirect:
    """Safari asks for /favicon.ico whatever the page links; send it to the hashed file.

    Temporary, not permanent: the hashed name changes with the icon. Resolved per request,
    since the manifest storage needs its manifest to name the file.
    """

    return HttpResponseRedirect(static("images/favicon.ico"))


async def serve_static(request: HttpRequest, path: str) -> HttpResponseBase:
    """staticfiles' serve() for DEBUG, with a body Django's ASGI handler streams without a warning.

    serve() answers with a FileResponse over a synchronous file iterator, and the handler warns
    about every such response. asgi.py serves STATIC_ROOT outside DEBUG.
    """

    response = await sync_to_async(serve)(request, path)

    # serve() sends Last-Modified without Cache-Control, so a browser may reuse a file
    # heuristically, such as tailwind.css after a rebuild. A 304 keeps revalidation cheap.
    # mise run runserver passes --nostatic, so runserver leaves /static/ to this view.
    patch_cache_control(response, no_cache=True)

    if isinstance(response, StreamingHttpResponse):
        content = response.streaming_content
        if isinstance(content, Iterable):
            response.streaming_content = _read(iter(content))

    return response


async def _read(chunks: Iterator[bytes]) -> AsyncIterator[bytes]:
    # Each read runs in a thread; the file object stays on the response, which closes it.
    while (chunk := await sync_to_async(_next)(chunks)) is not None:
        yield chunk


def _next(chunks: Iterator[bytes]) -> bytes | None:
    return next(chunks, None)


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
LIST_TARGET = "#list-scroll"
CALENDAR_TARGET = "#history-calendar"


def _start(user: User) -> dict[str, str]:
    """The filters of the account's start page, which `/` shows."""

    # The foreign key's value, without fetching the tag.
    if tag := concrete_field(User, "start_tag").value_from_object(user):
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
) -> tuple[Filters, library_queries.Place]:
    """The filters and place of a library list, from its URL's arguments and query.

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
        return filters, library_queries.Place(sidebar.list_title(filters))
    if (place := library_queries.place(user, filters)) is None:
        raise Http404
    return filters, place


class HtmxHttpRequest(HttpRequest):
    """A request through HtmxMiddleware, as django-htmx documents for type checkers."""

    htmx: HtmxDetails


@require_http_methods(["GET", "HEAD", "POST"])
@login_required
# The same URL answers with a page or a part of it, by the htmx target.
@vary_on_headers("HX-Target")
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
    filters, place = _place(user, request.GET, zone, status=status, feed=feed, tag=tag)
    title = place.title
    context: dict[str, Any] = {
        "filters": filters,
        "title": title,
        "sortable": rows.sortable(filters),
    }

    code = 200
    shown, bound = None, {}
    if request.method == "POST":
        if item is not None and request.POST.get("action") == "move":
            return _move(request, user, item)
        if item is not None:
            return _act(request, user, filters, title, item)
        if (shown := dialogs.offered(place, filters, request.POST.get("action", ""))) is None:
            return HttpResponseBadRequest()

        bound = _bind(request, shown, user, place, request.POST)
        if (target := shown.run(user, filters, place, bound)) is not None:
            return load_page(request, target)

        # The form is invalid; the dialog shows again with its errors.
        code = 422
    elif name := request.GET.get("dialog"):
        if (shown := dialogs.offered(place, filters, name)) is None:
            raise Http404
        bound = _bind(request, shown, user, place, None)

    if shown:
        context |= bound | shown.show(user, filters, bound)
        context |= {"dialog": shown, "form_url": paths.library_path(filters, name=title)}
        if request.htmx:
            return render(request, shown.template, context, status=code)

    if "after" in request.GET or "before" in request.GET:
        # A sentinel loads the batch past one end of the list; an unknown cursor ends it.
        after, before = request.GET.get("after"), request.GET.get("before")
        window = rows.batch(user, filters, after=after, before=before)
        context |= {"window": window, "rows": rows.rows(window, filters, name=title, selected=item)}
        return render(request, "library.html#rows", context)

    selected, left = None, False
    if item is not None and (selected := library_queries.entry(user, item)) is None:
        # assets/js/live.mjs loads the page again after a change elsewhere; an item that left
        # the library gives way to its list, at the list's address.
        if not request.headers.get("X-Live-Reload"):
            raise Http404
        item, left = None, True

    if selected and request.GET.get("part") == "reading":
        # The detail came without a chapters file or description; this request waits for it.
        reading = {"detail": detail.read(selected, filters, fetch=True)}
        return render(request, "_detail.html#reading", context | reading)

    target = request.htmx.target or ""
    links = {
        "list_url": paths.library_path(filters, name=title),
        "item_url": paths.library_path(filters, name=title, item=selected),
    }
    if target.endswith(DETAIL_TARGET):
        # A row loads its detail beside the list, which stays as it is.
        shown = {"detail": selected and detail.read(selected, filters)}
        return render(request, "item_detail.html", context | links | shown)

    if filters.status == "heard":
        today = timezone.localdate(timezone.now(), filters.zone)
        month = _month(request.GET.get("month", ""))
        calendar = head.calendar(user, filters, name=title, shown=month, today=today)
        context |= {"month": calendar, "calendar_open": bool(month or filters.day)}
        if target.endswith(CALENDAR_TARGET):
            return render(request, "_calendar.html", context)

    window = rows.around(user, filters, selected) if selected else rows.first(user, filters)
    context |= {
        "window": window,
        "rows": rows.rows(window, filters, name=title, selected=item),
        "empty": None if window.entries else rows.nothing(filters),
    }

    if target.endswith(LIST_TARGET):
        # The search field reads the list as one types, beside the shown item.
        context["total"] = library_queries.count(user, filters)
        return render(request, "list_scroll.html", context)

    counts = library_queries.tally(user)
    total = _total(user, filters, counts)
    context |= links | {
        "detail": selected and detail.read(selected, filters),
        # The field sends `q`; hidden fields keep the day and the calendar's month.
        "search_url": paths.library_path(
            replace(filters, q="", day=None), name=title, item=selected
        ),
        "segments": head.segments(user, filters, place),
        # A dialog that acts on items is left out of an empty list's head.
        "offered": [d for d in dialogs.in_head(place, filters) if total or not d.needs_items],
        "website": place.feed and place.feed.page_url,
        "total": total,
        "sidebar": sidebar.sidebar(user, filters, counts),
    }

    response = render(request, "library.html", context, status=code)
    if left:
        response["HX-Replace-Url"] = links["list_url"]

    return response


def _bind(
    request: HttpRequest,
    dialog: dialogs.Dialog,
    user: User,
    place: library_queries.Place,
    data: QueryDict | None,
) -> dict[str, Any]:
    """The dialog's bound objects and `playing`, the entry in this tab's player, which Archive
    all spares; see assets/js/player.mjs."""

    playing = request.headers.get("X-Playing-Entry", "")
    entry = int(playing) if playing.isascii() and playing.isdigit() else None
    return dialog.bind(user, place, data) | {"playing": entry}


def _total(user: User, filters: Filters, counts: library_queries.Tally) -> int:
    """How many entries the list holds; the sidebar's tally knows an unfinished list's count."""

    if filters.status in library_queries.COUNTED and not (filters.q or filters.day):
        return counts.total(filters)
    return library_queries.count(user, filters)


def _month(value: str) -> date | None:
    """The first day of a month written as YYYY-MM, or None."""

    return library_queries.parse_day(f"{value}-01") if len(value) == 7 else None


def load_page(request: HtmxHttpRequest, path: str) -> HttpResponse:
    """Loads the page at `path` after a form; without htmx, a redirect to it."""

    if not request.htmx:
        return HttpResponseRedirect(path, status=303)

    # The boosted swap keeps the player and #live beside #page-content. Without a target, htmx
    # would replace the body.
    return HttpResponseLocation(
        path, target="#page-content", select="#page-content", swap="outerHTML"
    )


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
    context: dict[str, Any] = {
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
    counts = library_queries.tally(user)
    item_url = paths.library_path(filters, name=title, item=shown)
    context |= {
        "gone": None if after else rows.row_id(pk),
        "row": after and rows.rows(rows.Window([after]), filters, name=title, selected=pk)[-1],
        "detail": shown and detail.read(shown, filters),
        "item_url": item_url,
        "total": _total(user, filters, counts),
        "sidebar": sidebar.sidebar(user, filters, counts),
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


@login_required
def places(request: HttpRequest) -> HttpResponse:
    """The library's lists, tags and subscriptions as a page, the home of phones without sidebar.

    The sidebar context processor supplies them, so the page holds no query of its own.
    """

    search_url = paths.library_path(library_queries.Filters())
    return render(request, "places.html", {"places": True, "search_url": search_url})
