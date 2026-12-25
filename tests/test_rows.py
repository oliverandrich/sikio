# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime, timedelta
from unittest import mock

from model_bakery import baker

from sikio import library, rows
from sikio.library import Filters
from sikio.models import Entry, Feed, FeedKind, PlaybackStatus
from tests.test_library import START, LibraryTestCase, daily


def read(zone: str = "UTC", **params: str) -> Filters:
    return Filters.read(params, zone)


INBOX = read(status="inbox")


class WindowTestCase(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)
        self.items = daily(self.feed, rows.BATCH * 3)

    def at(self, n: int) -> Entry:
        """The n-th entry with the account's annotations, as a view reads a cursor."""

        found = library.entry(self.alice, self.items[n].pk)
        assert found
        return found

    def loaded(self, window: rows.Window) -> list[str]:
        return [entry.title for entry in window.entries]

    def names(self, *numbers: int) -> list[str]:
        return [f"e{n}" for n in numbers]


class BatchTest(WindowTestCase):
    def test_the_first_batch_starts_at_the_top(self):
        window = rows.first(self.alice, INBOX)
        self.assertEqual(self.loaded(window), self.names(*range(rows.BATCH)))
        self.assertEqual((window.above, window.earlier, window.later), (None, False, True))

    def test_a_short_list_has_nothing_below(self):
        Entry.objects.filter(pk__in=[e.pk for e in self.items[rows.BATCH :]]).delete()
        window = rows.first(self.alice, INBOX)
        self.assertEqual(len(window.entries), rows.BATCH)
        self.assertFalse(window.later)

    def test_the_next_batch_follows_its_cursor(self):
        cursor = self.at(rows.BATCH - 1)
        window = rows.following(self.alice, INBOX, cursor)
        self.assertEqual(self.loaded(window), self.names(*range(rows.BATCH, 2 * rows.BATCH)))
        self.assertEqual(window.above, cursor)
        self.assertEqual((window.earlier, window.later), (False, True))

        last = rows.following(self.alice, INBOX, self.at(2 * rows.BATCH - 1))
        self.assertFalse(last.later)

    def test_the_batch_above_stops_at_the_top(self):
        window = rows.preceding(self.alice, INBOX, self.at(rows.BATCH + 3))
        self.assertEqual(self.loaded(window), self.names(*range(3, rows.BATCH + 3)))
        self.assertEqual(window.above, self.items[2])
        self.assertTrue(window.earlier)

        top = rows.preceding(self.alice, INBOX, self.at(rows.BATCH))
        self.assertEqual(self.loaded(top), self.names(*range(rows.BATCH)))
        self.assertEqual((top.above, top.earlier, top.later), (None, False, False))


class AroundTest(WindowTestCase):
    def test_a_deep_item_opens_a_window_around_it(self):
        item = self.at(2 * rows.BATCH)
        window = rows.around(self.alice, INBOX, item)
        expected = range(rows.BATCH, 3 * rows.BATCH)

        self.assertEqual(self.loaded(window), self.names(*expected))
        self.assertEqual(window.above, self.items[rows.BATCH - 1])
        self.assertEqual((window.earlier, window.later), (True, False))

    def test_an_item_near_the_top_opens_the_list_at_the_top(self):
        window = rows.around(self.alice, INBOX, self.at(3))
        self.assertEqual(window.entries[0], self.items[0])
        self.assertEqual((window.above, window.earlier, window.later), (None, False, True))

    def test_an_item_outside_the_list_opens_the_first_batch(self):
        item = self.at(2 * rows.BATCH)
        self.state(self.alice, item, status=PlaybackStatus.HEARD)
        window = rows.around(self.alice, INBOX, item)
        self.assertEqual(window.entries[0], self.items[0])
        self.assertFalse(window.earlier)

    def test_the_queue_loads_every_item_above(self):
        for rank, entry in enumerate(self.items):
            self.state(self.alice, entry, queue_rank=rank)

        queue = read(status="queue")
        item = self.at(2 * rows.BATCH)
        window = rows.around(self.alice, queue, item)

        self.assertEqual(window.entries[0], self.items[0])
        self.assertEqual(len(window.entries), 3 * rows.BATCH)
        self.assertEqual((window.earlier, window.later), (False, False))


class RowsTestCase(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)

    def dated(self, title: str, published: datetime) -> Entry:
        entry = self.episode(title, days=None)
        Entry.objects.filter(pk=entry.pk).update(published_at=published)
        return entry

    def build(self, filters: Filters, *entries: Entry, above: Entry | None = None, **options):
        window = rows.Window(entries=list(entries), above=above)
        now = START + timedelta(days=1)
        with mock.patch("sikio.rows.timezone.now", return_value=now):
            return rows.rows(window, filters, **options)

    def listed(self, title: str) -> Entry:
        return next(e for e in rows.first(self.alice, read()).entries if e.title == title)


