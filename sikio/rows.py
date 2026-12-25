# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rows of a library list: batches, a window around a deep link, and date headings.

A page loads a batch at a time. Sentinels at both ends load the next batch when they scroll
into view. `library.entries()` pages by sort key and id, so the batches neither overlap nor
leave gaps when entries arrive meanwhile.
"""

import copy
import math
from dataclasses import dataclass
from datetime import datetime

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from sikio import date_groups, library, paths, pictures
from sikio.library import Filters
from sikio.models import Entry, FeedKind, PlaybackState, PlaybackStatus, User

# One batch fills the tallest screen, so the sentinel below loads the next before the end.
BATCH = 25


@dataclass(frozen=True)
class Window:
    """Consecutive entries of a list."""

    entries: list[Entry]
    # The entry right above the first, which continues its date group; None at the top.
    above: Entry | None = None
    # Whether unloaded entries lie above the first or below the last.
    earlier: bool = False
    later: bool = False


def first(user: User, filters: Filters) -> Window:
    """The first batch of a list."""

    entries = library.entries(user, filters, limit=BATCH + 1)
    return Window(entries[:BATCH], later=len(entries) > BATCH)


def following(user: User, filters: Filters, cursor: Entry) -> Window:
    """The batch below `cursor`, the last entry a page shows."""

    entries = library.entries(user, filters, after=cursor, limit=BATCH + 1)
    return Window(entries[:BATCH], above=cursor, later=len(entries) > BATCH)


def preceding(user: User, filters: Filters, cursor: Entry) -> Window:
    """The batch above `cursor`, the first entry a page shows."""

    above, entries = _above(user, filters, cursor, BATCH)
    return Window(entries, above=above, earlier=above is not None)


def around(user: User, filters: Filters, item: Entry) -> Window:
    """A window that holds `item`: a batch above it, and a batch from it on.

    The queue loads every entry above instead, since a move takes the index in the queue.
    An item the list does not hold opens the first batch.
    """

    if not library.filtered(user, filters).filter(pk=item.pk).exists():
        return first(user, filters)

    limit = None if filters.order == "queue" else BATCH
    above, entries = _above(user, filters, item, limit)
    cursor = entries[-1] if entries else above
    below = library.entries(user, filters, after=cursor, limit=BATCH + 1)
    return Window(
        entries + below[:BATCH],
        above=above,
        earlier=above is not None,
        later=len(below) > BATCH,
    )


def batch(user: User, filters: Filters, *, after: str | None, before: str | None) -> Window:
    """The batch below `after` or above `before`, entry ids a page shows.

    An entry the account cannot see ends the list, so the sentinel goes.
    """

    if after is not None and (cursor := library.entry(user, after)):
        return following(user, filters, cursor)
    if before is not None and (cursor := library.entry(user, before)):
        return preceding(user, filters, cursor)
    return Window([])


def _above(
    user: User, filters: Filters, cursor: Entry, limit: int | None
) -> tuple[Entry | None, list[Entry]]:
    """Up to `limit` entries right above `cursor`, and the one above those, if any.

    Without a limit the entries start the list.
    """

    entries = library.entries(user, filters, before=cursor, limit=limit and limit + 1)
    if limit is not None and len(entries) > limit:
        return entries[0], entries[1:]
    return None, entries


@dataclass(frozen=True)
class Heading:
    """The heading of a date group."""

    key: str
    label: str

    @property
    def id(self) -> str:
        return f"group-{self.key}"


def row_id(pk: int) -> str:
    """The HTML id of an entry's row."""

    return f"entries-{pk}"


def clock(seconds: int) -> str:
    """`m:ss`, or `h:mm:ss` from one hour."""

    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def length(entry: Entry) -> int | None:
    """The length of a listed entry; see `known_length()`."""

    return known_length(entry.state_duration, entry.duration)


def known_length(measured: float | None, declared: int | None) -> int | None:
    """The duration the player measured, else the feed's; YouTube feeds give none."""

    return int(measured) if measured else declared


