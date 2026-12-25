# SPDX-License-Identifier: AGPL-3.0-or-later
"""The library's URLs: a list, optionally within a feed or tag, and optionally an item.

    /inbox/  /queue/  /history/  /favourites/  /all/
    /feeds/106-some-show/  /feeds/106-some-show/history/  /tags/3-talk/queue/
    /inbox/4056-an-episode/  /feeds/106-some-show/4056-an-episode/

Feeds, tags and items appear as their id and a slug of their title; reading takes the id only.
A feed or tag without a list segment shows its unfinished items. Search and day stay in the query.
"""

from urllib.parse import urlencode

from django.utils.text import slugify

from sikio.library import MAX_ID, Filters
from sikio.models import Entry

# The URL segment of each list. Within a feed or tag, `open` has none.
SEGMENTS = {
    "inbox": "inbox",
    "queue": "queue",
    "heard": "history",
    "favourites": "favourites",
    "": "all",
}
LONGEST_SLUG = 60


class NamedConverter:
    """An id, optionally followed by a dash and a slug, read as the id."""

    regex = r"[1-9][0-9]{0,18}(?:-[a-z0-9-]*)?"

    def to_python(self, value: str) -> int:
        number = int(value.split("-", 1)[0])
        if number > MAX_ID:
            raise ValueError(value)
        return number

    def to_url(self, value: str) -> str:
        return value


class ListConverter:
    """A list's URL segment, read as its status."""

    regex = "|".join(SEGMENTS.values())

    def to_python(self, value: str) -> str:
        return next(status for status, segment in SEGMENTS.items() if segment == value)

    def to_url(self, value: str) -> str:
        return SEGMENTS[value]


def slug(title: str) -> str:
    """A slug of at most LONGEST_SLUG lower-case ASCII letters, digits and dashes."""

    return slugify(title)[:LONGEST_SLUG].strip("-")


def named(pk: int, title: str) -> str:
    """The id, followed by a slug of the title when it has one."""

    return f"{pk}-{tail}" if (tail := slug(title)) else str(pk)


def source_path(feed: int, name: str, *, item: Entry | None = None) -> str:
    """The URL of a feed's unfinished entries, its page in the sidebar, with `item` selected."""

    return library_path(Filters(status="open", feed=feed), name=name, item=item)


def library_path(filters: Filters, *, name: str = "", item: Entry | None = None) -> str:
    """The URL of the list `filters` selects, with `item` selected.

    `name` is the title of the filters' feed or tag, for its slug.
    """

    if filters.feed is not None:
        segments = ["feeds", named(filters.feed, name)]
    elif filters.tag is not None:
        segments = ["tags", named(filters.tag, name)]
    else:
        segments = []
    if not (segments and filters.status == "open"):
        segments.append(SEGMENTS[filters.status])
    if item is not None:
        segments.append(named(item.pk, item.title))

    query = {"q": filters.q, "day": filters.day.isoformat() if filters.day else ""}
    query = {key: value for key, value in query.items() if value}
    path = "/" + "/".join(segments) + "/"
    return f"{path}?{urlencode(query)}" if query else path
