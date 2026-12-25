# SPDX-License-Identifier: AGPL-3.0-or-later
"""An account's view of the shared feeds: which entries its lists hold, and in which order.

Entries and feeds are shared. Per account are subscriptions, playback states, favourites and
saved entries. Every entry query of a library page starts at `visible()`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from itertools import islice
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import connections, transaction
from django.db.models import (
    BooleanField,
    Count,
    Exists,
    ExpressionWrapper,
    F,
    FilteredRelation,
    OuterRef,
    Q,
    QuerySet,
    TextChoices,
    Value,
)
from django.db.models.functions import Coalesce, NullIf, TruncDate
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from sikio.feeds import discovery, store
from sikio.feeds.discovery import DiscoveryError, Found, Item
from sikio.models import (
    Delivery,
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Platforms,
    Subscription,
    TAG_NAME_LENGTH,
    Tag,
    User,
)

LISTS = ("inbox", "queue", "heard", "open", "favourites")
MAX_ID = 2**63 - 1
MAX_SEARCH = 100
PAGE = 100
# A list leaves these out; `entry()` reads them for the detail.
NOT_LISTED = ("description", "search_text", "chapters", "chapters_url")

Order = Literal["queue", "finished", "published"]


class Existing(TextChoices):
    """Which of a feed's present entries a new subscription takes."""

    NEWEST = "newest", _("Only the newest")
    ALL = "all", _("All, oldest first")
    NONE = "none", _("None")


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
            day=parse_day(params.get("day")) if status == "heard" else None,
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


def parse_day(value: str | None) -> date | None:
    """The date written as YYYY-MM-DD, or None."""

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
            # Every entry shown has a state; this covers a database before migration 0009.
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
    limit: int | None = PAGE,
) -> list[Entry]:
    """The entries of a list in its order, at most `limit`; None means all of them.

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


def heard_days(user: User, filters: Filters, first: date, end: date) -> dict[date, int]:
    """How many items the history holds per local day from `first` up to `end`.

    The other filters apply, the day filter excepted. Days without heard items are absent.
    """

    days = (
        filtered(user, replace(filters, status="heard", day=None))
        .filter(
            state_completed_at__gte=datetime.combine(first, time(), filters.zone),
            state_completed_at__lt=datetime.combine(end, time(), filters.zone),
        )
        .annotate(local=TruncDate("state_completed_at", tzinfo=filters.zone))
        .values("local")
        .annotate(heard=Count("pk"))
        .order_by()
    )
    return {day["local"]: day["heard"] for day in days}


def count(user: User, filters: Filters) -> int:
    """How many entries the list `filters` selects holds."""

    return filtered(user, filters).count()


# The lists tally() counts: those of unfinished entries, which a page's sidebar shows.
COUNTED = ("inbox", "queue", "open")


@dataclass(frozen=True)
class Tally:
    """The count of the unfinished lists, and the unfinished entries per feed and tag."""

    lists: dict[str, int]
    sources: dict[int, int]
    tags: dict[int, int]
    # Each counted list per feed, and each tag's feeds, from which the counts above are summed.
    by_feed: dict[int, dict[str, int]]
    tagged: dict[int, list[int]]

    def total(self, filters: Filters) -> int:
        """The count of the list `filters` selects, which is one of COUNTED, without its search
        or day."""

        return _sum(_within(self.by_feed, self.tagged, filters), filters.status)


def tally(user: User) -> Tally:
    """Counts the unfinished lists of the account, per feed and per tag, in two queries.

    Every entry the account sees has a playback state, so the count starts at the states of
    unfinished entries, not at every entry the account sees.
    """

    by_feed, tagged = _counts(user), _tag_feeds(user)
    lists = {name: _sum(list(by_feed.values()), name) for name in COUNTED}
    sources = {feed: counts["open"] for feed, counts in by_feed.items()}
    tags = {tag: sum(sources.get(feed, 0) for feed in feeds) for tag, feeds in tagged.items()}
    return Tally(lists, sources, tags, by_feed, tagged)


def _within(
    by_feed: dict[int, dict[str, int]], tagged: dict[int, list[int]], filters: Filters
) -> list[dict[str, int]]:
    """The per-feed counts of the feeds `filters` selects; the feed filter takes precedence."""

    if filters.feed is not None:
        return [by_feed.get(filters.feed, {})]
    if filters.tag is not None:
        return [by_feed.get(feed, {}) for feed in tagged.get(filters.tag, [])]
    return list(by_feed.values())


def _sum(selected: list[dict[str, int]], name: str) -> int:
    return sum(counts.get(name, 0) for counts in selected)


def _counts(user: User) -> dict[int, dict[str, int]]:
    """The account's unfinished entries per feed, by the list each is in.

    The conditions match _in_list() and visible(), with the state's own columns.
    """

    new = PlaybackStatus.NEW
    unfinished = Q(status__in=[new, PlaybackStatus.IN_PROGRESS])
    queued = Q(queue_rank__isnull=False)
    rows = (
        PlaybackState.objects.filter(unfinished | queued, _seen(user), user=user)
        .values("entry__feed")
        .annotate(
            inbox=Count("pk", filter=Q(status=new, queue_rank__isnull=True)),
            queue=Count("pk", filter=queued),
            open=Count("pk", filter=unfinished),
        )
        .order_by()
    )
    return {row.pop("entry__feed"): row for row in rows}


def _seen(user: User) -> Q:
    """Whether the account sees a state's entry, as visible() decides from the entry's side."""

    followed = Subscription.objects.filter(user=user, feed=OuterRef("entry__feed"))
    saved = User.saved.through.objects.filter(user=user, entry=OuterRef("entry"))
    starred = User.favourites.through.objects.filter(user=user, entry=OuterRef("entry"))
    return (
        Q(Exists(followed.filter(shorts=True)))
        | Q(Exists(followed), entry__short=False)
        | Q(Exists(saved))
        | Q(Exists(starred))
    )


def _tag_feeds(user: User) -> dict[int, list[int]]:
    """The account's tags, each with the feeds of its subscriptions."""

    feeds: dict[int, list[int]] = {}
    for tag, feed in Tag.objects.filter(user=user).values_list("pk", "subscriptions__feed"):
        feeds.setdefault(tag, [])
        if feed is not None:
            feeds[tag].append(feed)
    return feeds


