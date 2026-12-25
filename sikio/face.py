# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the audio face shows: in the dock for a playing entry, in the detail as its cue.

Both render `_audio_face.html` from a Face, so the dock's player replaces the cue without a
shift. `assets/js/audio_face.mjs` keeps the same values current while the audio plays.
"""

from dataclasses import dataclass, field
from functools import cached_property

from sikio.rows import clock


@dataclass(frozen=True)
class Mark:
    """A chapter's start on the seek bar."""

    at: int
    title: str
    # The place on the bar from 0 to 1; None without a length or past it.
    share: float | None
    played: bool

    @property
    def shown(self) -> bool:
        """A chapter at 0 needs no mark, and one at or past the end has no place."""

        return self.share is not None and self.share > 0


def current(chapters: list[dict], position: float) -> int | None:
    """The index of the last chapter begun at `position`; None before the first."""

    begun = [index for index, chapter in enumerate(chapters) if chapter["at"] <= position]
    return begun[-1] if begun else None


@dataclass(frozen=True)
class Face:
    """The face of an entry at `position` seconds, of `length` seconds when known."""

    position: int
    length: int | None
    chapters: list[dict] = field(default_factory=list)

    @property
    def elapsed(self) -> str:
        return clock(self.position)

    @property
    def left(self) -> str:
        """The time left with a U+2212 minus sign; empty without a length."""

        if not self.length:
            return ""
        return f"\u2212{clock(max(self.length - self.position, 0))}"

    @property
    def share(self) -> float:
        """How much of the bar is played, from 0 to 1."""

        return min(self.position / self.length, 1) if self.length else 0

    @property
    def seek_end(self) -> int:
        """The bar's end: the length, or the position until the media names a length."""

        return self.length or self.position

    @cached_property
    def marks(self) -> list[Mark]:
        length = self.length
        return [
            Mark(
                at=chapter["at"],
                title=chapter["title"],
                share=chapter["at"] / length if length and chapter["at"] < length else None,
                played=chapter["at"] <= self.position,
            )
            for chapter in self.chapters
        ]

    @property
    def chapter(self) -> str:
        """The title of the last chapter begun; empty before the first."""

        index = current(self.chapters, self.position)
        return "" if index is None else self.chapters[index]["title"]
