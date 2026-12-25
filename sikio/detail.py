# SPDX-License-Identifier: AGPL-3.0-or-later
"""The detail of an entry: its source, its state, its chapters and its notes."""

from dataclasses import dataclass
from functools import cached_property

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _

from sikio import notes, paths, pictures, playback, rows
from sikio.face import Face, current
from sikio.feeds import chapters, descriptions
from sikio.library import Filters
from sikio.models import NATIVE_VIDEO_KINDS, Entry, FeedKind, PlaybackStatus

ORIGINAL_LABELS = {
    FeedKind.PODCAST: _("Open episode page"),
    FeedKind.YOUTUBE: _("Open on YouTube"),
    FeedKind.PEERTUBE: _("Open on PeerTube"),
    FeedKind.MEDIATHEK: _("Open in the Mediathek"),
    FeedKind.DJANGOTV: _("Open on DjangoTV"),
    FeedKind.CCC: _("Open on media.ccc.de"),
}

VIDEO_KINDS = (FeedKind.YOUTUBE, FeedKind.DJANGOTV, *NATIVE_VIDEO_KINDS)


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
    # Its chapters file or its video's description waits for its first fetch.
    pending: bool
    # The publication day in SHORT_DATE_FORMAT, which phones show in place of `date`.
    short_date: str

    @cached_property
    def cue(self) -> Face | None:
        """The audio face before playback, where playback resumes; a video shows its picture."""

        if self.entry.video_id:
            return None
        position = playback.resume_at(self.status, self.entry.state_position)
        return Face(int(position), self.length, self.chapters)

    @cached_property
    def artwork(self) -> str:
        """The picture view's URL of the entry's picture, for a video's cue."""

        return pictures.url(pictures.candidates(self.entry))

    @property
    def play_label(self) -> str:
        if self.status == PlaybackStatus.HEARD:
            return str(_("Play again"))
        return str(_("Resume") if self.entry.state_position else _("Play"))

    @property
    def queued(self) -> bool:
        return self.entry.state_queue_rank is not None

    @property
    def archivable(self) -> bool:
        """Whether the header offers Archive: for an unfinished entry outside the queue."""

        unfinished = self.status in (PlaybackStatus.NEW, PlaybackStatus.IN_PROGRESS)
        return unfinished and not self.queued

    @property
    def queue_label(self) -> str:
        return str(_("Queue again") if self.status == PlaybackStatus.HEARD else _("Add to queue"))

    @property
    def video(self) -> bool:
        return self.entry.feed.kind in VIDEO_KINDS

    @property
    def done_label(self) -> str:
        return str(_("Mark as watched") if self.video else _("Mark as listened"))

    @property
    def new_label(self) -> str:
        """The label that takes a heard or archived entry back to the new ones."""

        if self.status != PlaybackStatus.HEARD:
            return str(_("Back to the inbox"))
        return str(_("Mark as unwatched") if self.video else _("Mark as unlistened"))

    @property
    def source_url(self) -> str:
        """The list of the entry's feed, whose head offers the subscription's settings."""

        filters = Filters(status="open", feed=self.entry.feed_id)
        return paths.library_path(filters, name=self.entry.source_name)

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


def read(entry: Entry, filters: Filters, *, fetch: bool = False) -> Detail:
    """The detail of `entry`; with `fetch`, a chapters file or a video's description loads first.

    Without it the detail is `pending` and loads its chapters and notes in a request of its own.
    """

    if fetch:
        chapters.load(entry)
        descriptions.load(entry)

    found, text = chapters.of(entry, rows.length(entry))
    icons = pictures.source_icons(entry.feed)
    day = timezone.localdate(entry.published_at, filters.zone) if entry.published_at else None

    return Detail(
        entry=entry,
        date=date_format(day) if day else "",
        short_date=date_format(day, "SHORT_DATE_FORMAT") if day else "",
        chapters=[chapter | {"time": rows.clock(chapter["at"])} for chapter in found],
        current=_current(entry, found),
        notes=notes.render(text, entry.description_format),
        icon=pictures.url(icons) if icons else "",
        pending=chapters.pending(entry) or descriptions.pending(entry),
    )


def _current(entry: Entry, found: list[dict]) -> int | None:
    if entry.state_status != PlaybackStatus.IN_PROGRESS:
        return None
    return current(found, entry.state_position or 0)
