# SPDX-License-Identifier: AGPL-3.0-or-later
"""The detail of an entry: its source, its state, its chapters and its notes."""

from dataclasses import dataclass

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _

from sikio import notes, pictures, rows
from sikio.feeds import chapters
from sikio.library import Filters
from sikio.models import Entry, FeedKind, PlaybackStatus

ORIGINAL_LABELS = {
    FeedKind.PODCAST: _("Open episode page"),
    FeedKind.YOUTUBE: _("Open on YouTube"),
    FeedKind.PEERTUBE: _("Open on PeerTube"),
    FeedKind.MEDIATHEK: _("Open in the Mediathek"),
}


@dataclass(frozen=True)
class Detail(rows.Shown):
    """An entry from `library.visible()`, with its chapters and sanitised notes."""

    # Each chapter has `at` in seconds, `time` as a clock and `title`.
    chapters: list[dict]
    notes: SafeString | None
    # The index of the chapter at the position while the entry is in progress, else None.
    current: int | None
    # The picture view's URL of the feed icon; empty when the source shows its initial.
    icon: str

    @property
    def queued(self) -> bool:
        return self.entry.state_queue_rank is not None

    @property
    def original(self) -> tuple[str, str] | None:
        """The URL and label of the entry at its source, or None; no URL is guessed."""
        kind = self.entry.feed.kind
        label = str(ORIGINAL_LABELS[FeedKind(kind)])
        if self.entry.page_url:
            return self.entry.page_url, label
        if kind == FeedKind.YOUTUBE and self.entry.video_id:
            return f"https://www.youtube.com/watch?v={self.entry.video_id}", label
        return None


def read(entry: Entry, filters: Filters) -> Detail:
    """The detail of `entry`. The first call fetches a missing chapters file."""
    chapters.load(entry)
    found, text = chapters.of(entry, rows.length(entry))
    icons = pictures.source_icons(entry.feed)
    published = entry.published_at
    return Detail(
        entry=entry,
        date=date_format(timezone.localdate(published, filters.zone)) if published else "",
        chapters=[chapter | {"time": rows.clock(chapter["at"])} for chapter in found],
        current=_current(entry, found),
        notes=notes.render(text, entry.description_format),
        icon=pictures.url(icons) if icons else "",
    )


def _current(entry: Entry, found: list[dict]) -> int | None:
    if entry.state_status != PlaybackStatus.IN_PROGRESS:
        return None
    position = entry.state_position or 0
    return max((n for n, chapter in enumerate(found) if chapter["at"] <= position), default=None)
