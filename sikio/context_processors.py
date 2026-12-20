# SPDX-License-Identifier: AGPL-3.0-or-later
"""Values every template may need, whichever view renders it."""

from django.conf import settings
from django.http import HttpRequest
from django.utils.functional import SimpleLazyObject

from sikio import live


def source(request: HttpRequest) -> dict[str, str]:
    """The address of the source code, which every page offers under the AGPL."""
    return {"source_url": settings.SOURCE_URL}


def live_since(request: HttpRequest) -> dict[str, int | None]:
    """The stream position of a page load, from live.PositionMiddleware.

    base.html opens #live with it; without one, the page opens no stream.
    """
    return {"live_since": live.position()}


def sidebar(request: HttpRequest) -> dict[str, object]:
    """The sidebar of member.html, counted only when a page renders it.

    Library views pass their own, which marks their list. Elsewhere no link is the page's place.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}

    def build() -> dict:
        from sikio import library
        from sikio import sidebar as places

        return places.sidebar(user, None, library.tally(user))

    return {"sidebar": SimpleLazyObject(build)}
