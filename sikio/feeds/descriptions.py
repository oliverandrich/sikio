# SPDX-License-Identifier: AGPL-3.0-or-later
"""A YouTube video's description and date from its watch page, for an entry stored without them.

Entries rebuilt from oEmbed before discovery read the watch page have neither. So has one whose
page failed then. Its detail loads the page on first view and keeps what it states on the entry.
"""

from django.core.cache import cache

from sikio.feeds import discovery, store
from sikio.feeds.parser import excerpt
from sikio.models import DescriptionFormat, Entry, FeedKind

# A failed page waits this long, in seconds.
RETRY_AFTER = 3600
# A read page waits longer, so a video its page leaves undated costs no fetch on every view.
EMPTY_AFTER = 30 * 24 * 3600


def pending(entry: Entry) -> bool:
    """Whether the entry is a video without a description or a date whose page was not asked.

    After an attempt it is not, until RETRY_AFTER or EMPTY_AFTER has passed.
    """

    if entry.description and entry.published_at:
        return False
    if not entry.video_id or entry.feed.kind != FeedKind.YOUTUBE:
        return False
    return not cache.get(_tried(entry))


def load(entry: Entry) -> None:
    """Reads the watch page and stores its description and date where the entry has none.

    A failed page is not asked again before RETRY_AFTER, a read one before EMPTY_AFTER.
    """

    if not pending(entry):
        return

    try:
        page = discovery.video_page(entry.video_id)
    except discovery.DiscoveryError:
        cache.add(_tried(entry), True, RETRY_AFTER)
        return

    cache.add(_tried(entry), True, EMPTY_AFTER)

    if page.description and not entry.description:
        entry.description = page.description
        entry.description_format = DescriptionFormat.TEXT
        entry.excerpt = excerpt(page.description, DescriptionFormat.TEXT)
        entry.search_text = store.search_text(entry)
        fields = ("description", "description_format", "excerpt", "search_text")
        _write_unset(entry, fields, description="")
    if page.published_at and not entry.published_at:
        entry.published_at = page.published_at
        _write_unset(entry, ("published_at",), published_at=None)


def _write_unset(entry: Entry, fields: tuple[str, ...], **unset) -> None:
    """Stores `fields` while the row matches `unset`; a value a refresh wrote meanwhile stays."""

    written = Entry.objects.filter(pk=entry.pk, **unset).update(
        **{field: getattr(entry, field) for field in fields}
    )
    if not written:
        entry.refresh_from_db(fields=fields)


def _tried(entry: Entry) -> str:
    return f"description-tried:{entry.pk}"