@dataclass(frozen=True)
class Place:
    """Where a list is: its title, and the feed, subscription or tag it selects."""

    title: str
    feed: Feed | None = None
    # The account's subscription of the feed; None for a feed reached through an entry.
    subscription: Subscription | None = None
    tag: Tag | None = None


def place(user: User, filters: Filters) -> Place | None:
    """The feed or tag `filters` selects; None when the account cannot reach it.

    A feed is in reach when the account follows it or sees one of its entries, such as a starred
    one. Another account's feed may be private, so its title stays hidden otherwise.
    """

    if filters.feed is not None:
        followed = Subscription.objects.filter(user=user, feed=filters.feed)
        if subscription := followed.select_related("feed").first():
            return Place(str(subscription), subscription.feed, subscription)

        entry = visible(user).filter(feed=filters.feed).first()
        return Place(entry.feed.title, entry.feed) if entry else None
    if filters.tag is not None:
        tag = Tag.objects.filter(user=user, pk=filters.tag).first()
        return Place(tag.name, tag=tag) if tag else None
    return None


def entry(user: User, pk: int | str) -> Entry | None:
    """The entry with this id with all its fields, if the account sees it; otherwise None."""

    number = _id(str(pk))
    if number is None:
        return None
    return visible(user).filter(pk=number).first()


# A source's failure for a platform that takes no new subscriptions; see models.PLATFORM_OFF.
PLATFORM_OFF_REASON = "platform_off"


