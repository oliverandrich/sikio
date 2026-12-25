# SPDX-License-Identifier: AGPL-3.0-or-later
"""An account's playback states: marks, the queue, stars and player sessions.

Each change holds a row lock on the state for its transaction. A change of queue rank takes the
queue lock first, `store.lock_queue()`. Every path takes the two locks in this order, which
prevents deadlocks.

A player saves its position several times a minute, from any number of tabs and devices, and
the network may delay or reorder those requests. One session owns an entry at a time; each
start opens a new one. Samples within a session carry an increasing sequence, so a late sample
never overwrites a newer one.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from django.db import transaction
from django.db.models import Count, Exists, Max, Min, OuterRef, Q, QuerySet
from django.utils import timezone

from sikio import library, live, rows
from sikio.feeds import store
from sikio.library import Filters
from sikio.models import LONGEST, Entry, PlaybackState, PlaybackStatus, Subscription, User

# The last minute of an entry counts as heard, which skips end credits.
CREDITS = 60
# Under ten minutes, 90 % lies past the last minute's start and applies instead.
HEARD_SHARE = 0.9


class NotQueuedError(Exception):
    """The entry is not in the account's queue."""


class StaleSessionError(Exception):
    """The sample or stop belongs to a session that no longer owns the entry, or came late."""


class EndedSessionError(StaleSessionError):
    """No session owns the entry any more, as after a mark by hand. `state` tells how it ended."""

    def __init__(self, state: PlaybackState) -> None:
        super().__init__()
        self.state = state


@dataclass(frozen=True)
class Sample:
    """A player's report: its position and the media's duration in seconds.

    The bounds are the database's; a sample outside them raises ValueError.
    """

    sequence: int
    position: float
    duration: float | None
    ended: bool = False

    def __post_init__(self) -> None:
        if self.sequence < 1 or not valid_position(self.position):
            raise ValueError(self)
        if self.duration is not None and not (valid_position(self.duration) and self.duration > 0):
            raise ValueError(self)


def valid_position(value: float) -> bool:
    """Whether `value` fits the database's bounds for a position. NaN fails both comparisons."""

    return 0 <= value <= LONGEST


def _reachable(user: User) -> Q:
    """Entries the account follows or chose. Unlike the lists, hidden Shorts count."""

    return Q(
        Exists(Subscription.objects.filter(user=user, feed=OuterRef("feed")))
        | Exists(User.saved.through.objects.filter(user=user, entry=OuterRef("pk")))
        | Exists(User.favourites.through.objects.filter(user=user, entry=OuterRef("pk")))
    )


def reachable(user: User, entry_id: int) -> bool:
    """Whether the account still follows or chose the entry, which a player needs."""

    return Entry.objects.filter(_reachable(user), pk=entry_id).exists()


def reachable_entry(user: User, entry_id: int) -> Entry:
    """The entry with its feed, if the account still follows or chose it.

    Raises Entry.DoesNotExist otherwise.
    """

    return Entry.objects.select_related("feed").get(_reachable(user), pk=entry_id)


def _locked(user: User, entry_id: int) -> PlaybackState:
    """The account's state of the entry, created when missing and locked until the transaction
    ends. Call it inside `transaction.atomic()`.

    Raises Entry.DoesNotExist for an entry the account cannot reach.
    """

    PlaybackState.objects.bulk_create(
        [PlaybackState(user=user, entry_id=entry_id)], ignore_conflicts=True
    )

    # The check sits in the locking query, so an unsubscribe cannot slip in before it. For an
    # entry out of reach, the exception rolls back the state created above.
    return _reachable_state(user, entry_id, PlaybackState.objects.select_for_update(of=("self",)))


