# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-sent events to an account's open pages, through django-pg-sse.

Each member page reads the topic `user:<pk>` in `#live`, beside the dock; events.can_subscribe()
opens it to that account alone. Every event goes out after the transaction commits.
"""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from django.core.handlers.asgi import ASGIRequest
from django.db import transaction
from django.http import HttpRequest, HttpResponseBase
from django.template.loader import render_to_string
from django_pg_sse import broadcast, broadcast_json, stream_position

from sikio import library, rows, sidebar
from sikio.models import PlaybackState, User

if TYPE_CHECKING:
    from sikio.views import HtmxHttpRequest

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# The tab whose request runs now, from its X-Tab header; see TabMiddleware.
_tab: ContextVar[str | None] = ContextVar("tab", default=None)

# The stream position of the page load that runs now; see PositionMiddleware.
_position: ContextVar[int | None] = ContextVar("position", default=None)


class TabMiddleware:
    """Names the requesting tab for the events the request causes.

    assets/js/live.mjs sends X-Tab on requests whose answer updates the page itself. That tab
    then ignores the `library-changed` they cause, so its reload cannot race the answer.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        token = _tab.set(request.headers.get("X-Tab") or None)
        try:
            return self.get_response(request)
        finally:
            _tab.reset(token)


class PositionMiddleware:
    """Reads the stream position of a page load before the view's queries.

    `#live`'s first connect replays the events after it. Read at render, as sse_attrs would,
    it misses an event that commits while the view runs.
    base.html renders `#live` only with a position, so this decides which pages open a stream.
    The stream view refuses WSGI, and htmx would swap its error page into the page.
    An htmx swap leaves `#live` alone, so its requests read no position.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HtmxHttpRequest) -> HttpResponseBase:
        loads_page = (
            isinstance(request, ASGIRequest)
            and not request.htmx
            and "text/html" in request.headers.get("Accept", "")
            and request.user.is_authenticated
        )
        token = _position.set(stream_position() if loads_page else None)
        try:
            return self.get_response(request)
        finally:
            _position.reset(token)


def position() -> int | None:
    """The stream position PositionMiddleware read for the page load that runs now."""

    return _position.get()


def topic(user_id: int) -> str:
    return f"user:{user_id}"


def stamp(moment: datetime) -> int:
    """Microseconds since the epoch, an integer JSON and JavaScript compare exactly."""

    return (moment - EPOCH) // timedelta(microseconds=1)


def playback(state: PlaybackState) -> None:
    """Tells the account's docks that a session started on the entry, or that a mark ended it.

    assets/js/player.mjs decides by the session and the time of the change; see `follow()`.
    A replay sends only the newest state of each entry.
    """

    broadcast_json(
        topic(state.user_id),
        {
            "entry": state.entry_id,
            "session": state.session_id,
            "status": state.status,
            "updated": stamp(state.updated_at),
        },
        event="playback",
        latest=f"playback:{state.entry_id}",
    )


def progressed(user: User, shown: rows.Shown) -> None:
    """Sends the entry's progress bar and time left to the account's pages, out of band.

    The row's text follows the language of the request that changed it. A replay sends only
    the newest progress of each entry.
    """

    def send() -> None:
        html = render_to_string("_live_progress.html", {"row": shown})
        broadcast(topic(user.pk), html, latest=f"progress:{shown.entry.pk}")

    # Rendering waits for the commit, so the state's row lock ends first.
    transaction.on_commit(send, robust=True)


def counts(user: User) -> None:
    """Sends every count of the sidebar to the account's pages, out of band."""

    def send() -> None:
        places = sidebar.counts(user, library.tally(user))
        html = render_to_string("_live_counts.html", {"counts": places})
        broadcast(topic(user.pk), html, latest="counts")

    transaction.on_commit(send, robust=True)


def changed(user_ids: list[int]) -> None:
    """Tells the accounts' pages that their lists changed, and sends their counts.

    assets/js/live.mjs loads a library page again on the event `library-changed`, unless the
    event names its own tab. One transaction tells each account once, however many receivers
    call this. A replay sends only the newest event.
    """

    pending = _pending()
    pending.users.update(user_ids)
    # Read now: the send may run after the request, as in tests.
    pending.tab = _tab.get()
    # Each call registers the send, so a rolled-back savepoint cannot drop it; the first send
    # after the commit takes every account, and the others find none. The send holds the
    # object itself: after the commit, the transaction's block is gone.

    def send() -> None:
        _send_changed(pending)

    transaction.on_commit(send, robust=True)


@dataclass
class _Pending:
    """The accounts to tell after a transaction, and the tab whose request changed them."""

    block: object
    users: set[int] = field(default_factory=set)
    tab: str | None = None


def _pending() -> _Pending:
    """The pending accounts of the current transaction, kept with its outermost atomic block.

    Outside a transaction the send follows at once, so the block is None.
    """

    connection = transaction.get_connection()
    block = connection.atomic_blocks[0] if connection.in_atomic_block else None
    pending = getattr(connection, "_live_changed", None)
    if pending is None or pending.block is not block:
        # A new transaction; a rolled-back one may have left its accounts behind.
        pending = _Pending(block)
        connection._live_changed = pending
    return pending


def _send_changed(pending: _Pending) -> None:
    users = list(pending.users)
    pending.users.clear()
    for user_id in users:
        broadcast_json(
            topic(user_id), {"tab": pending.tab}, event="library-changed", latest="library"
        )
        counts(User(pk=user_id))
