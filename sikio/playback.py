# SPDX-License-Identifier: AGPL-3.0-or-later
"""An account's playback states: marks, the queue and stars.

Each change holds a row lock on the state for its transaction. A change of queue rank takes the
queue lock first, `store.lock_queue()`. Every path takes the two locks in this order, which
prevents deadlocks.
"""

from collections.abc import Sequence
from typing import Literal

from django.db import transaction
from django.db.models import Exists, Max, Min, OuterRef, Q, QuerySet
from django.utils import timezone

from sikio import library
from sikio.feeds import store
from sikio.library import Filters
from sikio.models import Entry, PlaybackState, PlaybackStatus, Subscription, User


class NotQueuedError(Exception):
    """The entry is not in the account's queue."""


def _reachable(user: User) -> Q:
    """Entries the account follows or chose. Unlike the lists, hidden Shorts count."""
    return Q(
        Exists(Subscription.objects.filter(user=user, feed=OuterRef("feed")))
        | Exists(User.saved.through.objects.filter(user=user, entry=OuterRef("pk")))
        | Exists(User.favourites.through.objects.filter(user=user, entry=OuterRef("pk")))
    )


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
    reachable = Entry.objects.filter(_reachable(user)).values("pk")
    state = (
        PlaybackState.objects.select_for_update(of=("self",))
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
        state.status, state.queue_rank = status, None
        state.session_id, state.sequence = None, 0
        state.position = 0 if new else state.position
        state.completed_at = None if new else timezone.now()
        state.save()
        return state


def enqueue(user: User, entry_id: int, at: Literal["first", "last"]) -> PlaybackState:
    """Adds the entry to the queue, at its head or its end."""
    with transaction.atomic():
        store.lock_queue(user.pk)
        state = _locked(user, entry_id)
        state.queue_rank = _rank(user, at)
        state.save(update_fields=["queue_rank", "updated_at"])
        return state


def dequeue(user: User, entry_id: int) -> PlaybackState:
    """Takes the entry out of the queue."""
    with transaction.atomic():
        state = _locked(user, entry_id)
        state.queue_rank = None
        state.save(update_fields=["queue_rank", "updated_at"])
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
        return len(ids)


def favourite(user: User, entry_id: int, *, starred: bool) -> None:
    """Stars the entry or takes the star off. Raises Entry.DoesNotExist when out of reach."""
    if not Entry.objects.filter(_reachable(user), pk=entry_id).exists():
        raise Entry.DoesNotExist
    stars = User.favourites.through.objects
    if starred:
        stars.bulk_create([stars.model(user=user, entry_id=entry_id)], ignore_conflicts=True)
    else:
        stars.filter(user=user, entry=entry_id).delete()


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
