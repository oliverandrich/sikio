# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from sikio import date_groups

# A Wednesday, shortly after midnight in Berlin.
NOW = datetime(2026, 10, 7, 22, 30, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")


def at(day: int, hour: int = 12, month: int = 10) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


class GroupTest(SimpleTestCase):
    def key(self, value: datetime | None, zone: ZoneInfo = BERLIN) -> str:
        return date_groups.group(value, NOW, zone)[0]

    def test_recent_days_and_weeks_have_their_own_groups(self):
        # In Berlin it is Thursday, 8 October; the week began on Monday, 5 October.
        for value, key in [
            (at(8, 0), "today"),
            (at(7, 12), "yesterday"),
            (at(4, 23), "this-week"),
            (at(4, 21), "last-week"),
            (at(28, 12, month=9), "last-week"),
            (at(27, 12, month=9), "2026-09"),
            (at(3, 12, month=1), "2026-01"),
        ]:
            with self.subTest(value.isoformat()):
                self.assertEqual(self.key(value), key)

    def test_the_day_follows_the_readers_time_zone(self):
        self.assertEqual(self.key(at(7, 23)), "today")
        self.assertEqual(self.key(at(7, 23), ZoneInfo("UTC")), "today")
        self.assertEqual(self.key(at(7, 21), ZoneInfo("UTC")), "today")
        self.assertEqual(self.key(at(7, 21)), "yesterday")

    def test_a_future_date_counts_as_today(self):
        self.assertEqual(self.key(at(20)), "today")

    def test_entries_without_a_date_share_a_group(self):
        self.assertEqual(date_groups.group(None, NOW, BERLIN), ("undated", "No date"))

    def test_a_month_is_named_with_its_year(self):
        self.assertEqual(date_groups.group(at(3, month=1), NOW, BERLIN)[1], "January 2026")