def _reachable_state(
    user: User, entry_id: int, states: QuerySet[PlaybackState] | None = None
) -> PlaybackState:
    """The account's state of an entry it can reach, with the entry and its feed.

    Raises Entry.DoesNotExist for an entry out of reach or without a state.
    """

    reachable = Entry.objects.filter(_reachable(user)).values("pk")
    state = (
        (PlaybackState.objects.all() if states is None else states)
        .select_related("entry__feed")
        .filter(user=user, entry=entry_id, entry__in=reachable)
        .first()
    )
    if state is None:
        raise Entry.DoesNotExist
    return state


def mark(user: User, entry_id: int, status: str) -> PlaybackState:
    """Sets the status by hand, takes the entry out of the queue and ends any player session.

    `heard` keeps the position, `archived` sets the entry aside unheard, `new` returns it to the
    start.
    """

    if status not in (PlaybackStatus.NEW, PlaybackStatus.HEARD, PlaybackStatus.ARCHIVED):
        raise ValueError(status)

    new = status == PlaybackStatus.NEW
    with transaction.atomic():
        state = _locked(user, entry_id)
        ended, before = state.session_id is not None, _seen(state)

        state.status, state.queue_rank = status, None
        state.session_id, state.sequence = None, 0
        state.position = 0 if new else state.position
        state.completed_at = None if new else timezone.now()
        state.save()

        # Only a dock with a session follows a mark.
        if ended:
            live.playback(state)

        _tell(user, state, before)
        return state


def start(user: User, entry_id: int, at: float | None = None) -> PlaybackState:
    """Opens a new player session on the entry and replaces any other.

    Playback starts at `at` when it is a valid position, at 0 when it is not, and without `at`
    at the saved position; a heard entry starts again at 0 and stays heard. As in Castro, a
    started entry goes to the head of the queue unless it is queued already.
    """

    with transaction.atomic():
        store.lock_queue(user.pk)
        state = _locked(user, entry_id)
        before = _seen(state)

        if at is not None:
            state.position = at if valid_position(at) else 0
        else:
            state.position = resume_at(state.status, state.position)

        state.session_id, state.sequence = uuid.uuid4(), 0
        if state.queue_rank is None:
            state.queue_rank = _rank(user, "first")

        state.save()
        live.playback(state)
        _tell(user, state, before)
        return state


def resume_at(status: str, position: float | None) -> float:
    """Where playback resumes: the saved position, or 0 for a heard entry, which plays again."""

    return 0 if status == PlaybackStatus.HEARD else position or 0


def save(user: User, entry_id: int, session: uuid.UUID | None, sample: Sample) -> PlaybackState:
    """Stores a player's sample and derives the status from it.

    Raises StaleSessionError when another session owns the entry or the sample is not newer than
    the stored one. Heard leaves the queue; only `mark()` takes heard back.
    """

    with transaction.atomic():
        state = _owned(user, entry_id, session)
        if sample.sequence <= state.sequence:
            raise StaleSessionError

        before = _seen(state)
        _apply(state, sample)
        state.save()
        _tell(user, state, before)
        return state


def _apply(state: PlaybackState, sample: Sample) -> None:
    state.duration = sample.duration or state.duration

    status = _status(state, sample)
    if status == PlaybackStatus.HEARD:
        state.queue_rank = None
        if state.status != PlaybackStatus.HEARD:
            state.completed_at = timezone.now()
    else:
        state.completed_at = None

    state.position, state.sequence, state.status = sample.position, sample.sequence, status


def _seen(state: PlaybackState) -> tuple[tuple, tuple]:
    """What places the entry in the account's lists, and what its row shows."""

    shown = rows.from_state(state)
    return (state.status, state.queue_rank), (shown.status, shown.percent, shown.time_left)


def _tell(user: User, state: PlaybackState, before: tuple[tuple, tuple]) -> None:
    """Sends the row's progress when it shows something new, and the counts when the lists
    changed.

    The player saves every few seconds; the row changes about once a minute, the lists rarely.
    """

    lists, row = _seen(state)
    if row != before[1]:
        live.progressed(user, rows.from_state(state))
    if lists != before[0]:
        live.changed([user.pk])


