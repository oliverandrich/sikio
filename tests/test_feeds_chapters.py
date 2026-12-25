# SPDX-License-Identifier: AGPL-3.0-or-later
"""Chapters from show notes and chapters files, in formats found in real feeds."""

import json
from unittest import mock

import httpx2
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from model_bakery import baker

from sikio.feeds import chapters, http
from sikio.models import DescriptionFormat, Entry
from tests.utils import feed_server

HTML = DescriptionFormat.HTML
TEXT = DescriptionFormat.TEXT
CHAPTERS_URL = "https://example.com/chapters.json"


FILE = {"chapters": [{"startTime": 0, "title": "A"}, {"startTime": 60, "title": "B"}]}
FILE_CHAPTERS = [{"at": 0, "title": "A"}, {"at": 60, "title": "B"}]


def at_and_title(found: list[dict]) -> list[tuple[int, str]]:
    return [(chapter["at"], chapter["title"]) for chapter in found]


def titles(found: list[dict]) -> list[str]:
    return [chapter["title"] for chapter in found]


class SplitTest(SimpleTestCase):
    # PeerTube writes HTML: one paragraph, one line per chapter, `m:ss` stamps.
    def test_reads_chapters_from_markup_and_leaves_the_rest_of_the_notes(self):
        notes = (
            "<p>Ständig hört man von Rekorden.</p><p>0:00 Intro<br />1:58 Akkus, LFP &amp; AGM"
            "<br />4:51 Solarpanels<br />18:40 Outro</p><p>Mehr auf ct.de</p>\n"
        )
        found, rest = chapters.split(notes, HTML, 1121)

        self.assertEqual(
            found,
            [
                {"at": 0, "title": "Intro"},
                {"at": 118, "title": "Akkus, LFP & AGM"},
                {"at": 291, "title": "Solarpanels"},
                {"at": 1120, "title": "Outro"},
            ],
        )
        self.assertEqual(rest.strip(), "<p>Ständig hört man von Rekorden.</p><p>Mehr auf ct.de</p>")

    # YouTube writes plain text: `hh:mm:ss` stamps and a dash before the title.
    def test_reads_chapters_from_text_with_hours_and_a_dash(self):
        notes = (
            "Dennis ist zu Gast.\n\n"
            "00:00:08 - Hallo Nora!\n"
            "00:00:42 - Polarisierung und Diskussionskultur\n"
            "00:09:36 - Christian Wolf von TikTok gesperrt\n\n"
            "Mehr: https://ct.de\n"
        )
        found, rest = chapters.split(notes, TEXT, 3600)

        self.assertEqual([chapter["at"] for chapter in found], [8, 42, 576])
        self.assertEqual(found[0]["title"], "Hallo Nora!")
        self.assertNotIn("00:00", rest)
        self.assertIn("Dennis ist zu Gast.", rest)
        self.assertIn("Mehr: https://ct.de", rest)

    # A missing line break leaves a second stamp inside one line.
    def test_a_stamp_with_a_dash_inside_a_line_starts_another_chapter(self):
        notes = (
            "00:00:02 - Hallo!\n00:00:47 - 80er-Ästhetik 00:05:03 - Metas Muse\n00:09:51 - Abgang"
        )
        found, _ = chapters.split(notes, TEXT, None)

        self.assertEqual(
            at_and_title(found),
            [(2, "Hallo!"), (47, "80er-Ästhetik"), (303, "Metas Muse"), (591, "Abgang")],
        )

    def test_a_dash_or_brackets_around_the_stamp_are_read_as_well(self):
        notes = "<p>(0:00) Start<br>[2:10] - Mitte<br>12:34 – Ende</p>"
        found, _ = chapters.split(notes, HTML, None)
        self.assertEqual(at_and_title(found), [(0, "Start"), (130, "Mitte"), (754, "Ende")])

    def test_markup_inside_a_title_leaves_its_text(self):
        notes = "<p>0:00 <b>Intro</b> und mehr<br>1:00 B<br>2:00 C</p>"
        found, _ = chapters.split(notes, HTML, None)
        self.assertEqual(found[0]["title"], "Intro und mehr")

    def test_plain_text_notes_lose_the_whole_chapter_line(self):
        notes = "Vorab.\n0:00 a <b> c\n1:00 B\n2:00 C"
        found, rest = chapters.split(notes, TEXT, None)
        self.assertEqual(found[0]["title"], "a <b> c")
        self.assertEqual(rest, "Vorab.\n")

    def test_plain_text_notes_keep_text_that_looks_like_markup(self):
        notes = "Code: <p></p>\n0:00 A\n1:00 B\n2:00 C"
        _, rest = chapters.split(notes, TEXT, None)
        self.assertEqual(rest, "Code: <p></p>\n")

    # Many podcasts list chapters as `<li>` items. The emptied list is removed.
    def test_chapters_in_a_list_leave_no_empty_items_behind(self):
        notes = "<p>Vorab.</p><ul><li>00:00 A</li><li>01:00 B</li><li>02:00 C</li></ul>"
        found, rest = chapters.split(notes, HTML, None)
        self.assertEqual(len(found), 3)
        self.assertEqual(rest.strip(), "<p>Vorab.</p>")

    def test_the_first_chapter_after_a_heading_or_a_block_is_read_as_well(self):
        for before in ["<h3>Kapitel</h3>", "<div>Kapitel</div>", "<ul><li>x</li></ul>"]:
            with self.subTest(before):
                found, rest = chapters.split(
                    before + "<p>00:00 A<br>01:00 B<br>02:00 C</p>", HTML, None
                )
                self.assertEqual(titles(found), ["A", "B", "C"])
                self.assertNotIn("00:00", rest)

    # Line break detection must not split a character. The last UTF-8 byte of ✅ is 0x85, NEL.
    def test_characters_whose_bytes_resemble_a_line_break_are_left_whole(self):
        notes = "✅ Was am 29. September geschah\n✅ Warum ein Papier\n…und mehr"
        self.assertEqual(chapters.split(notes, TEXT, None), ([], notes))
        self.assertEqual(chapters.split(f"<p>{notes}</p>", HTML, None), ([], f"<p>{notes}</p>"))

    # A chapter list needs at least three ascending stamps within the duration.
    def test_anything_less_than_a_clear_chapter_list_is_left_in_the_notes(self):
        unclear = {
            "two": "0:00 Intro\n5:00 Outro",
            "falling": "0:00 Intro\n9:00 Mitte\n5:00 Outro",
            "repeated": "0:00 Intro\n5:00 Mitte\n5:00 Outro",
            "too long": "0:00 Intro\n5:00 Mitte\n90:00 Outro",
            "a sentence": "Wir treffen uns\n18:30 Uhr am Bahnhof\nund gehen essen.",
        }

        for name, notes in unclear.items():
            with self.subTest(name):
                self.assertEqual(chapters.split(notes, TEXT, 3600), ([], notes))

        self.assertEqual(chapters.split("", HTML, None), ([], ""))