class PlatformOffError(Exception):
    """The feed's platform takes no new subscriptions."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def subscribe(
    user: User,
    found: Found,
    *,
    existing: str = Existing.NEWEST,
    delivery: str = Delivery.INBOX,
) -> tuple[Subscription, bool]:
    """Subscribes the account to a discovered feed; returns the subscription and whether it is new.

    `existing` picks which of the feed's present entries the account receives. They go where
    `delivery` sends later entries; the account's other present entries are archived.
    Subscribing again changes nothing. Raises PlatformOffError when the platform is off.
    """

    following = Subscription.objects.filter(user=user, feed__url=found.feed.url).exists()
    with transaction.atomic():
        # A feed the account follows is found again whatever the platform switch says now.
        feed = store_found(found, platform=not following)

        # Created after the store, so its delivery does not place the entries the feed lists now.
        subscription, created = Subscription.objects.get_or_create(
            user=user, feed=feed, defaults={"delivery": delivery}
        )
        if created:
            _place_present(subscription, existing)

    return subscription, created


@dataclass(frozen=True)
class Source:
    """A feed to subscribe to, as an OPML file or a library transfer lists it.

    Its settings apply to a new subscription; an existing one keeps its own.
    """

    url: str
    title: str
    tags: tuple[str, ...] = ()
    name: str = ""
    paused: bool = False
    delivery: str = Delivery.INBOX
    shorts: bool = False

    def as_dict(self) -> dict:
        """Plain values, for a signed token or a task's arguments."""

        return {
            "url": self.url,
            "title": self.title,
            "tags": list(self.tags),
            "name": self.name,
            "paused": self.paused,
            "delivery": self.delivery,
            "shorts": self.shorts,
        }

    @classmethod
    def from_dict(cls, values: dict) -> Source:
        return cls(
            url=values["url"],
            title=values["title"],
            tags=tuple(values["tags"]),
            name=values.get("name", ""),
            paused=values.get("paused", False),
            delivery=values.get("delivery", Delivery.INBOX),
            shorts=values.get("shorts", False),
        )


@dataclass(frozen=True)
class Imported:
    """What import_sources() did with a source: imported, existing or failed for `reason`."""

    source: Source
    status: Literal["imported", "existing", "failed"]
    reason: str = ""
    subscription: Subscription | None = None


# An import fetches this many feeds at once, so few parsed feeds are held at a time and no
# host receives more than this many requests from one import.
FETCHES = 5


def import_sources(
    user: User, sources: list[Source], existing: str = Existing.NEWEST
) -> list[Imported]:
    """Subscribes the account to each source in order; returns what became of each.

    A source the account follows, also under the feed's final address, gains the source's
    tags and keeps its settings. A failed fetch does not stop the other sources.
    """

    known = {
        subscription.feed.url: subscription
        for subscription in Subscription.objects.filter(user=user).select_related("feed")
    }

    # Every tag name of the list at once, rather than a round of queries per source.
    names = list(dict.fromkeys(tag for source in sources for tag in source.tags))
    tags = {tag.name.casefold(): tag for tag in _tags(user, names)}

    # Decided before any import, which adds to `known`, so the fetches stay in step.
    followed = [source.url in known for source in sources]
    fetching = fetched(
        [source.url for source, held in zip(sources, followed, strict=True) if not held],
        discovery.fetch,
    )

    results = []
    for source, held in zip(sources, followed, strict=True):
        got = None if held else next(fetching)[1]
        results.append(_import(user, source, got, known, existing, tags))

    return results


def fetched[T](
    urls: list[str],
    get: Callable[[str], T],
) -> Iterator[tuple[str, T | DiscoveryError]]:
    """Each URL with what `get` makes of it, or its failure, in order.

    A window of FETCHES fetches runs at once: each result taken lets the next URL start, so a
    slow host holds up one slot and at most FETCHES fetched feeds wait at a time.
    """

    def fetch(url: str) -> T | DiscoveryError:
        try:
            return get(url)
        except DiscoveryError as error:
            return error
        finally:
            # discovery reads the feeds table; the worker's own connection ends with it.
            connections.close_all()

    with ThreadPoolExecutor(max_workers=FETCHES) as pool:
        pending: deque[Future] = deque()
        upcoming = iter(urls)
        for url in islice(upcoming, FETCHES):
            pending.append(pool.submit(fetch, url))

        for url in urls:
            result = pending.popleft().result()
            if (following := next(upcoming, None)) is not None:
                pending.append(pool.submit(fetch, following))
            yield url, result


def _import(
    user: User,
    source: Source,
    fetched: Found | DiscoveryError | None,
    known: dict[str, Subscription],
    existing: str,
    tags: dict[str, Tag],
) -> Imported:
    if isinstance(fetched, DiscoveryError):
        return Imported(source, "failed", fetched.reason)

    subscription = known.get(source.url)
    if subscription is None and fetched is not None:
        subscription = known.get(fetched.feed.url)

    status: Literal["imported", "existing"] = "existing"
    if subscription is None:
        assert fetched is not None
        try:
            subscription, _created = subscribe(
                user, fetched, existing=existing, delivery=source.delivery
            )
        except PlatformOffError:
            return Imported(source, "failed", PLATFORM_OFF_REASON)

        _settle(user, subscription, source)
        known[subscription.feed.url] = subscription
        status = "imported"

    subscription.tags.add(*(tags[name.casefold()] for name in source.tags))
    return Imported(source, status, subscription=subscription)