def _status(state: PlaybackState, sample: Sample) -> str:
    """Samples never lower heard; the end, or the last minute, is heard."""

    if state.status == PlaybackStatus.HEARD or sample.ended:
        return PlaybackStatus.HEARD

    duration = state.duration
    if duration and sample.position >= max(duration - CREDITS, HEARD_SHARE * duration):
        return PlaybackStatus.HEARD
    if sample.position > 0:
        return PlaybackStatus.IN_PROGRESS
    return state.status


def stop(
    user: User, entry_id: int, session: uuid.UUID | None, sample: Sample | None = None
) -> PlaybackState:
    """Ends the session, after saving the player's last `sample` when it is newer.

    One request carries both, so the sample cannot arrive after the stop. Raises
    StaleSessionError when another session owns the entry.
    """

    with transaction.atomic():
        state = _owned(user, entry_id, session)
        before = _seen(state)
        if sample is not None and sample.sequence > state.sequence:
            _apply(state, sample)

        state.session_id = None
        state.save()
        _tell(user, state, before)
        return state


def _owned(user: User, entry_id: int, session: uuid.UUID | None) -> PlaybackState:
    """The locked state, when `session` owns the entry; else StaleSessionError.

    A stopped entry has no session, which a missing `session` must not match; it raises
    EndedSessionError.
    """

    state = _locked(user, entry_id)
    if session is not None and state.session_id is None:
        raise EndedSessionError(state)
    if session is None or state.session_id != session:
        raise StaleSessionError
    return state


def rejoin(user: User, entry_id: int, session: uuid.UUID) -> PlaybackState:
    """The state a player rejoins after a reload, without a lock.

    Raises Entry.DoesNotExist for an entry out of reach and StaleSessionError when another
    session took over meanwhile.
    """

    state = _reachable_state(user, entry_id)
    if state.session_id != session:
        raise StaleSessionError
    return state


def following(user: User, entry_id: int) -> int | None:
    """The entry after this one in the visible queue; for an entry outside it, its head."""

    rank = _queued(user).filter(entry=entry_id).values_list("queue_rank", flat=True).first()
    later = _queue(user)
    if rank is not None:
        # The queue orders by rank, then by id.
        later = later.filter(
            Q(state_queue_rank__gt=rank) | Q(state_queue_rank=rank, pk__gt=entry_id)
        )
    return later.values_list("pk", flat=True).first()


def enqueue(user: User, entry_id: int, at: Literal["first", "last"]) -> PlaybackState:
    """Adds the entry to the queue, at its head or its end."""

    with transaction.atomic():
        store.lock_queue(user.pk)
        state = _locked(user, entry_id)
        state.queue_rank = _rank(user, at)
        state.save(update_fields=["queue_rank", "updated_at"])
        live.changed([user.pk])
        return state


def dequeue(user: User, entry_id: int) -> PlaybackState:
    """Takes the entry out of the queue."""

    with transaction.atomic():
        state = _locked(user, entry_id)
        state.queue_rank = None
        state.save(update_fields=["queue_rank", "updated_at"])
        live.changed([user.pk])
        return state


def _queued(user: User) -> QuerySet[PlaybackState]:
    """The account's queued states, including those its lists hide."""

    return PlaybackState.objects.filter(user=user, queue_rank__isnull=False)


def _rank(user: User, at: Literal["first", "last"]) -> float:
    ranks = _queued(user).aggregate(first=Min("queue_rank"), last=Max("queue_rank"))
    # A rank may be 0.0, so the checks compare with None.
    if at == "first":
        return (1.0 if ranks["first"] is None else ranks["first"]) - 1.0
    return (0.0 if ranks["last"] is None else ranks["last"]) + 1.0


def _queue(user: User) -> QuerySet[Entry]:
    """The queue list of the library, in its order."""

    return library.filtered(user, Filters(status="queue")).order_by("state_queue_rank", "pk")


