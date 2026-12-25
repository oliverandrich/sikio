# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stores a parsed feed and its entries, and delivers new entries to subscriptions.

Every poll returns known entries again, so storing is an upsert. Feeds and entries are shared
between accounts.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial

from django.conf import settings
from django.db import transaction
from django.db.models import DateTimeField, Max, Min, Q, QuerySet, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from sikio.feeds import hub, parser, schedule
from sikio.signals import library_changed
from sikio.feeds.parser import ParsedEntry, ParsedFeed
from sikio.models import (
    BlockedEntry,
    Delivery,
    DescriptionFormat,
    Entry,
    Feed,
    FeedAlias,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Subscription,
    User,
)

FEED_FIELDS = [
    "title",
    "kind",
    "etag",
    "last_modified",
    "last_checked_at",
    "last_error",
    "updated_at",
]
# A poll always sets these. A changed media URL means the file moved.
REPLACED = ("title", "media_url", "audio_url", "embed_url", "video_id", "published_at")
# A poll that omits these keeps the stored value, so a trimmed document erases nothing.
KEPT = ("page_url", "image_url", "chapters_url", "excerpt", "duration", "chapters")
# A podcast Apple's directory does not list is asked about again after this time.
ARTWORK_RETRY = timedelta(days=30)
# A claim older than this counts as lost. After an unreachable directory it is the retry delay.
CLAIM_TIMEOUT = timedelta(hours=1)
# No Django video is older; the start of a search for a feed that held no item.
DJANGOTV_START = datetime(2005, 1, 1, tzinfo=UTC)
WRITTEN = [*REPLACED, *KEPT, "description", "description_format", "short", "search_text"]


@dataclass(frozen=True)
class Stored:
    feed: Feed
    # Ids of the entries this store inserted, oldest first.
    new: list[int]


def store(
    parsed: ParsedFeed,
    *,
    aliases: Sequence[str] = (),
    wait: int | None = None,
    etag: str = "",
    last_modified: str = "",
    backfill: bool = False,
    preview: bool = False,
) -> Stored:
    """Upserts `parsed` and delivers its new entries, in one transaction.

    `aliases` are other URLs of the feed. `wait` is the delay the server asked for, in seconds.
    `etag` and `last_modified` are the response's validators for the next conditional GET.
    With `backfill`, `parsed` may hold entries a poll never sees, such as a page of a series.
    Subscribers then receive only entries newer than the newest one stored.
    A `preview` was not fetched; it backfills and leaves a known feed's state as it is.
    """

    now = timezone.now()
    with transaction.atomic():
        # The row lock serialises stores of one feed, as the upsert's conflict update does.
        known = Feed.objects.select_for_update().filter(url=parsed.url).first() if preview else None

        # A first store leaves items out on purpose; only a later import can lose some.
        exceeded = parsed.full and Feed.objects.filter(url=parsed.url).exists()
        feed = known or _upsert_feed(parsed, now, etag, last_modified)
        FeedAlias.objects.bulk_create(
            [FeedAlias(feed=feed, url=url) for url in aliases], ignore_conflicts=True
        )

        # Another feed keeps its alias, unless that feed is gone and the URL leads here now.
        gone = FeedAlias.objects.filter(url__in=aliases, feed__last_error="gone")
        gone.exclude(feed=feed).update(feed=feed)

        oldest = _oldest(feed) if exceeded else None
        newest = _newest(feed) if backfill or preview else None

        new = _store_entries(feed, parsed.entries, now)
        deliver(feed, [entry for entry in new if _newer(entry, newest)])
        if known is None:
            Feed.objects.filter(pk=feed.pk).update(next_check_at=next_check_at(feed, now, wait))

        # Only a podcast whose document names no artwork can need some; the claim checks the rest.
        missing = parsed.kind == FeedKind.PODCAST and not parsed.icon_url
        if missing and _claim_artwork(feed.pk, now):
            # tasks imports this module through refresh, so the import waits until here.
            from sikio import tasks  # noqa: PLC0415

            # A task asks Apple's directory, so no poll waits for it.
            transaction.on_commit(partial(tasks.fetch_artwork.enqueue, feed.pk))

        if new and exceeded:
            _open_search(feed, oldest or DJANGOTV_START, now)

        stored = Feed.objects.get(pk=feed.pk)
        continue_search(stored)
        return Stored(stored, [entry.pk for entry in new])