def _settle(user: User, subscription: Subscription, source: Source) -> None:
    """Gives a new subscription the source's name, Shorts and pause in one update."""

    if not (source.name or source.shorts or source.paused):
        return

    subscription.name, subscription.shorts = source.name, source.shorts
    subscription.paused = source.paused
    subscription.save(update_fields=["name", "shorts", "paused", "updated_at"])
    if source.shorts:
        # Hidden Shorts have no state; shown, they need one like every entry shown.
        hidden = Entry.objects.filter(feed=subscription.feed, short=True)
        store.add_new(user.pk, list(hidden.values_list("pk", flat=True)))


def save(user: User, item: Item, at: Literal["inbox", "queue"]) -> Entry:
    """Saves one video or episode to the account's library, without a subscription.

    Its feed is stored shared, as for a subscription, and not polled for this. `queue` puts
    the entry at the end of the queue; `inbox` leaves it new. Raises PlatformOffError, and
    DiscoveryError for an entry an administrator removed.
    """

    with transaction.atomic():
        # Its feed's page may no longer list it; subscribers received only that page. A conference's
        # feed lists every talk, and a new one may be older than those already stored.
        backfill = item.found.feed.kind != FeedKind.CCC
        feed = store_found(replace(item.found, backfill=backfill))
        entry = Entry.objects.filter(feed=feed, external_id=item.external_id).first()
        if entry is None:
            # An administrator removed it; store() skips a blocked entry.
            raise DiscoveryError("not_found")

        # The receivers give the entry its state and tell the account's pages.
        user.saved.add(entry)

    if at == "queue":
        # playback imports this module, so the import waits until here.
        from sikio import playback  # noqa: PLC0415

        playback.enqueue(user, entry.pk, "last")

    return entry


def store_found(found: Found, *, platform: bool = True) -> Feed:
    """Stores a discovered feed and its entries, without a subscription; returns the feed.

    With `platform`, raises PlatformOffError when the feed's platform takes no new feeds.
    """

    parsed = found.feed
    if platform and not getattr(Platforms.load(), parsed.kind):
        raise PlatformOffError(parsed.kind)

    return store.store(
        parsed,
        aliases=found.aliases,
        etag=found.etag,
        last_modified=found.last_modified,
        backfill=found.backfill,
        preview=found.preview,
    ).feed


def _place_present(subscription: Subscription, existing: str) -> None:
    """Places the entries the feed holds for a new subscription.

    The taken entries go where the delivery sends later ones, oldest first; the others are
    archived, so a back catalogue waits in its source. Saved or starred entries and entries with
    a playback state keep their place.
    """

    user = subscription.user.pk
    present = Entry.objects.filter(feed=subscription.feed)
    chosen = set(
        present.filter(Q(saved_by=user) | Q(favoured_by=user)).values_list("pk", flat=True)
    )

    if subscription.delivery == Delivery.SKIP:
        # The archive takes no entry.
        existing = Existing.NONE
    if existing != Existing.NONE:
        # An earlier subscription may have archived entries unplayed; this one decides afresh.
        PlaybackState.objects.filter(
            user=user,
            entry__in=present,
            status=PlaybackStatus.ARCHIVED,
            position=0,
            queue_rank__isnull=True,
        ).exclude(entry__in=chosen).delete()

    rows = list(
        present.annotate(at=Coalesce("published_at", "created_at")).values_list(
            "pk", "short", "at", "title", named=True
        )
    )
    shown = [row for row in rows if subscription.shorts or not row.short]
    match existing:
        case Existing.NEWEST:
            # Of entries with one date, the one stored last counts as newest.
            taken = [max(shown, key=lambda row: (row.at, row.pk))] if shown else []
        case Existing.ALL:
            taken = sorted(shown, key=lambda row: (row.at, row.title, row.pk))
        case _:
            taken = []
    if subscription.delivery == Delivery.QUEUE:
        store.append_to_queue(user, [row.pk for row in taken if row.pk not in chosen])

    kept = chosen | {row.pk for row in taken}
    store.archive(user, [row.pk for row in rows if row.pk not in kept], timezone.now())
    store.add_new(user, list(kept))