def queue(user: User) -> list[int]:
    """The ids of the entries in the account's visible queue, in playback order."""

    return list(_queue(user).values_list("pk", flat=True))


def move(user: User, entry_id: int, index: int) -> PlaybackState:
    """Moves a queued entry to the 0-based `index` of the visible queue; past the end is last.

    The new rank lies between the new neighbours, so other entries keep theirs. When no float
    fits between them, the queue is renumbered first. Raises NotQueuedError for an entry
    outside the queue.
    """

    if index < 0:
        raise ValueError(index)

    others = _queue(user).exclude(pk=entry_id).values_list("state_queue_rank", flat=True)
    with transaction.atomic():
        store.lock_queue(user.pk)
        state = _locked(user, entry_id)
        if state.queue_rank is None:
            raise NotQueuedError

        # Each list() reads the ranks anew; the renumbering changes them.
        rank = _between(list(others.all()), index)
        if rank is None:
            _renumber(user)
            rank = _between(list(others.all()), index)

        state.queue_rank = rank
        state.save(update_fields=["queue_rank", "updated_at"])
        live.changed([user.pk])
        return state


def _between(ranks: Sequence[float], index: int) -> float | None:
    """A rank at `index` among `ranks`, or None when no float fits between the neighbours."""

    index = min(index, len(ranks))
    before = ranks[index - 1] if index else None
    after = ranks[index] if index < len(ranks) else None
    if before is None:
        return 0.0 if after is None else after - 1.0
    if after is None:
        return before + 1.0

    rank = (before + after) / 2
    return rank if before < rank < after else None


def _renumber(user: User) -> None:
    """Gives every queued state a whole-number rank in its current order.

    Hidden states keep their places. A dequeue takes no queue lock, so a state dequeued since
    the read stays out.
    """

    ordered = _queued(user).order_by("queue_rank", "entry").values_list("pk", flat=True)
    for rank, pk in enumerate(list(ordered), 1):
        PlaybackState.objects.filter(pk=pk, queue_rank__isnull=False).update(queue_rank=rank)


def _markable(
    user: User, filters: Filters, *, in_progress: bool, keep: int | None
) -> QuerySet[Entry]:
    entries = library.filtered(user, filters).exclude(
        state_status__in=[PlaybackStatus.HEARD, PlaybackStatus.ARCHIVED]
    )
    if not in_progress:
        entries = entries.exclude(state_status=PlaybackStatus.IN_PROGRESS)
    if keep is not None:
        entries = entries.exclude(pk=keep)
    return entries


def markable(
    user: User, filters: Filters, *, in_progress: bool = True, keep: int | None = None
) -> int:
    """How many entries `mark_all()` would archive with the same arguments."""

    return _markable(user, filters, in_progress=in_progress, keep=keep).count()


def markable_counts(user: User, filters: Filters, *, keep: int | None) -> dict[str, int]:
    """markable() four ways in one query: with and without entries in progress, and with and
    without sparing `keep`, as `count`, `unstarted` and their `_playing` forms with `keep`."""

    kept = ~Q(pk=keep) if keep is not None else Q()
    unstarted = ~Q(state_status=PlaybackStatus.IN_PROGRESS)
    return _markable(user, filters, in_progress=True, keep=None).aggregate(
        count=Count("pk", filter=kept),
        count_playing=Count("pk"),
        unstarted=Count("pk", filter=unstarted & kept),
        unstarted_playing=Count("pk", filter=unstarted),
    )