class FromJsonTest(SimpleTestCase):
    # Podcasting 2.0: `startTime` in seconds and `title`; `toc: false` marks a hidden marker.
    def test_reads_a_podcasts_chapters_file(self):
        body = json.dumps(
            {
                "version": "1.2.0",
                "chapters": [
                    {"startTime": 291, "title": "Solar"},
                    {"startTime": 0, "title": " Pferde ", "img": "x"},
                    {"startTime": 118.5, "title": "Akkus"},
                    {"startTime": 200, "title": "versteckt", "toc": False},
                ],
            }
        ).encode()

        self.assertEqual(
            chapters.from_json(body),
            [
                {"at": 0, "title": "Pferde"},
                {"at": 118, "title": "Akkus"},
                {"at": 291, "title": "Solar"},
            ],
        )

    def test_a_file_that_is_not_one_reads_as_no_chapters(self):
        for body in [b"", b"[]", b'{"chapters":"x"}', b"<html>", b"\xff\xfe"]:
            with self.subTest(body):
                self.assertEqual(chapters.from_json(body), [])

    def test_invalid_chapters_are_skipped(self):
        invalid = [
            {"title": "no start"},
            {"startTime": -1, "title": "negative"},
            {"startTime": "10", "title": "a string"},
            {"startTime": True, "title": "a boolean"},
            {"startTime": 1e30, "title": "too late"},
            {"startTime": 10, "title": "  "},
            {"startTime": 10, "title": 5},
            "not an object",
        ]
        body = json.dumps({"chapters": [*invalid, {"startTime": 7, "title": "kept"}]})

        self.assertEqual(chapters.from_json(body.encode()), [{"at": 7, "title": "kept"}])

    def test_infinity_and_nan_are_skipped(self):
        body = b'{"chapters":[{"startTime":Infinity,"title":"a"},{"startTime":NaN,"title":"b"}]}'
        self.assertEqual(chapters.from_json(body), [])

    def test_at_most_500_chapters(self):
        many = [{"startTime": n, "title": str(n)} for n in range(600)]
        found = chapters.from_json(json.dumps({"chapters": many}).encode())
        self.assertEqual(len(found), 500)


