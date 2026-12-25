# SPDX-License-Identifier: AGPL-3.0-or-later
"""Date groups of library lists: today, yesterday, this week, last week, then one per month.

Days are local to the reader's time zone. Weeks start on Monday.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _


def group(at: datetime | None, now: datetime, zone: ZoneInfo) -> tuple[str, str]:
    """The key and heading of the group that holds `at`, seen at `now`."""

    if at is None:
        return "undated", _("No date")

    day = timezone.localdate(at, zone)
    today = timezone.localdate(now, zone)
    monday = today - timedelta(days=today.weekday())
    if day >= today:
        return "today", _("Today")
    if day == today - timedelta(days=1):
        return "yesterday", _("Yesterday")
    if day >= monday:
        return "this-week", _("This week")
    if day >= monday - timedelta(days=7):
        return "last-week", _("Last week")
    return f"{day:%Y-%m}", date_format(day, "YEAR_MONTH_FORMAT")
