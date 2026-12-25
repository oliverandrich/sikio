# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase

from sikio.feeds.search_rank import score


class ScoreTest(SimpleTestCase):
    def test_an_exact_title_beats_a_prefix_a_word_a_substring_and_a_fuzzy_match(self):
        titles = [
            "MAITHINK X",
            "Maithink X – die Show",
            "Das Beste aus Maithink X",
            "Maithink Xtra",
            "Maithunk",
        ]
        scores = [score("maithink x", title) for title in titles]

        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertEqual(len(set(scores)), len(scores))

    def test_case_diacritics_and_punctuation_do_not_matter(self):
        self.assertEqual(score("Maithink X", "maithink-x"), 1.0)
        self.assertEqual(score("tagesschau", "Tagesschäu"), 1.0)

    def test_a_misspelt_term_still_finds_its_title_before_unrelated_ones(self):
        self.assertGreater(
            score("Maythink", "MAITHINK X"), score("Maythink", "The Matthew Dark Show")
        )
        self.assertGreater(
            score("Maythink", "The Matthew Dark Show"), score("Maythink", "Bible Race")
        )

    def test_the_origins_name_counts_below_the_title(self):
        by_origin = score("maithink x", "Warum Klimaschutz wirkt", "MAITHINK X")
        self.assertGreater(by_origin, score("maithink x", "Warum Klimaschutz wirkt"))
        self.assertLess(by_origin, score("maithink x", "MAITHINK X"))
        # An exact origin stays below a title that starts with the term.
        self.assertLess(by_origin, score("maithink x", "Maithink X – die Show"))

    def test_an_empty_term_or_title_scores_nothing(self):
        self.assertEqual(score("", "MAITHINK X"), 0.0)
        self.assertEqual(score("--", "MAITHINK X"), 0.0)
        self.assertEqual(score("maithink", ""), 0.0)
