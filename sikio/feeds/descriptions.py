# SPDX-License-Identifier: AGPL-3.0-or-later
"""A YouTube video's description from its watch page, for an entry stored without one.

Entries rebuilt from oEmbed before discovery read the watch page have none. So has one whose
page failed then. Its detail loads the description on first view and keeps it on the entry.
"""

from django.core.cache import cache

from sikio.feeds import discovery, store
from sikio.feeds.parser import excerpt
from sikio.models import DescriptionFormat, Entry, FeedKind

# A failed page waits this long, in seconds.
RETRY_AFTER = 3600
# A page without a description waits longer, so such a video costs no fetch on every view.
EMPTY_AFTER = 30 * 24 * 3600


def pending(entry: Entry) -> bool:
    """Whether the entry is a video without a description that its page was not asked for.

    After an attempt it is not, until RETRY_AFTER has passed.
    """
    if entry.description or not entry.video_id or entry.feed.kind != FeedKind.YOUTUBE:
        return False
    return not cache.get(_tried(entry))


def load(entry: Entry) -> None:
    """Reads the watch page and stores the description on the entry, unless one arrived meanwhile.

    A failed page is not asked again before RETRY_AFTER, one without a description before
    EMPTY_AFTER.
    """
    if not pending(entry):
        return
    try:
        text = discovery.video_page(entry.video_id).description
    except discovery.DiscoveryError:
        cache.add(_tried(entry), True, RETRY_AFTER)
        return
    if not text:
        cache.add(_tried(entry), True, EMPTY_AFTER)
        return
    entry.description = text
    entry.description_format = DescriptionFormat.TEXT
    entry.excerpt = excerpt(text, DescriptionFormat.TEXT)
    entry.search_text = store.search_text(entry)
    fields = ("description", "description_format", "excerpt", "search_text")
    # A refresh may have written a description from the feed meanwhile; that one stays.
    written = Entry.objects.filter(pk=entry.pk, description="").update(
        **{field: getattr(entry, field) for field in fields}
    )
    if not written:
        entry.refresh_from_db(fields=fields)


def _tried(entry: Entry) -> str:
    return f"description-tried:{entry.pk}"