class HeadingTest(RowsTestCase):
    def kinds(self, built: list) -> list[str]:
        return [row.key if isinstance(row, rows.Heading) else row.entry.title for row in built]

    def test_a_heading_starts_each_date_group(self):
        self.episode("a", days=1)
        self.episode("b", days=0)
        self.episode("c", days=0)
        self.episode("d", days=None)
        entries = rows.first(self.alice, read()).entries
        built = self.build(read(), *entries)

        self.assertEqual(self.kinds(built), ["today", "a", "yesterday", "c", "b", "undated", "d"])
        self.assertEqual(built[0].id, "group-today")

    def test_a_group_that_began_above_keeps_its_heading_there(self):
        self.episode("a", days=0)
        self.episode("b", days=0)
        self.episode("c", days=-10)
        built = self.build(read(), self.listed("b"), self.listed("c"), above=self.listed("a"))
        self.assertEqual(self.kinds(built), ["b", "2026-08", "c"])

    def test_the_queue_and_one_day_of_history_have_no_headings(self):
        entry = self.episode("a", days=0)
        self.state(self.alice, entry, queue_rank=1)
        queued = rows.first(self.alice, read(status="queue")).entries
        self.assertEqual(self.kinds(self.build(read(status="queue"), *queued)), ["a"])

        day = read(status="heard", day="2026-09-01")
        self.assertEqual(self.kinds(self.build(day, *queued)), ["a"])

    def test_the_history_groups_by_the_day_an_item_was_finished(self):
        entry = self.episode("a", days=-60)
        self.state(
            self.alice, entry, status=PlaybackStatus.HEARD, completed_at=START + timedelta(days=1)
        )
        heard = rows.first(self.alice, read(status="heard")).entries

        self.assertEqual(self.kinds(self.build(read(status="heard"), *heard)), ["today", "a"])

    def test_the_groups_follow_the_readers_time_zone(self):
        # 23:30 UTC is the next day in Berlin, which is today there.
        self.dated("late", datetime(2026, 9, 1, 23, 30, tzinfo=UTC))
        entries = rows.first(self.alice, read()).entries
        self.assertEqual(self.kinds(self.build(read(), *entries))[0], "yesterday")
        berlin = read("Europe/Berlin")
        self.assertEqual(self.kinds(self.build(berlin, *entries))[0], "today")


class ItemTest(RowsTestCase):
    def item(self, filters: Filters | None = None, **options) -> rows.Item:
        filters = filters or read()
        built = self.build(filters, self.listed("a"), **options)
        return next(row for row in built if isinstance(row, rows.Item))

    def test_an_item_links_into_its_list_and_marks_the_selection(self):
        entry = self.episode("a", days=0)
        feed_list = read(status="open", feed=str(self.feed.pk))
        item = self.item(feed_list, name="Small Hours")

        self.assertEqual(item.url, f"/feeds/{self.feed.pk}-small-hours/{entry.pk}-a/")
        self.assertFalse(item.selected)
        self.assertTrue(self.item(selected=entry.pk).selected)
        self.assertEqual(item.id, f"entries-{entry.pk}")

    def test_a_new_item_shows_its_length(self):
        self.episode("a", duration=3725)
        item = self.item()

        self.assertEqual(item.status, PlaybackStatus.NEW)
        self.assertEqual(item.status_label, "New")
        self.assertEqual(item.runtime, "1:02:05")
        self.assertIsNone(item.percent)

    def test_an_item_in_progress_shows_the_time_left_and_its_progress(self):
        entry = self.episode("a", duration=600)
        # The player's measured duration takes precedence over the feed's.
        self.state(
            self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=241, duration=1200
        )
        item = self.item()

        self.assertEqual(item.runtime, "20:00")
        self.assertEqual(item.time_left, "16 min left")
        self.assertEqual(item.percent, 20)

    def test_an_item_past_its_length_shows_its_status(self):
        entry = self.episode("a", duration=60)
        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=90)
        item = self.item()
        self.assertEqual(item.time_left, "In progress")
        self.assertEqual(item.percent, 100)

    def test_an_item_without_a_length_shows_no_runtime(self):
        entry = self.episode("a", duration=None)
        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=90)
        item = self.item()

        self.assertIsNone(item.runtime)
        self.assertEqual(item.time_left, "In progress")
        self.assertIsNone(item.percent)

    def test_the_medium_and_date_describe_the_item(self):
        tube = baker.make(Feed, kind=FeedKind.YOUTUBE, url="https://example.org/yt.xml")
        self.subscribe(self.alice, tube)
        self.episode("a", days=0, feed=tube, video_id="abc")
        item = self.item()

        self.assertEqual(item.medium, "YouTube")
        self.assertEqual(item.date, "September 1")
        self.assertIn("/pictures/", item.picture)

    def test_a_date_of_another_year_carries_the_year(self):
        self.dated("a", datetime(2025, 3, 4, tzinfo=UTC))
        self.assertEqual(self.item().date, "03/04/2025")

    def test_an_undated_item_has_no_date(self):
        self.episode("a", days=None)
        self.assertEqual(self.item().date, "")

    def test_the_date_follows_the_readers_time_zone(self):
        self.dated("a", datetime(2026, 9, 1, 23, 30, tzinfo=UTC))
        self.assertEqual(self.item(read("Asia/Tokyo")).date, "September 2")
