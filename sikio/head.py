# SPDX-License-Identifier: AGPL-3.0-or-later
"""The list head: the status segments of a feed or tag, and the history's month calendar."""

from dataclasses import dataclass, replace
from datetime import date, timedelta

from django.utils.dates import WEEKDAYS_ABBR
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from sikio import library, paths
from sikio.detail import VIDEO_KINDS
from sikio.library import Filters
from sikio.models import Feed, Subscription, User


@dataclass(frozen=True)
class Segment:
    label: str
    url: str
    active: bool


def segments(user: User, filters: Filters, *, name: str) -> list[Segment]:
    """The lists of a feed or tag: unfinished, finished and all. Elsewhere lists are places."""
    if filters.feed is not None:
        kinds = set(Feed.objects.filter(pk=filters.feed).values_list("kind", flat=True))
    elif filters.tag is not None:
        tagged = Subscription.objects.filter(user=user, tags=filters.tag)
        kinds = set(tagged.values_list("feed__kind", flat=True).distinct().order_by())
    else:
        return []
    videos = {kind in VIDEO_KINDS for kind in kinds}
    if videos == {True}:
        finished = _("Watched")
    elif videos == {False}:
        finished = _("Listened")
    else:
        finished = _("Listened & watched")
    lists = [("open", _("Unfinished")), ("heard", finished), ("", _("All items"))]
    return [
        Segment(
            label,
            paths.library_path(replace(filters, status=status), name=name),
            filters.status == status,
        )
        for status, label in lists
    ]


@dataclass(frozen=True)
class Day:
    date: date
    count: int
    # The day's history, or the whole history for the selected day; empty without items.
    url: str
    selected: bool

    @property
    def dots(self) -> range:
        """One dot for one item, two for two or three, three from four on."""
        return range(1 if self.count == 1 else 2 if self.count <= 3 else 3)

    @property
    def label(self) -> str:
        day = date_format(self.date, "MONTH_DAY_FORMAT")
        return ngettext("%(day)s, %(count)d item", "%(day)s, %(count)d items", self.count) % {
            "day": day,
            "count": self.count,
        }


@dataclass(frozen=True)
class Month:
    first: date
    days: list[Day]
    # The months to step to, as YYYY-MM; None past the reader's current month.
    previous: str
    next: str | None
    # The whole history, while a day is selected.
    clear_url: str

    @property
    def weekdays(self) -> list[str]:
        return [str(WEEKDAYS_ABBR[n]) for n in range(7)]

    @property
    def blanks(self) -> range:
        """Empty cells before the first day; the grid starts on Monday."""
        return range(self.first.weekday())


def calendar(user: User, filters: Filters, *, name: str, shown: date | None, today: date) -> Month:
    """The month of the history that holds `shown`, else the selected day, else `today`.

    No month after `today`'s shows.
    """
    current = today.replace(day=1)
    first = min((shown or filters.day or today).replace(day=1), current)
    following = (first + timedelta(days=31)).replace(day=1)
    heard = library.heard_days(user, filters, first, following)
    whole = paths.library_path(replace(filters, day=None), name=name)
    days = []
    day = first
    while day < following:
        count = heard.get(day, 0)
        selected = day == filters.day
        url = ""
        if count:
            url = whole if selected else paths.library_path(replace(filters, day=day), name=name)
        days.append(Day(day, count, url, selected))
        day += timedelta(days=1)
    return Month(
        first=first,
        days=days,
        previous=f"{(first - timedelta(days=1)):%Y-%m}",
        next=f"{following:%Y-%m}" if first < current else None,
        clear_url=whole if filters.day else "",
    )
