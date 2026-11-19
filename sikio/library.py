# SPDX-License-Identifier: AGPL-3.0-or-later
"""An account's view of the shared feeds: which entries its lists hold, and in which order.

Entries and feeds are shared. Per account are subscriptions, playback states, favourites and
saved entries. Every entry query of a library page starts at `visible()`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db.models import (
    BooleanField,
    Exists,
    ExpressionWrapper,
    F,
    FilteredRelation,
    OuterRef,
    Q,
    QuerySet,
    Value,
)
from django.db.models.functions import Coalesce, NullIf
from django.utils import timezone

from sikio.models import Entry, PlaybackStatus, Subscription, User

LISTS = ("inbox", "queue", "heard", "open", "favourites")
# Former list names, still present in old URLs and links.
RENAMED = {"new": "inbox", "in_progress": "queue", "completed": "heard"}
MAX_ID = 2**63 - 1
MAX_SEARCH = 100
PAGE = 100
# A list leaves these out; `entry()` reads them for the detail.
NOT_LISTED = ("description", "search_text", "chapters", "chapters_url")

Order = Literal["queue", "finished", "published"]


@dataclass(frozen=True)
class Filters:
    """Which entries a list shows, read from a URL by `read()`.

    `status` is one of LISTS, or "" for every entry. Within a feed or tag the first list is
    `open`, the unfinished entries; elsewhere it is the inbox.
    """

    status: str = ""
    feed: int | None = None
    tag: int | None = None
    q: str = ""
    # A local date in `zone`; it applies to the history alone.
    day: date | None = None
    zone: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))

    @classmethod
    def read(cls, params: Mapping[str, str], zone: str) -> Filters:
        """Filters from URL parameters and the reader's IANA time zone; invalid values drop."""
        feed, tag = _id(params.get("feed")), _id(params.get("tag"))
        status = params.get("status", "")
        status = RENAMED.get(status, status)
        status = status if status in LISTS else ""
        within = feed is not None or tag is not None
        if within and status == "inbox":
            status = "open"
        elif not within and status == "open":
            status = "inbox"
        return cls(
            status=status,
            feed=feed,
            tag=tag,
            q=params.get("q", "").strip()[:MAX_SEARCH],
            day=_day(params.get("day")) if status == "heard" else None,
            zone=_zone(zone),
        )

    @property
    def order(self) -> Order:
        """The sort key: the queue by rank, the history by completion, the rest by date."""
        if self.status == "queue":
            return "queue"
        return "finished" if self.status == "heard" else "published"


def _id(value: str | None) -> int | None:
    if not value or not value.isascii() or not value.isdigit():
        return None
    number = int(value)
    return number if 0 < number <= MAX_ID else None


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError, ValueError:
        return ZoneInfo(timezone.get_default_timezone_name())


def visible(user: User) -> QuerySet[Entry]:
    """The entries the account's lists show, with its state, star and name for each.

    An entry shows when the account follows its feed or chose it: saved singly or starred.
    A Short shows only where its subscription asks for Shorts, or when chosen.
    """
    saved = Exists(User.saved.through.objects.filter(user=user, entry=OuterRef("pk")))
    favourite = Exists(User.favourites.through.objects.filter(user=user, entry=OuterRef("pk")))
    # One filter() before annotate(), so each FilteredRelation joins once.
    return (
        Entry.objects.alias(
            sub=FilteredRelation(
                "feed__subscriptions", condition=Q(feed__subscriptions__user=user)
            ),
            state=FilteredRelation("playback_states", condition=Q(playback_states__user=user)),
        )
        # `shorts` is NULL without a subscription.
        .filter(Q(sub__shorts=True) | Q(sub__shorts=False, short=False) | saved | favourite)
        .annotate(
            source_name=Coalesce(NullIf("sub__name", Value("")), "feed__title"),
            followed=ExpressionWrapper(Q(sub__isnull=False), output_field=BooleanField()),
            favourite=favourite,
            state_status=Coalesce("state__status", Value(PlaybackStatus.NEW)),
            state_position=F("state__position"),
            state_duration=F("state__duration"),
            state_queue_rank=F("state__queue_rank"),
            state_completed_at=F("state__completed_at"),
        )
        .select_related("feed")
    )


