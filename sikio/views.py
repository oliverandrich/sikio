# SPDX-License-Identifier: AGPL-3.0-or-later
from collections.abc import AsyncIterator, Iterable, Iterator
from typing import cast

from asgiref.sync import sync_to_async
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles.views import serve
from django.http import (
    Http404,
    HttpRequest,
    HttpResponse,
    HttpResponseBase,
    HttpResponseRedirect,
    StreamingHttpResponse,
)
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from sikio import library as library_queries
from sikio import detail, paths, pictures, rows, sidebar
from sikio.library import Filters
from sikio.models import SubscriptionsShown, User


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


@login_required
def library(
    request: HttpRequest,
    status: str | None = None,
    feed: int | None = None,
    tag: int | None = None,
    item: int | None = None,
) -> HttpResponse:
    """A list of the account's library, within a feed or tag or not."""
    user = cast(User, request.user)
    if status is None and feed is None and tag is None:
        params = _start(user)
    else:
        # Within a feed or tag, no list segment means its unfinished items.
        params = {"status": "inbox" if status is None else status}
        params |= {"feed": str(feed or ""), "tag": str(tag or "")}
    params |= {key: request.GET.get(key, "") for key in ("q", "day")}
    filters = Filters.read(params, request.COOKIES.get("tz", ""))
    if filters.feed is None and filters.tag is None:
        title = sidebar.list_title(filters)
    elif (title := library_queries.place_name(user, filters)) is None:
        raise Http404
    context = {"filters": filters, "title": title}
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
    }
    if request.headers.get("HX-Target", "").endswith(DETAIL_TARGET):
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
