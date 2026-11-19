# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime, timedelta

from django.test import SimpleTestCase

from sikio.feeds import schedule

NOW = datetime(2026, 10, 6, 12, tzinfo=UTC)


def after_hours(
    newest_hours_ago: float | None, base_minutes: int = 60, wait: int | None = None
) -> float:
    newest = None if newest_hours_ago is None else NOW - timedelta(hours=newest_hours_ago)
    return (schedule.next_check(NOW, newest, base_minutes, wait) - NOW) / timedelta(hours=1)


class NextCheckTest(SimpleTestCase):
    def test_a_feed_is_checked_after_a_tenth_of_its_newest_entrys_age(self):
        self.assertEqual(after_hours(4 * 24), 9.6)
        self.assertEqual(after_hours(48), 4.8)

    def test_never_more_often_than_the_base_interval(self):
        self.assertEqual(after_hours(10), 1.0)
        self.assertEqual(after_hours(10, 90), 1.5)

    def test_at_least_once_a_day_however_quiet_the_feed(self):
        self.assertEqual(after_hours(90 * 24), 24.0)

    def test_a_base_interval_longer_than_a_day_still_holds(self):
        # The day cap applies before the base minimum.
        self.assertEqual(after_hours(90 * 24, 48 * 60), 48.0)

    def test_a_feed_without_a_usable_date_is_checked_at_the_base_interval(self):
        self.assertEqual(after_hours(None), 1.0)
        self.assertEqual(after_hours(-48), 1.0)

    def test_the_server_may_ask_for_a_longer_wait_not_a_shorter_one(self):
        self.assertEqual(after_hours(10, 60, 3 * 3600), 3.0)
        self.assertEqual(after_hours(4 * 24, 60, 60), 9.6)
        self.assertEqual(after_hours(10, 60, 7 * 24 * 3600), 24.0)
        self.assertEqual(after_hours(10, 48 * 60, 7 * 24 * 3600), 48.0)

    def test_a_wait_in_part_of_a_minute_rounds_up(self):
        self.assertEqual(after_hours(10, 60, 2 * 3600 + 1), 2 + 1 / 60)


class SpreadTest(SimpleTestCase):
    def delays(self, minutes: int) -> list[float]:
        at = NOW + timedelta(minutes=minutes)
        return [(schedule.spread(NOW, at) - at).total_seconds() for _ in range(200)]

    def test_adds_up_to_a_tenth_of_the_wait(self):
        # Feeds imported together would otherwise stay due at the same time.
        hour = self.delays(60)
        self.assertGreaterEqual(min(hour), 0)
        self.assertLessEqual(max(hour), 6 * 60)
        self.assertGreater(len(set(hour)), 1)

    def test_adds_at_most_ten_minutes(self):
        self.assertLessEqual(max(self.delays(24 * 60)), 10 * 60)

    def test_leaves_a_check_that_is_due_now(self):
        self.assertEqual(schedule.spread(NOW, NOW), NOW)
