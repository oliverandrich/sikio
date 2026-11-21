# SPDX-License-Identifier: AGPL-3.0-or-later
"""Server-sent events to an account's open pages, through django-pg-sse.

Each member page reads the topic `user:<pk>` in `#live`, beside the dock; events.can_subscribe()
opens it to that account alone. Every event goes out after the transaction commits.
"""

from datetime import UTC, datetime, timedelta

from django_pg_sse import broadcast_json

from sikio.models import PlaybackState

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