def continue_search(feed: Feed) -> None:
    """Enqueues the search for items the feed left out, if one is open."""

    if feed.overflow_at:
        from sikio import tasks  # noqa: PLC0415

        transaction.on_commit(partial(tasks.read_overflow.enqueue, feed.pk))


def store_overflow(feed: Feed, entries: list[ParsedEntry], *, done: bool) -> None:
    """Stores the items a DjangoTV feed left out and delivers the new ones.

    `done` ends the search, unless a store since `feed` was loaded may have left out more.
    """

    with transaction.atomic():
        current = Feed.objects.select_for_update(no_key=True).get(pk=feed.pk)
        new = _store_entries(feed, entries, timezone.now())
        deliver(feed, new, since=feed.overflow_at)
        if new and feed.overflow_at:
            _sort_queued(feed, feed.overflow_at)
        if done and current.last_checked_at == feed.last_checked_at:
            Feed.objects.filter(pk=feed.pk).update(overflow_after=None, overflow_at=None)


def _sort_queued(feed: Feed, since: datetime) -> None:
    """Puts the feed's items stored from `since` on in order of their date, in every queue.

    The listed items of an import were queued before the ones the feed left out. The items share
    out the ranks they already hold, so every other entry keeps its place.
    """

    subscribers = Subscription.objects.filter(feed=feed, delivery=Delivery.QUEUE).order_by("user")
    for user_id in subscribers.values_list("user", flat=True):
        lock_queue(user_id)
        states = list(
            PlaybackState.objects.filter(
                user=user_id,
                entry__feed=feed,
                entry__created_at__gte=since,
                status=PlaybackStatus.NEW,
                queue_rank__isnull=False,
            ).order_by("entry__published_at", "entry")
        )
        ranks = sorted(state.queue_rank for state in states if state.queue_rank is not None)
        for state, rank in zip(states, ranks, strict=True):
            state.queue_rank = rank

        PlaybackState.objects.bulk_update(states, ["queue_rank"])


def _open_search(feed: Feed, after: datetime, now: datetime) -> None:
    """Notes that items newer than `after` may be missing.

    An open search keeps its start, but lasts from now on, for the items that came last.
    """

    Feed.objects.filter(pk=feed.pk).update(
        overflow_after=Coalesce("overflow_after", Value(after, DateTimeField())), overflow_at=now
    )


def _oldest(feed: Feed) -> datetime | None:
    return Entry.objects.filter(feed=feed).aggregate(oldest=Min("published_at"))["oldest"]


def _newest(feed: Feed) -> datetime | None:
    return Entry.objects.filter(feed=feed).aggregate(newest=Max("published_at"))["newest"]


def _newer(entry: Entry, newest: datetime | None) -> bool:
    """Whether a poll would have delivered `entry`: nothing is stored, or it is newer."""

    return newest is None or (entry.published_at is not None and entry.published_at > newest)


def artwork_due(now: datetime) -> Q:
    """Podcasts without artwork that are due to ask Apple's directory for some."""

    checked = Q(artwork_checked_at__isnull=True) | Q(artwork_checked_at__lte=now - ARTWORK_RETRY)
    return Q(kind=FeedKind.PODCAST, icon_url="") & checked


def _claim_artwork(feed_id: int, now: datetime) -> bool:
    """Claims a due feed for one fetch_artwork task. Returns whether this call claimed it."""

    claimed = Feed.objects.filter(
        artwork_due(now), unclaimed("artwork_claimed_at", now), pk=feed_id
    )
    return claimed.update(artwork_claimed_at=now) == 1


def unclaimed(field: str, now: datetime) -> Q:
    """Rows whose claim in `field` is free or older than CLAIM_TIMEOUT."""

    return Q(**{f"{field}__isnull": True}) | Q(**{f"{field}__lt": now - CLAIM_TIMEOUT})


def holds(claimed_at: datetime | None, now: datetime) -> bool:
    """Whether a claim made at `claimed_at` still holds, as unclaimed() decides for rows."""

    return claimed_at is not None and claimed_at >= now - CLAIM_TIMEOUT


