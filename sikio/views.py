# SPDX-License-Identifier: AGPL-3.0-or-later
from collections.abc import AsyncIterator, Iterable, Iterator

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
from django.templatetags.static import static
from django.utils.cache import patch_cache_control

from sikio import pictures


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