@dataclass(frozen=True)
class Shown:
    """What a row and the detail show of an entry from `library.visible()`."""

    entry: Entry
    # The publication day in the reader's zone; empty without one.
    date: str

    @property
    def status(self) -> str:
        return self.entry.state_status

    @property
    def status_label(self) -> str:
        return str(PlaybackStatus(self.status).label)

    @property
    def length(self) -> int | None:
        return length(self.entry)

    @property
    def runtime(self) -> str | None:
        return clock(self.length) if self.length else None

    @property
    def time_left(self) -> str:
        """The minutes left, at least 1; without a length, or past it, the status."""

        position = self.entry.state_position or 0
        if not self.length or position >= self.length:
            return self.status_label
        minutes = max(1, math.ceil((self.length - position) / 60))
        return _("%(minutes)d min left") % {"minutes": minutes}

    @property
    def percent(self) -> int | None:
        if self.status != PlaybackStatus.IN_PROGRESS or not self.length:
            return None
        return min(round((self.entry.state_position or 0) / self.length * 100), 100)

    @property
    def medium(self) -> str:
        return str(FeedKind(self.entry.feed.kind).label)


def from_state(state: PlaybackState) -> Shown:
    """What a row shows of a state the caller holds, without a query through `visible()`.

    The state needs its entry loaded; a copy of it carries the state's values.
    """

    entry = copy.copy(state.entry)
    entry.state_status, entry.state_position = state.status, state.position
    entry.state_duration = state.duration
    return Shown(entry, date="")


@dataclass(frozen=True)
class Item(Shown):
    """A row for one entry, with what it shows."""

    url: str
    selected: bool
    picture: str

    @property
    def id(self) -> str:
        return row_id(self.entry.pk)


def rows(
    window: Window, filters: Filters, *, name: str = "", selected: int | None = None
) -> list[Heading | Item]:
    """The window's entries as rows, with a heading where the date group changes.

    The queue sorts by rank and a day of the history is one group, so neither has headings.
    A group that began above the window keeps its heading there. `name` is the title of the
    filters' feed or tag, for the rows' URLs.
    """

    now = timezone.now()

    # Rows of one feed without their own image share the feed icon's reference.
    signed: dict[tuple[str, ...], str] = {}

    headed = filters.order != "queue" and filters.day is None
    shown = window.above and _group(window.above, filters, now)[0]
    built: list[Heading | Item] = []
    for entry in window.entries:
        if headed:
            key, label = _group(entry, filters, now)
            if key != shown:
                built.append(Heading(key, label))
                shown = key

        candidates = tuple(pictures.candidates(entry))
        if candidates not in signed:
            signed[candidates] = pictures.url(list(candidates))

        built.append(
            Item(
                entry=entry,
                url=paths.library_path(filters, name=name, item=entry),
                selected=entry.pk == selected,
                picture=signed[candidates],
                date=_date(entry.published_at, filters, now),
            )
        )

    return built


def _group(entry: Entry, filters: Filters, now: datetime) -> tuple[str, str]:
    return date_groups.group(getattr(entry, library.KEYS[filters.order]), now, filters.zone)


def _date(at: datetime | None, filters: Filters, now: datetime) -> str:
    """The publication day, with its year when that is not the current one."""

    if at is None:
        return ""

    day = timezone.localdate(at, filters.zone)
    if day.year == timezone.localdate(now, filters.zone).year:
        return date_format(day, "MONTH_DAY_FORMAT")
    return date_format(day, "SHORT_DATE_FORMAT")


def nothing(filters: Filters) -> tuple[str, str]:
    """The title and explanation of an empty list, which name what it would hold."""

    if filters.q:
        return _("Nothing matches “%(query)s”.") % {"query": filters.q}, ""

    match filters.status:
        case "inbox":
            return _("Nothing new."), _("You’re all caught up.")
        case "open":
            return _("Nothing unfinished."), _("You’re all caught up.")
        case "queue":
            return _("Nothing in the queue."), _(
                "What you play or queue waits here, in your order."
            )
        case "heard":
            return _("Nothing heard yet."), ""
        case "favourites":
            return _("No favourites yet."), _("Star an item to keep it here.")

    return _("No items yet."), _("New items arrive as your sources publish them.")


def sortable(filters: Filters) -> bool:
    """Whether the list's rows can move: the whole queue, whose indexes `playback.move` takes."""

    unfiltered = filters.feed is None and filters.tag is None and not filters.q
    return filters.status == "queue" and unfiltered


def neighbour(user: User, filters: Filters, entry: Entry) -> Entry | None:
    """The entry below `entry` in the list, else the one above; None in an otherwise empty list.

    `entry` carries its annotations from before it left the list, which place it there.
    """

    below = library.entries(user, filters, after=entry, limit=1)
    return (below or library.entries(user, filters, before=entry, limit=1) or [None])[0]