def _upsert_feed(parsed: ParsedFeed, now: datetime, etag: str, last_modified: str) -> Feed:
    feed = Feed(
        etag=etag,
        last_modified=last_modified,
        url=parsed.url,
        title=parsed.title,
        kind=parsed.kind,
        page_url=parsed.page_url,
        icon_url=parsed.icon_url,
        last_checked_at=now,
    )

    # YouTube's feed has no artwork, and a podcast may omit its link from one response.
    kept = [name for name in ("page_url", "icon_url") if getattr(parsed, name)]

    # The conflict update locks the feed row, so stores of one feed run one after another.
    Feed.objects.bulk_create(
        [feed], update_conflicts=True, unique_fields=["url"], update_fields=FEED_FIELDS + kept
    )
    return feed


def next_check_at(feed: Feed, now: datetime, wait: int | None, *, paced: bool = True) -> datetime:
    """The feed's next check, paced by its newest stored entry, with spread.

    Without `paced` it is the base interval, or `wait` when longer. A feed whose hub announces
    new videos is checked once a day, as a safety net. While an announced video is missing, it
    is checked at the base interval, whatever the feed's age.
    """

    base, newest = settings.FEED_POLL_MINUTES, None
    tempo = hub.pace(feed) if paced else "polling"
    if tempo == "live":
        base = schedule.DAY_MINUTES
    if paced and tempo != "awaiting":
        newest = Entry.objects.filter(feed=feed).aggregate(newest=Max("published_at"))["newest"]
    return schedule.spread(now, schedule.next_check(now, newest, base, wait))


def _store_entries(feed: Feed, entries: list[ParsedEntry], now: datetime) -> list[Entry]:
    """Inserts new entries and updates changed ones. Returns the inserted ones, oldest first."""

    # An administrator removed these for everyone.
    blocked = set(BlockedEntry.objects.filter(feed=feed).values_list("external_id", flat=True))
    fresh: dict[str, ParsedEntry] = {}
    for parsed in entries:
        if parsed.external_id not in blocked:
            fresh.setdefault(parsed.external_id, parsed)

    stored = {
        entry.external_id: entry for entry in Entry.objects.filter(feed=feed, external_id__in=fresh)
    }

    created, changed = [], []
    for external_id, parsed in fresh.items():
        if entry := stored.get(external_id):
            if _merge(entry, parsed):
                entry.updated_at = now
                changed.append(entry)
        else:
            entry = Entry(feed=feed, external_id=external_id)
            _merge(entry, parsed)
            created.append(entry)

    Entry.objects.bulk_create(created)

    # Skipping unchanged rows saves a row version and WAL on every poll without a 304.
    Entry.objects.bulk_update(changed, [*WRITTEN, "updated_at"])
    return sorted(created, key=lambda e: (e.published_at is None, e.published_at or now, e.pk))


def _merge(entry: Entry, parsed: ParsedEntry) -> bool:
    """Applies `parsed` to `entry`. Returns whether a value changed."""

    values = {name: getattr(parsed, name) for name in REPLACED}
    values |= {name: getattr(parsed, name) for name in KEPT if getattr(parsed, name)}

    # Notes and their format travel together.
    if parsed.description:
        values |= {
            "description": parsed.description,
            "description_format": parsed.description_format,
        }

    # A new chapters file replaces the chapters loaded from the old one.
    if parsed.chapters is None and parsed.chapters_url not in ("", entry.chapters_url):
        values["chapters"] = None

    # The channel feed does not mark Shorts, so a missing flag never clears it.
    values["short"] = entry.short or parsed.short

    changed = {name: value for name, value in values.items() if getattr(entry, name) != value}
    for name, value in changed.items():
        setattr(entry, name, value)

    if changed:
        entry.search_text = search_text(entry)

    return bool(changed)


def search_text(entry: Entry) -> str:
    """Title, excerpt and plain notes in lower case, whitespace collapsed, for substring search."""

    notes = entry.description
    if entry.description_format == DescriptionFormat.HTML:
        notes = parser.plain_text(notes)
    return re.sub(r"\s+", " ", f"{entry.title} {entry.excerpt} {notes}").strip().lower()


