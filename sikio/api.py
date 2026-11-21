# SPDX-License-Identifier: AGPL-3.0-or-later
"""The browser extension's API under `/api/v1/`, with the contract of sikio-extension.

Requests carry a bearer token (RFC 6750) instead of a session, so the views are exempt from
CSRF: a browser attaches no bearer token on its own. Errors are JSON objects with `error`.
"""

import re
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from ithibati.payload import json_body
from sikio import extensions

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
