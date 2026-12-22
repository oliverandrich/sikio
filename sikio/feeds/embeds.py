# SPDX-License-Identifier: AGPL-3.0-or-later
"""The YouTube video of an entry whose feed names only the video's page, as DjangoTV's does.

The task tasks.read_embeds reads the pages of new entries. An entry played before that has its
page read by the start.
"""

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor

from django.core.cache import cache
from django.db.models import IntegerField, Value
from django.db.models.functions import Coalesce

from sikio.feeds import discovery
from sikio.models import PAGE_KINDS, Entry, Feed, PlaybackState
from sikio.signals import library_changed

# A failed page waits this long, in seconds, before the task asks it again.
RETRY_AFTER = 3600
# A page that names no YouTube video waits longer.
EMPTY_AFTER = 30 * 24 * 3600
# Pages one task reads, and how many at once.
MAX_PAGES = 100
AT_ONCE = 4


def waiting(feed: Feed) -> list[Entry]:
    """The feed's entries whose page is due to be read, the newest first.

    After an attempt an entry is not, until RETRY_AFTER or EMPTY_AFTER has passed.
    """
    if feed.kind not in PAGE_KINDS:
        return []
    entries = Entry.objects.filter(feed=feed, video_id="").exclude(page_url="")
    found = {_tried(entry): entry for entry in entries.order_by("-published_at", "-pk")}
    tried = cache.get_many(found)
    return [entry for key, entry in found.items() if key not in tried]


def load(entry: Entry) -> None:
    """Reads the entry's page and stores its video, even after a failed attempt.

    Does nothing for an entry with a video, or one whose feed names more than the page.
    Raises DiscoveryError when the page cannot be read or names no YouTube video.
    """
    if entry.video_id or entry.feed.kind not in PAGE_KINDS:
        return
    found = _read(entry)
    if isinstance(found, discovery.DiscoveryError):
        _wait(entry, found)
        raise found
    _keep(entry, found)


def load_all(feed: Feed) -> None:
    """Reads the pages of the feed's entries that wait for it, the newest first."""
    entries = waiting(feed)[:MAX_PAGES]
    # The threads only fetch; the database and the cache are used here.
    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        answers = list(zip(entries, pool.map(_read, entries), strict=True))
    # The videos first, so they are stored before any second attempt.
    answers.sort(key=lambda answer: _failed(answer[1]))
    kept = []
    again = False
    for entry, found in answers:
        if again and _failed(found):
            # Pages read at once share the line, so one that failed gets a second attempt alone.
            # The first of these to fail ends them.
            found = _read(entry)
            again = not _failed(found)
        if isinstance(found, discovery.DiscoveryError):
            _wait(entry, found)
        else:
            _keep(entry, found)
            kept.append(entry.pk)
            again = True
    _tell(kept)


def _read(entry: Entry) -> discovery.Embed | discovery.DiscoveryError:
    try:
        return discovery.embedded(entry.page_url)
    except discovery.DiscoveryError as error:
        return error


def _failed(found: discovery.Embed | discovery.DiscoveryError) -> bool:
    """Whether the page may answer later."""
    return isinstance(found, discovery.DiscoveryError) and found.reason == "unavailable"


def _keep(entry: Entry, found: discovery.Embed) -> None:
    entry.video_id = found.video_id
    entry.duration = entry.duration or found.duration
    Entry.objects.filter(pk=entry.pk).update(
        video_id=found.video_id,
        duration=Coalesce("duration", Value(found.duration, IntegerField())),
    )


def _wait(entry: Entry, error: discovery.DiscoveryError) -> None:
    wait = RETRY_AFTER if _failed(error) else EMPTY_AFTER
    cache.set(_tried(entry), True, wait)


def _tell(entry_ids: Iterable[int]) -> None:
    """Loads the pages of the accounts that hold the entries again, for picture and length."""
    holders = PlaybackState.objects.filter(entry__in=entry_ids).values_list("user", flat=True)
    if users := list(holders.distinct()):
        library_changed.send(sender=load_all, users=users)


def _tried(entry: Entry) -> str:
    return f"embed-tried:{entry.pk}"