def filtered(user: User, filters: Filters) -> QuerySet[Entry]:
    """The visible entries `filters` selects, unordered.

    Conditions on the account's state use the annotations of `visible()`. A further
    `state__` lookup would join the playback states once more.
    """
    entries = visible(user)
    if filters.feed is not None:
        entries = entries.filter(feed=filters.feed)
    elif filters.tag is not None:
        tagged = Subscription.objects.filter(user=user, tags=filters.tag).values("feed")
        entries = entries.filter(feed__in=tagged)
    entries = entries.filter(_in_list(filters.status))
    if filters.day:
        start = datetime.combine(filters.day, time(), filters.zone)
        end = datetime.combine(filters.day + timedelta(days=1), time(), filters.zone)
        entries = entries.filter(state_completed_at__gte=start, state_completed_at__lt=end)
    if filters.q:
        # search_text is lower case; `contains` escapes % and _, and the trigram index serves it.
        entries = entries.filter(search_text__contains=filters.q.lower())
    return entries


def _in_list(status: str) -> Q:
    match status:
        case "inbox":
            return Q(state_status=PlaybackStatus.NEW, state_queue_rank__isnull=True)
        case "queue":
            return Q(state_queue_rank__isnull=False)
        case "heard":
            return Q(state_status=PlaybackStatus.HEARD)
        case "open":
            return Q(state_status__in=[PlaybackStatus.NEW, PlaybackStatus.IN_PROGRESS])
        case "favourites":
            return Q(favourite=True)
    return Q()


# The sort key of each order: a field, or an annotation of `visible()`.
KEYS: dict[Order, str] = {
    "queue": "state_queue_rank",
    "finished": "state_completed_at",
    "published": "published_at",
}


def entries(
    user: User,
    filters: Filters,
    *,
    after: Entry | None = None,
    before: Entry | None = None,
    limit: int = PAGE,
) -> list[Entry]:
    """The entries of a list in its order, at most `limit`.

    `after` takes the last entry a list shows and returns those below it. `before` takes the
    first one and returns those right above it, still in list order. Paging uses the sort key
    and the id, so an entry inserted between pages causes no duplicates or gaps.
    """
    rows = filtered(user, filters).defer(*NOT_LISTED)
    order = filters.order
    if before is not None:
        rows = rows.filter(_beyond(order, before, reverse=True))
        return list(reversed(rows.order_by(*_ordering(order, reverse=True))[:limit]))
    if after is not None:
        rows = rows.filter(_beyond(order, after))
    return list(rows.order_by(*_ordering(order))[:limit])


def _descending(order: Order, *, reverse: bool) -> bool:
    # The queue runs by ascending rank, the dates newest first.
    return (order != "queue") != reverse


def _ordering(order: Order, *, reverse: bool = False) -> list:
    """The list order, or its reverse. Entries without a key come last in the list."""
    key = F(KEYS[order])
    nulls = {"nulls_first": True} if reverse else {"nulls_last": True}
    if _descending(order, reverse=reverse):
        return [key.desc(**nulls), "-pk"]
    return [key.asc(**nulls), "pk"]


def _beyond(order: Order, entry: Entry, *, reverse: bool = False) -> Q:
    """The entries after `entry` in list order, or before it with `reverse`."""
    name = KEYS[order]
    value = getattr(entry, name)
    past = "lt" if _descending(order, reverse=reverse) else "gt"
    if value is None:
        if reverse:
            return Q(**{f"{name}__isnull": False}) | Q(**{f"pk__{past}": entry.pk})
        return Q(**{f"{name}__isnull": True, f"pk__{past}": entry.pk})
    beyond = Q(**{f"{name}__{past}": value}) | Q(**{name: value, f"pk__{past}": entry.pk})
    return beyond if reverse else beyond | Q(**{f"{name}__isnull": True})


def precedes(a: Entry, b: Entry, filters: Filters) -> bool:
    """Whether `a` comes before `b` in the list `filters` selects."""
    return _position(a, filters.order) < _position(b, filters.order)


def _position(entry: Entry, order: Order) -> tuple:
    value = getattr(entry, KEYS[order])
    if order == "queue":
        # An entry that left the queue sorts after every queued one.
        return (value is None, value or 0, entry.pk)
    # Newest first, undated last; among equal dates the higher id first.
    return (value is None, -value.timestamp() if value else 0, -entry.pk)


def count(user: User, filters: Filters) -> int:
    """How many entries the list `filters` selects holds."""
    return filtered(user, filters).count()


def entry(user: User, pk: int | str) -> Entry | None:
    """The entry with this id with all its fields, if the account sees it; otherwise None."""
    number = _id(str(pk))
    if number is None:
        return None
    return visible(user).filter(pk=number).first()