def deliver(feed: Feed, entries: list[Entry], since: datetime | None = None) -> None:
    """Applies each subscription's delivery to new entries of `feed`, oldest first.

    `inbox` gives them the status new, `queue` appends them to the account's queue and `skip`
    archives them. A subscription made after `since` archives them too, as it does a source's
    present entries. A Short the subscription hides gets no state until it shows; see
    library.configure(). Runs inside the transaction that stores them.
    """

    if not entries:
        return

    now = timezone.now()
    subscriptions = (
        Subscription.objects.filter(feed=feed)
        # Queue locks are held until the store commits; a fixed order prevents deadlocks.
        .order_by("user")
        .values_list("user", "delivery", "shorts", "created_at")
    )

    reached = []
    for user_id, delivery, shorts, created_at in subscriptions:
        shown = [entry.pk for entry in entries if shorts or not entry.short]
        if not shown:
            continue

        reached.append(user_id)
        if delivery == Delivery.SKIP or (since is not None and created_at > since):
            archive(user_id, shown, now)
        elif delivery == Delivery.QUEUE:
            append_to_queue(user_id, shown)
        else:
            add_new(user_id, shown)

    if reached:
        library_changed.send(sender=deliver, users=reached)


def append_to_queue(user_id: int, entry_ids: Sequence[int]) -> None:
    """Appends the entries to the account's queue in the given order.

    An entry with a playback state keeps it. Takes the queue lock.
    """

    if not entry_ids:
        return

    lock_queue(user_id)
    last = PlaybackState.objects.filter(user=user_id).aggregate(last=Max("queue_rank"))["last"]
    last = last or 0.0
    PlaybackState.objects.bulk_create(
        [
            PlaybackState(user_id=user_id, entry_id=entry_id, queue_rank=last + n)
            for n, entry_id in enumerate(entry_ids, 1)
        ],
        ignore_conflicts=True,
    )


def add_new(user_id: int, entry_ids: Sequence[int]) -> None:
    """Gives the entries the status new for the account. An entry with a playback state keeps it.

    Every entry an account sees has a state, so library.tally() counts states alone.
    """

    PlaybackState.objects.bulk_create(
        [PlaybackState(user_id=user_id, entry_id=entry_id) for entry_id in entry_ids],
        ignore_conflicts=True,
    )


def archive(user_id: int, entry_ids: Sequence[int], now: datetime) -> None:
    """Archives the entries for the account. An entry with a playback state keeps it."""

    PlaybackState.objects.bulk_create(
        [
            PlaybackState(
                user_id=user_id,
                entry_id=entry_id,
                status=PlaybackStatus.ARCHIVED,
                completed_at=now,
            )
            for entry_id in entry_ids
        ],
        ignore_conflicts=True,
    )


def lock_queue(user_id: int) -> None:
    """Locks the account's row until the transaction ends.

    Every change that computes a queue rank takes this lock first, so no two assign one rank.
    """

    list(User.objects.select_for_update(no_key=True).filter(pk=user_id).values_list("pk"))


def remove_entries(entries: QuerySet[Entry]) -> None:
    """Deletes the entries for everyone and blocks them, so a refresh does not bring them back.

    Every account's playback, star and saved state for them cascades.
    """

    with transaction.atomic():
        # store() locks the feed row in its upsert and reads the blocks after it. A refresh that
        # read them before these blocks finishes first; the entries it stored are deleted here.
        feeds = Feed.objects.filter(pk__in=entries.values("feed")).order_by("pk")
        list(feeds.select_for_update(no_key=True).values_list("pk"))

        removed = list(entries.values_list("pk", "feed", "external_id"))
        BlockedEntry.objects.bulk_create(
            [BlockedEntry(feed_id=feed, external_id=external) for _, feed, external in removed],
            ignore_conflicts=True,
        )

        ids = [pk for pk, _, _ in removed]
        # Every entry an account sees has a state, so the states name the accounts it left.
        holders = PlaybackState.objects.filter(entry__in=ids).values_list("user", flat=True)
        users = list(holders.distinct())

        Entry.objects.filter(pk__in=ids).delete()
        if users:
            library_changed.send(sender=remove_entries, users=users)