def unsubscribe(user: User, pk: int) -> None:
    """Deletes the account's subscription. The shared feed, its entries and progress remain.

    Untouched states go: new, at the start and not queued, of entries neither saved nor starred.
    They hold nothing, and a new subscription places the present entries afresh. Raises
    Subscription.DoesNotExist for another account's subscription.
    """

    with transaction.atomic():
        subscription = Subscription.objects.get(user=user, pk=pk)
        PlaybackState.objects.filter(
            user=user,
            entry__feed__subscriptions=subscription,
            status=PlaybackStatus.NEW,
            position=0,
            queue_rank__isnull=True,
        ).exclude(entry__saved_by=user).exclude(entry__favoured_by=user).delete()

        subscription.delete()


# A feed checked within this span is not checked again on request.
RECHECK = timedelta(minutes=1)


def refresh(user: User, pk: int) -> bool:
    """Checks the feed of the account's subscription soon, unless it was checked just now or a
    check is pending. Returns whether a check was queued.

    Raises Subscription.DoesNotExist for another account's subscription.
    """

    subscription = Subscription.objects.get(user=user, pk=pk)
    return bool(_queue_checks(user, Feed.objects.filter(pk=subscription.feed_id)))


def refresh_all(user: User) -> int:
    """Checks every feed of the account's unpaused subscriptions soon, as refresh() does one.

    Returns how many checks were queued.
    """

    followed = Subscription.objects.filter(user=user, paused=False).values("feed")
    return len(_queue_checks(user, Feed.objects.filter(pk__in=followed)))


def _queue_checks(user: User, feeds: QuerySet[Feed]) -> list[int]:
    """Claims the feeds not checked within RECHECK for checks that tell `user` when they end."""

    # tasks imports this module through store's chain, so the import waits until here.
    from sikio import tasks  # noqa: PLC0415

    return tasks.claim(feeds.exclude(last_checked_at__gt=timezone.now() - RECHECK), user.pk)


def pause(user: User, pk: int, *, paused: bool) -> None:
    """Pauses or resumes polling for the account's subscription."""

    subscription = Subscription.objects.get(user=user, pk=pk)
    subscription.paused = paused
    subscription.save(update_fields=["paused", "updated_at"])


def configure(
    user: User, pk: int, *, name: str, delivery: str, shorts: bool, tags: list[str]
) -> tuple[bool, bool]:
    """Saves a subscription's settings and replaces its tags by name, in one transaction.

    A blank name uses the feed's title. Returns whether the settings and the tags changed.
    Raises ValidationError for invalid settings and Subscription.DoesNotExist for another
    account's subscription.
    """

    with transaction.atomic():
        # The lock makes a concurrent unsubscribe wait, or this finds the subscription gone.
        subscription = Subscription.objects.select_for_update().get(user=user, pk=pk)

        after = (name.strip(), delivery, shorts)
        settings_changed = after != (subscription.name, subscription.delivery, subscription.shorts)
        shown = shorts and not subscription.shorts
        if settings_changed:
            subscription.name, subscription.delivery, subscription.shorts = after
            subscription.full_clean(exclude=["user", "feed"])
            subscription.save(update_fields=["name", "delivery", "shorts", "updated_at"])
        if shown:
            # Hidden Shorts have no state; shown, they need one like every entry shown.
            hidden = Entry.objects.filter(feed__subscriptions=subscription, short=True)
            store.add_new(user.pk, list(hidden.values_list("pk", flat=True)))

        wanted = _tags(user, tags)
        current = set(subscription.tags.values_list("pk", flat=True))
        subscription.tags.set(wanted)
        return settings_changed, current != {tag.pk for tag in wanted}


def _tags(user: User, names: list[str]) -> list[Tag]:
    """The account's tags with these names, ignoring case; missing ones are created."""

    cleaned = [name for name in dict.fromkeys(n.strip()[:TAG_NAME_LENGTH] for n in names) if name]
    if not cleaned:
        return []

    # Of names that differ only in case, the first creates the tag; the others conflict.
    Tag.objects.bulk_create([Tag(user=user, name=name) for name in cleaned], ignore_conflicts=True)

    named = Q()
    for name in cleaned:
        named |= Q(name__iexact=name)

    return list(Tag.objects.filter(named, user=user))
