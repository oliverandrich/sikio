# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase

from sikio.face import Face

CHAPTERS = [
    {"at": 0, "title": "Intro"},
    {"at": 60, "title": "News"},
    {"at": 300, "title": "Talk"},
    {"at": 900, "title": "After the end"},
]


class FaceTest(SimpleTestCase):
    def test_the_times_show_the_position_and_what_is_left(self):
        face = Face(position=65, length=3700)
        self.assertEqual((face.position, face.elapsed, face.left), (65, "1:05", "−1:00:35"))
        self.assertAlmostEqual(face.share, 65 / 3700)

    def test_without_a_length_nothing_is_left_and_the_bar_ends_at_the_position(self):
        face = Face(position=30, length=None)
        self.assertEqual((face.left, face.share, face.seek_end), ("", 0, 30))

    def test_the_share_stops_at_the_end(self):
        self.assertEqual(Face(position=500, length=400).share, 1)

    def test_marks_lie_between_start_and_end_and_know_whether_they_were_played(self):
        marks = Face(position=120, length=600, chapters=CHAPTERS).marks

        self.assertEqual(
            [(mark.at, mark.share, mark.played, mark.shown) for mark in marks],
            [
                (0, 0, True, False),
                (60, 0.1, True, True),
                (300, 0.5, False, True),
                (900, None, False, False),
            ],
        )

    def test_without_a_length_no_mark_shows(self):
        marks = Face(position=0, length=None, chapters=CHAPTERS).marks
        self.assertFalse(any(mark.shown for mark in marks))

    def test_the_chapter_is_the_last_one_begun(self):
        self.assertEqual(Face(position=59, length=600, chapters=CHAPTERS).chapter, "Intro")
        self.assertEqual(Face(position=60, length=600, chapters=CHAPTERS).chapter, "News")
        self.assertEqual(Face(position=10, length=600).chapter, "")
