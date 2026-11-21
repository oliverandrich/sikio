# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-sent events to an account's open pages, through django-pg-sse.

Each member page reads the topic `user:<pk>` in `#live`, beside the dock; events.can_subscribe()
opens it to that account alone. Every event goes out after the transaction commits.
"""

from datetime import UTC, datetime, timedelta

from django.db import transaction
from django.template.loader import render_to_string
from django_pg_sse import broadcast, broadcast_json

from sikio import library, rows, sidebar
from sikio.models import PlaybackState, User

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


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
