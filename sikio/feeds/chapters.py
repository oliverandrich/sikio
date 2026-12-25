# SPDX-License-Identifier: AGPL-3.0-or-later
"""An entry's chapters: from its feed, its chapters file or its show notes.

Few feeds carry chapters as data, but many publishers list them in the notes: one timestamp and
title per line. `split()` reads them from the stored notes on each render, so parser improvements
apply to existing entries.
"""

import hashlib
import json
import re

from django.core.cache import cache

from sikio.feeds import http, parser
from sikio.models import DescriptionFormat, Entry

# A chapters file larger than this is refused.
MAX_BYTES = 256_000
# The file loads while a page waits for it.
FETCH_TIMEOUT = 10
# A failed fetch waits this long, in seconds, so no render waits for a dead file again.
RETRY_AFTER = 3600
# Fewer chapters in the notes could be a sentence that starts with a time.
MINIMUM = 3
STAMP = r"(?:\d{1,2}:)?\d{1,2}:\d{2}"
# Most lines hold no timestamp; this check spares them an HTML parse.
CLOCK = re.compile(r"\d:\d\d")
# A timestamp at line start, optionally bracketed, optionally followed by a separator character.
LINE = re.compile(rf"\s*[(\[]?({STAMP})[)\]]?\s*[-–—:|•]?\s+(\S.*?)\s*", re.DOTALL)
# A second timestamp inside a line, set off by a dash or pipe, from a missing line break.
INLINE = re.compile(rf"\s+({STAMP})\s+[-–—|]\s+")
_LINE_BREAK = r"<br\s*/?>|\r\n|[\n\r\x0b\x0c\x85\u2028\u2029]"
# Line ends in HTML or plain text. Captured, so text without chapters is restored unchanged.
BREAKS = re.compile(rf"({_LINE_BREAK}|</(?:p|li|ul|ol|div|blockquote|h[1-6])>)", re.IGNORECASE)
LINE_BREAK = re.compile(_LINE_BREAK, re.IGNORECASE)
TAG = re.compile(r"<[^>]+>")
EMPTY_ITEM = re.compile(r"<(p|li)>\s*</\1>", re.IGNORECASE)
EMPTY_LIST = re.compile(r"<(ul|ol)>\s*</\1>", re.IGNORECASE)


def load(entry: Entry) -> list[dict] | None:
    """The entry's chapters from its feed or its chapters file; None when it has neither.

    The file is fetched on the first call and kept on the shared entry. A file without chapters
    is kept as an empty list. A failed fetch is not kept; the next attempt waits RETRY_AFTER.
    """

    if not pending(entry):
        return entry.chapters

    url = entry.chapters_url
    failed = _failed(entry)
    try:
        response = http.get(url, max_bytes=MAX_BYTES, timeout=FETCH_TIMEOUT)
    except http.FetchError:
        response = None

    if response is None or response.status != 200:
        cache.add(failed, True, RETRY_AFTER)
        return None

    entry.chapters = from_json(response.body)

    # A refresh may have changed the chapters file meanwhile; its chapters load on the next call.
    Entry.objects.filter(pk=entry.pk, chapters_url=url).update(chapters=entry.chapters)
    return entry.chapters


def pending(entry: Entry) -> bool:
    """Whether the entry's chapters file waits for its first fetch.

    After a failed fetch it does not, until RETRY_AFTER has passed.
    """

    if entry.chapters is not None or not entry.chapters_url:
        return False
    return not cache.get(_failed(entry))


def _failed(entry: Entry) -> str:
    # The cache key of a failed fetch, for this entry and this address.
    return f"chapters-failed:{entry.pk}:{hashlib.sha256(entry.chapters_url.encode()).hexdigest()}"


def from_json(body: bytes) -> list[dict]:
    """The chapters of a Podcasting 2.0 chapters file; an invalid file has none.

    Chapters marked `"toc": false` are hidden markers and skipped.
    """

    try:
        document = json.loads(body)
    except ValueError:
        return []

    listed = document.get("chapters") if isinstance(document, dict) else None
    if not isinstance(listed, list):
        return []

    found = sorted(
        (
            {"at": int(chapter["startTime"]), "title": chapter["title"].strip()}
            for chapter in listed
            if _listed(chapter)
        ),
        key=lambda chapter: chapter["at"],
    )
    return found[: parser.MAX_CHAPTERS]


def _listed(chapter: object) -> bool:
    if not isinstance(chapter, dict) or chapter.get("toc") is False:
        return False

    at, title = chapter.get("startTime"), chapter.get("title")

    # json reads Infinity and NaN; the range check refuses both.
    return (
        isinstance(at, int | float)
        and not isinstance(at, bool)
        and 0 <= at <= parser.LONGEST_RUNTIME
        and isinstance(title, str)
        and bool(title.strip())
    )


def of(entry: Entry, duration: int | None) -> tuple[list[dict], str]:
    """The entry's chapters and the notes to show beside them, one rule for every caller.

    Chapters from the feed or its file are explicit, so two suffice and the notes stay whole.
    Otherwise chapters come from the notes, without their lines. `duration` is in seconds.
    """

    if len(listed := entry.chapters or []) >= 2:
        return listed, entry.description
    return split(entry.description, entry.description_format, duration)


def split(notes: str, kind: str, duration: int | None) -> tuple[list[dict], str]:
    """The chapters listed in `notes` and the notes without their lines.

    Only a clear list counts: at least three chapters, strictly ascending, none after `duration`.
    Otherwise the result is no chapters and the unchanged notes.
    """

    pieces = BREAKS.split(notes)

    # Odd pieces are the captured breaks.
    read = [_chapters_in(piece, kind) if n % 2 == 0 else [] for n, piece in enumerate(pieces)]
    found = [chapter for chapters in read for chapter in chapters]
    times = [chapter["at"] for chapter in found]
    clear = (
        len(found) >= MINIMUM
        and times == sorted(set(times))
        and (duration is None or times[-1] <= duration)
    )
    if not clear:
        return [], notes
    return found, _without(pieces, read, kind)


def _chapters_in(piece: str, kind: str) -> list[dict]:
    if not CLOCK.search(piece):
        return []

    text = parser.plain_text(piece, "") if kind == DescriptionFormat.HTML else piece
    if not (line := LINE.fullmatch(text)):
        return []

    stamp, title = line.groups()

    # A title holding further dash-separated stamps yields several chapters. Both patterns
    # consume the whitespace around each title.
    title, *rest = INLINE.split(title)
    pairs = [(stamp, title), *zip(rest[::2], rest[1::2], strict=True)]
    return [{"at": _seconds(stamp), "title": title} for stamp, title in pairs]


def _seconds(stamp: str) -> int:
    seconds = 0
    for part in stamp.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds


def _without(pieces: list[str], read: list[list[dict]], kind: str) -> str:
    """The notes without chapter lines. Their tags stay, and so does any break but a line break.

    In HTML, paragraphs, items and lists left empty are dropped.
    """

    html = kind == DescriptionFormat.HTML
    kept = []
    for before, piece, chapters in zip([[], *read[:-1]], pieces, read, strict=True):
        if chapters:
            kept.extend(TAG.findall(piece) if html else [])
        elif not (before and LINE_BREAK.fullmatch(piece)):
            kept.append(piece)

    notes = "".join(kept)
    return EMPTY_LIST.sub("", EMPTY_ITEM.sub("", notes)) if html else notes
