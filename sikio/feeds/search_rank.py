# SPDX-License-Identifier: AGPL-3.0-or-later
"""How well a search hit's title matches the search term, from 0.0 to 1.0.

The search indexes rank by measures that cannot be compared, so the add page orders their hits
by this score. Case, diacritics and punctuation are ignored. An exact title scores 1.0, ahead of
a title that starts with the term, contains it as words or as a substring. Any other title
scores below 0.6 by its Jaro similarity to the term, so a misspelt term still finds its title.
Jaro, not difflib's ratio, keeps the scores of Sikio's Elixir version.
"""

import re
import unicodedata

# A hit found by its podcast's or channel's name ranks below one whose title starts with the term.
ORIGIN_WEIGHT = 0.85
# A fuzzy match ranks below every literal one.
FUZZY_WEIGHT = 0.6
APART = re.compile(r"[\W_]+")


def score(term: str, title: str, origin: str = "") -> float:
    """The score of a hit's title, or of its origin's name when that matches better."""

    term = normalized(term)
    titled = _matched(term, normalized(title))
    if not origin:
        return titled
    return max(titled, ORIGIN_WEIGHT * _matched(term, normalized(origin)))


def normalized(text: str) -> str:
    """Lower case without diacritics, with every run of other characters as one space."""

    decomposed = unicodedata.normalize("NFD", text)
    bare = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return APART.sub(" ", bare.lower()).strip()


def _matched(term: str, text: str) -> float:
    if not term or not text:
        return 0.0
    if term == text:
        return 1.0
    if text.startswith(term + " "):
        return 0.9
    if f" {term} " in f" {text} ":
        return 0.8
    if term in text:
        return 0.7
    return FUZZY_WEIGHT * _fuzzy(term, text)


def _fuzzy(term: str, text: str) -> float:
    """The best Jaro similarity between the term and any run of as many words in the text."""

    size = len(term.split(" "))
    words = text.split(" ")
    runs = [" ".join(words[at : at + size]) for at in range(len(words) - size + 1)]
    return max((_jaro(term, run) for run in runs), default=_jaro(term, text))


def _jaro(a: str, b: str) -> float:
    """The Jaro similarity of two strings, from 0.0 to 1.0."""

    if a == b:
        return 1.0
    if not a or not b:
        return 0.0

    reach = max(max(len(a), len(b)) // 2 - 1, 0)
    taken = [False] * len(b)
    matches_a = []
    for i, char in enumerate(a):
        for j in range(max(0, i - reach), min(len(b), i + reach + 1)):
            if not taken[j] and b[j] == char:
                taken[j] = True
                matches_a.append(char)
                break

    if not matches_a:
        return 0.0

    matches_b = [char for j, char in enumerate(b) if taken[j]]
    transpositions = sum(x != y for x, y in zip(matches_a, matches_b, strict=True)) / 2
    m = len(matches_a)
    return (m / len(a) + m / len(b) + (m - transpositions) / m) / 3
