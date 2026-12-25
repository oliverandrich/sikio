# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, date, datetime

from model_bakery import baker

from sikio import head, library
from sikio.library import Filters
from sikio.models import Feed, FeedKind, PlaybackStatus, Tag
from tests.test_library import LibraryTestCase


def read(zone: str = "UTC", **params: str) -> Filters:
    return Filters.read(params, zone)


class CalendarTest(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)
        for day, count in ((7, 1), (8, 2), (9, 5), (10, 3)):
            for n in range(count):
                entry = self.episode(f"{day}-{n}")
                at = datetime(2026, 10, day, 12, tzinfo=UTC)
                self.state(self.alice, entry, status=PlaybackStatus.HEARD, completed_at=at)

    def month(self, filters: Filters, shown: date | None = None) -> head.Month:
        return head.calendar(self.alice, filters, name="", shown=shown, today=date(2026, 11, 3))

    def test_a_month_starts_on_monday_and_marks_heard_days(self):
        month = self.month(read(status="heard"), date(2026, 10, 1))
        self.assertEqual(month.weekdays[0], "Mon")
        # 1 October 2026 is a Thursday.
        self.assertEqual(len(month.blanks), 3)
        self.assertEqual(len(month.days), 31)

        heard = {d.date.day: (d.count, len(d.dots), d.url) for d in month.days if d.count}
        self.assertEqual(
            heard,
            {
                7: (1, 1, "/history/?day=2026-10-07"),
                8: (2, 2, "/history/?day=2026-10-08"),
                9: (5, 3, "/history/?day=2026-10-09"),
                10: (3, 2, "/history/?day=2026-10-10"),
            },
        )

    def test_the_selected_day_links_back_to_the_whole_history(self):
        month = self.month(read(status="heard", day="2026-10-08"))
        self.assertEqual(month.first, date(2026, 10, 1))
        selected = next(day for day in month.days if day.selected)
        self.assertEqual((selected.date.day, selected.url), (8, "/history/"))
        self.assertEqual(month.clear_url, "/history/")

    def test_the_months_step_back_and_stop_at_this_month(self):
        october = self.month(read(status="heard"), date(2026, 10, 1))
        self.assertEqual(october.previous, "2026-09")
        self.assertEqual(october.next, "2026-11")

        november = self.month(read(status="heard"))
        self.assertEqual(november.first, date(2026, 11, 1))
        self.assertIsNone(november.next)

        future = self.month(read(status="heard"), date(2027, 3, 1))
        self.assertEqual(future.first, date(2026, 11, 1))

    def test_a_day_says_how_many_items_it_holds(self):
        month = self.month(read(status="heard"), date(2026, 10, 1))
        self.assertEqual(month.days[8].label, "October 9, 5 items")
        self.assertEqual(month.days[6].label, "October 7, 1 item")


class SegmentsTest(LibraryTestCase):
    def labels(self, filters: Filters) -> list[tuple[str, str, bool]]:
        place = library.place(self.alice, filters) or library.Place("")
        return [(s.label, s.url, s.active) for s in head.segments(self.alice, filters, place)]

    def test_a_podcast_offers_unfinished_listened_and_all(self):
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.PODCAST)
        self.subscribe(self.alice)
        feed = self.feed.pk

        self.assertEqual(
            self.labels(read(feed=str(feed), status="heard")),
            [
                ("Unfinished", f"/feeds/{feed}-small-hours/", False),
                ("Listened", f"/feeds/{feed}-small-hours/history/", True),
                ("All items", f"/feeds/{feed}-small-hours/all/", False),
            ],
        )

    def test_videos_are_watched_and_a_mixed_tag_names_both(self):
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)
        tube = self.subscribe(self.alice)
        self.assertEqual(self.labels(read(feed=str(self.feed.pk)))[1][0], "Watched")

        tag = baker.make(Tag, user=self.alice, name="Talk")
        tube.tags.add(tag)
        pod = baker.make(Feed, kind=FeedKind.PODCAST, url="https://example.org/p.xml")
        self.subscribe(self.alice, pod).tags.add(tag)
        self.assertEqual(self.labels(read(tag=str(tag.pk)))[1][0], "Listened & watched")

    def test_lists_outside_a_feed_or_tag_have_none(self):
        self.assertEqual(
            head.segments(self.alice, read(status="inbox"), library.Place("Inbox")), []
        )
