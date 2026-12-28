# SPDX-License-Identifier: AGPL-3.0-or-later
"""Liveness and readiness endpoints, answered before host validation, sessions and CSRF.

A container health check reaches the server on the loopback, whose address is not in
ALLOWED_HOSTS. The paths are fixed and carry no data, so skipping the host check is safe.
"""

from collections.abc import Callable

from django.core.cache import cache
from django.db import connection
from django.http import HttpRequest, JsonResponse
from django.utils.cache import patch_cache_control
from django.utils.deprecation import MiddlewareMixin

CACHE_KEY = "health:ready"


def live() -> JsonResponse:
    return _no_store(JsonResponse({"status": "ok"}))


def ready() -> JsonResponse:
    checks = {"database": _check(_database), "cache": _check(_cache)}
    healthy = all(result == "ok" for result in checks.values())
    response = JsonResponse(
        {"status": "ok" if healthy else "error", "checks": checks},
        status=200 if healthy else 503,
    )
    return _no_store(response)


def _database() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")


def _cache() -> None:
    # A read reaches the cache backend without a write on every probe.
    cache.get(CACHE_KEY)


def _check(probe: Callable[[], None]) -> str:
    try:
        probe()
    except Exception:  # noqa: BLE001 - any failure means not ready
        return "error"
    return "ok"


def _no_store(response: JsonResponse) -> JsonResponse:
    patch_cache_control(response, no_store=True)
    return response


ENDPOINTS = {"/health": live, "/health/ready": ready}


class HealthMiddleware(MiddlewareMixin):
    """Answers the health paths. MIDDLEWARE lists it before every other middleware."""

    def process_request(self, request: HttpRequest) -> JsonResponse | None:
        endpoint = ENDPOINTS.get(request.path_info)
        if endpoint is None or request.method not in ("GET", "HEAD"):
            return None

        return endpoint()
