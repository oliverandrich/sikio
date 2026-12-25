# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime

import httpx2
from django.core.cache import cache
from model_bakery import baker

from sikio import detail, library, pictures
from sikio.library import Filters
from sikio.models import Entry, Feed, FeedKind, PlaybackStatus
from tests.test_library import LibraryTestCase
from tests.utils import feed_server

UTC_FILTERS = Filters.read({}, "UTC")
LISTED = "<p>Intro</p><p>0:00 Start</p><p>1:00 Middle</p><p>2:00 End</p>"


class DetailTestCase(LibraryTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.PODCAST)
        self.subscribe(self.alice)

    def read(
        self, entry: Entry, filters: Filters = UTC_FILTERS, *, fetch: bool = False
    ) -> detail.Detail:
        found = library.entry(self.alice, entry.pk)
        assert found
        return detail.read(found, filters, fetch=fetch)


class ChaptersAndNotesTest(DetailTestCase):
    def test_chapters_listed_in_the_notes_leave_them(self):
        shown = self.read(self.episode("a", description=LISTED, duration=600))

        self.assertEqual(
            [(c["time"], c["title"]) for c in shown.chapters],
            [("0:00", "Start"), ("1:00", "Middle"), ("2:00", "End")],
        )
        self.assertEqual(shown.notes, "<p>Intro</p>")

    def test_chapters_of_the_feed_keep_the_notes_whole(self):
        chapters = [{"at": 0, "title": "One"}, {"at": 90, "title": "Two"}]
        shown = self.read(self.episode("a", description=LISTED, chapters=chapters))
        self.assertEqual([c["title"] for c in shown.chapters], ["One", "Two"])
        self.assertIn("Middle", shown.notes or "")

    def test_a_chapters_file_waits_for_its_own_request(self):
        # The test runner refuses every network request, so a fetch here would fail the test.
        shown = self.read(self.episode("a", chapters_url="https://example.org/c.json"))
        self.assertTrue(shown.pending)
        self.assertEqual(shown.chapters, [])

    def test_a_chapters_file_loads_when_asked(self):
        body = b'{"chapters": [{"startTime": 0, "title": "A"}, {"startTime": 75, "title": "B"}]}'
        entry = self.episode("a", chapters_url="https://example.org/c.json")
        with feed_server(lambda request: httpx2.Response(200, content=body)):
            shown = self.read(entry, fetch=True)
        self.assertEqual([c["time"] for c in shown.chapters], ["0:00", "1:15"])
        self.assertFalse(shown.pending)

        entry.refresh_from_db()
        self.assertEqual(len(entry.chapters or []), 2)

    def test_a_failed_chapters_file_is_not_pending(self):
        entry = self.episode("a", chapters_url="https://example.org/c.json")
        with feed_server(lambda request: httpx2.Response(404)):
            self.assertFalse(self.read(entry, fetch=True).pending)
        self.assertFalse(self.read(entry).pending)

    def test_the_current_chapter_follows_the_position(self):
        entry = self.episode("a", description=LISTED, duration=600)
        self.assertIsNone(self.read(entry).current)

        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=59)
        self.assertEqual(self.read(entry).current, 0)

        self.state(self.alice, entry, status=PlaybackStatus.IN_PROGRESS, position=60)
        self.assertEqual(self.read(entry).current, 1)

    def test_an_item_without_notes_has_none(self):
        self.assertIsNone(self.read(self.episode("a", description="")).notes)

    def test_text_notes_render_as_text(self):
        shown = self.read(self.episode("a", description="a <b>", description_format="text"))
        self.assertEqual(shown.notes, "<p>a &lt;b&gt;</p>")


class HeadTest(DetailTestCase):
    def test_the_original_is_the_page_or_the_video(self):
        page = self.read(self.episode("a", page_url="https://example.org/1"))
        self.assertEqual(page.original, ("https://example.org/1", "Open episode page"))
        self.assertIsNone(self.read(self.episode("b")).original)

        tube = baker.make(Feed, kind=FeedKind.YOUTUBE, url="https://example.org/yt.xml")
        self.subscribe(self.alice, tube)
        video = self.read(self.episode("c", feed=tube, video_id="abc"))
        self.assertEqual(video.original, ("https://www.youtube.com/watch?v=abc", "Open on YouTube"))

    def test_the_source_shows_its_icon_or_initial(self):
        shown = self.read(self.episode("a"))
        self.assertEqual(shown.icon, "")

        Feed.objects.filter(pk=self.feed.pk).update(icon_url="https://example.org/i.png")
        self.assertEqual(
            self.read(self.episode("b")).icon, pictures.url(["https://example.org/i.png"])
        )

    def test_the_date_is_written_out_in_the_readers_zone(self):
        entry = self.episode("a", days=None)
        Entry.objects.filter(pk=entry.pk).update(
            published_at=datetime(2026, 9, 1, 23, 30, tzinfo=UTC)
        )
        tokyo = Filters.read({}, "Asia/Tokyo")

        self.assertEqual(self.read(entry, tokyo).date, "Sept. 2, 2026")
        # Phones show the short form.
        self.assertEqual(self.read(entry, tokyo).short_date, "09/02/2026")
        self.assertEqual(self.read(self.episode("b", days=None)).date, "")
        self.assertEqual(self.read(self.episode("c", days=None)).short_date, "")

    def test_a_queued_item_says_so(self):
        entry = self.episode("a")
        self.assertFalse(self.read(entry).queued)
        self.state(self.alice, entry, queue_rank=1)
        self.assertTrue(self.read(entry).queued)