class OfTest(SimpleTestCase):
    def test_chapters_from_the_feed_leave_the_notes_whole(self):
        listed = [{"at": 0, "title": "A"}, {"at": 60, "title": "B"}]
        notes = "<p>0:00 X<br>1:00 Y<br>2:00 Z</p>"
        entry = Entry(chapters=listed, description=notes, description_format=HTML)
        self.assertEqual(chapters.of(entry, None), (listed, notes))

    def test_otherwise_the_notes_are_read(self):
        notes = "0:00 X\n1:00 Y\n2:00 Z"
        for stored in (None, [], [{"at": 0, "title": "only one"}]):
            with self.subTest(stored):
                entry = Entry(chapters=stored, description=notes, description_format=TEXT)
                found, rest = chapters.of(entry, None)
                self.assertEqual(titles(found), ["X", "Y", "Z"])
                self.assertEqual(rest.strip(), "")

    def test_the_duration_bounds_chapters_from_the_notes(self):
        notes = "0:00 X\n1:00 Y\n2:00 Z"
        entry = Entry(description=notes, description_format=TEXT)
        self.assertEqual(chapters.of(entry, 90), ([], notes))


class LoadTest(TestCase):
    def setUp(self):
        self.addCleanup(cache.clear)

    def entry(self, **fields) -> Entry:
        return baker.make(Entry, chapters_url=CHAPTERS_URL, **fields)

    def serve(self, entry: Entry, answer):
        requests = []

        def handler(request):
            requests.append(str(request.url))
            return answer(request)

        with feed_server(handler):
            found = chapters.load(entry)

        return found, requests

    def ok(self, _request):
        return httpx2.Response(200, json=FILE)

    def test_fetches_the_file_once_and_keeps_its_chapters_on_the_entry(self):
        entry = self.entry()
        found, requests = self.serve(entry, self.ok)
        expected = FILE_CHAPTERS
        self.assertEqual(found, expected)
        self.assertEqual(requests, [CHAPTERS_URL])

        self.assertEqual(entry.chapters, expected)

        stored = Entry.objects.get(pk=entry.pk)
        self.assertEqual(stored.chapters, expected)

        found, requests = self.serve(stored, self.ok)
        self.assertEqual(found, expected)
        self.assertEqual(requests, [])

    def test_a_file_without_chapters_is_kept_as_an_empty_list(self):
        entry = self.entry()
        found, _ = self.serve(entry, lambda _: httpx2.Response(200, content=b"<html>"))
        self.assertEqual(found, [])
        self.assertEqual(Entry.objects.get(pk=entry.pk).chapters, [])

    def test_a_failed_fetch_is_not_kept(self):
        def refused(request):
            raise httpx2.ConnectError("refused", request=request)

        for name, answer in [("404", lambda _: httpx2.Response(404)), ("refused", refused)]:
            with self.subTest(name):
                entry = self.entry()
                found, _ = self.serve(entry, answer)
                self.assertIsNone(found)
                self.assertIsNone(Entry.objects.get(pk=entry.pk).chapters)

    def test_a_failed_fetch_waits_before_the_next_attempt(self):
        entry = self.entry()
        self.serve(entry, lambda _: httpx2.Response(503))
        found, requests = self.serve(entry, self.ok)
        self.assertIsNone(found)
        self.assertEqual(requests, [])

        cache.clear()
        found, requests = self.serve(entry, self.ok)
        self.assertEqual(found, FILE_CHAPTERS)
        self.assertEqual(requests, [CHAPTERS_URL])

    def test_a_file_above_256_kb_is_refused(self):
        entry = self.entry()
        found, _ = self.serve(entry, lambda _: httpx2.Response(200, content=b" " * 256_001))
        self.assertIsNone(found)

    def test_a_new_chapters_url_from_a_refresh_is_not_overwritten(self):
        entry = self.entry()
        Entry.objects.filter(pk=entry.pk).update(chapters_url="https://example.com/new.json")
        found, _ = self.serve(entry, self.ok)
        self.assertEqual(found, FILE_CHAPTERS)
        self.assertIsNone(Entry.objects.get(pk=entry.pk).chapters)

    def test_an_entry_without_a_chapters_file_needs_no_request(self):
        with mock.patch.object(http, "get") as get:
            self.assertIsNone(chapters.load(baker.make(Entry)))
        get.assert_not_called()

    def test_stored_chapters_need_no_request(self):
        listed = [{"at": 0, "title": "A"}]
        found, requests = self.serve(self.entry(chapters=listed), self.ok)
        self.assertEqual(found, listed)
        self.assertEqual(requests, [])
