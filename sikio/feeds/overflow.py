# SPDX-License-Identifier: AGPL-3.0-or-later
"""The items of an import that a DjangoTV feed left out.

The feed of a conference, podcast or meetup holds the newest 20 items, while an import can bring
more. store() notes on the feed when that may have happened. The task tasks.read_overflow then
reads the feeds of the years, which hold every item of a year.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from django.utils import timezone

from sikio.feeds import http, refresh, store
from sikio.models import Entry, Feed

# A video's page is /videos/<channel>/<year>/<title>/, its year's feed beside it at feed/.
VIDEO_PAGE = re.compile(r"\A(https://[^/]+/videos/[^/]+/)(\d{4})/")
# Every poll repeats the search while a year's feed fails, for this long.
GIVE_UP_AFTER = timedelta(days=7)
# A year without videos answers 404.
PERMANENT = "gone"
# The years' feeds are asked this many at once, and all within this many seconds.
AT_ONCE = 4
SECONDS = 50


def search(feed: Feed) -> None:
    """Stores the items newer than the feed's `overflow_after`, if a search is open."""

    if feed.overflow_after is None or feed.overflow_at is None:
        return

    # The threads only fetch; the database is used here.
    with http.deadline(SECONDS), ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        years = _year_feeds(feed, feed.overflow_after)
        answers = list(pool.map(http.in_context(refresh.poll), years))

    found = [
        entry
        for polled in answers
        if polled.feed
        for entry in polled.feed.entries
        # Older ones were left out when the feed was first stored, and stay out.
        if entry.published_at and entry.published_at > feed.overflow_after
    ]
    failed = any(polled.error and polled.error != PERMANENT for polled in answers)
    expired = timezone.now() - feed.overflow_at > GIVE_UP_AFTER
    store.store_overflow(feed, found, done=expired or not failed)


def _year_feeds(feed: Feed, after: datetime) -> list[str]:
    """The feeds of every year since `after`, of each channel the feed's items belong to."""

    pages = Entry.objects.filter(feed=feed).values_list("page_url", flat=True)
    named = {(match[1], int(match[2])) for page in pages if (match := VIDEO_PAGE.match(page))}

    # A talk of one year can be published in the next. An import can also bring an older year,
    # which only the listed items' pages name.
    years = range(after.year - 1, timezone.now().year + 1)
    named |= {(channel, year) for channel, _year in named for year in years}
    return [f"{channel}{year}/feed/" for channel, year in sorted(named, reverse=True)]