def mark_all(
    user: User, filters: Filters, *, in_progress: bool = True, keep: int | None = None
) -> int:
    """Archives the unfinished entries of the list `filters` selects; returns how many.

    Heard and archived entries stay. `in_progress=False` spares started entries, and `keep`
    spares one entry, such as the one in the reader's player.
    """

    now = timezone.now()
    entries = _markable(user, filters, in_progress=in_progress, keep=keep)
    with transaction.atomic():
        # Archiving dequeues, so it waits for a running renumber.
        store.lock_queue(user.pk)
        ids = list(entries.values_list("pk", flat=True))
        PlaybackState.objects.bulk_create(
            [
                PlaybackState(
                    user=user, entry_id=pk, status=PlaybackStatus.ARCHIVED, completed_at=now
                )
                for pk in ids
            ],
            update_conflicts=True,
            unique_fields=["user", "entry"],
            update_fields=[
                "status",
                "queue_rank",
                "completed_at",
                "session_id",
                "sequence",
                "updated_at",
            ],
        )

        if ids:
            live.changed([user.pk])

        return len(ids)


def favourite(user: User, entry_id: int, *, starred: bool) -> None:
    """Stars the entry or takes the star off. Raises Entry.DoesNotExist when out of reach."""

    if not Entry.objects.filter(_reachable(user), pk=entry_id).exists():
        raise Entry.DoesNotExist

    # add() fires m2m_changed, whose receiver gives the starred entry a state.
    if starred:
        user.favourites.add(entry_id)
    else:
        user.favourites.remove(entry_id)


def remove_entry(user: User, entry_id: int) -> None:
    """Takes an entry the account saved or starred out of its library; its state stays.

    The star stays when the account follows the feed, which lists the entry anyway. Raises
    Entry.DoesNotExist when nothing was taken out.
    """

    with transaction.atomic():
        saved, _ = User.saved.through.objects.filter(user=user, entry=entry_id).delete()
        followed = Subscription.objects.filter(user=user, feed__entries=entry_id).exists()
        starred = 0
        if not followed:
            stars = User.favourites.through.objects.filter(user=user, entry=entry_id)
            starred, _ = stars.delete()

        if saved + starred == 0:
            raise Entry.DoesNotExist


@dataclass(frozen=True)
class Restored:
    """A state a library transfer brings for an entry; see sikio.transfer.

    `queue` is its place in the exported queue, from 1. `replace` overwrites the state the
    account has, as one a subscription made by the same transfer archived.
    """

    entry_id: int
    status: str
    position: float
    duration: float | None
    completed_at: datetime | None
    queue: int | None
    replace: bool


def restore(user: User, restored: list[Restored]) -> int:
    """Writes the transferred states the account has no use of yet; returns how many.

    A state counts as unused while it is new, at the start and not queued. Queued entries join
    the end of the queue in their exported order. No player session survives.
    """

    with transaction.atomic():
        store.lock_queue(user.pk)
        held = {
            state.entry_id: state
            for state in PlaybackState.objects.select_for_update().filter(
                user=user, entry__in=[each.entry_id for each in restored]
            )
        }
        written = [
            each
            for each in restored
            if each.replace or each.entry_id not in held or _unused(held[each.entry_id])
        ]

        last = _rank(user, "last")
        queued = sorted((each for each in written if each.queue), key=lambda each: each.queue or 0)
        ranks = {each.entry_id: last + n for n, each in enumerate(queued)}

        PlaybackState.objects.bulk_create(
            [
                PlaybackState(
                    user=user,
                    entry_id=each.entry_id,
                    status=each.status,
                    position=each.position,
                    duration=each.duration,
                    completed_at=each.completed_at,
                    queue_rank=ranks.get(each.entry_id),
                    session_id=None,
                    sequence=0,
                )
                for each in written
            ],
            update_conflicts=True,
            unique_fields=["user", "entry"],
            update_fields=[
                "status",
                "position",
                "duration",
                "completed_at",
                "queue_rank",
                "session_id",
                "sequence",
                "updated_at",
            ],
        )

        if written:
            live.changed([user.pk])

        return len(written)


def _unused(state: PlaybackState) -> bool:
    return state.status == PlaybackStatus.NEW and not state.position and state.queue_rank is None
