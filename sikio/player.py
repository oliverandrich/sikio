# SPDX-License-Identifier: AGPL-3.0-or-later
"""The player's endpoints. Each but progress answers with the dock for #player-dock.

progress answers 204 when saved, 409 for a stale session, 410 for a session a mark ended, 400 for
an invalid sample and 404 for an entry out of reach. The browser's sendBeacon cannot set headers,
so the final sample carries its CSRF token in the body as csrfmiddlewaretoken.
"""

import json
from dataclasses import dataclass
from functools import cached_property
from typing import Any, cast
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from sikio import live, paths, pictures, playback
from sikio.library import Filters
from sikio.forms import EntryForm, ProgressForm, SessionForm, StartForm, StopForm
from sikio.models import PAGE_KINDS, Entry, FeedKind, PlaybackState, PlaybackStatus, User
from sikio.playback import EndedSessionError, StaleSessionError
from sikio.face import Face
from sikio.feeds import chapters, discovery, embeds, http
from sikio.feeds.discovery import DiscoveryError, Stream
from sikio.rows import known_length


def _gone() -> str:
    return _("This item is no longer in your library.")


# Seconds a start waits for a PeerTube instance to name a video's stream, or for a video's page.
STREAM_SECONDS = 5


def _unreachable(entry: Entry) -> str:
    if entry.feed.kind in PAGE_KINDS:
        return _("Sikio found no YouTube video on this item's page. Try again later.")
    return _("This video's instance could not be reached. Try again later.")


def _interrupted() -> str:
    return _("Your progress changed in another player. Open the item to continue here.")


@dataclass(frozen=True)
class Dock:
    """What the dock shows of a player's state."""

    state: PlaybackState
    # A rejoined dock comes back paused, so its embed must not play by itself.
    paused: bool = False
    # What a <video> plays; see stream().
    stream: Stream = Stream("")

    @property
    def entry(self) -> Entry:
        return self.state.entry

    @property
    def updated(self) -> int:
        """When the state changed, to tell an older event from a newer one."""
        return live.stamp(self.state.updated_at)

    @cached_property
    def link(self) -> str:
        """The entry in the queue while it is queued, else in its feed."""
        feed = self.entry.feed
        if self.state.queue_rank is None:
            return paths.source_path(feed.pk, feed.title, item=self.entry)
        return paths.library_path(Filters(status="queue"), name=feed.title, item=self.entry)

    @cached_property
    def embed(self) -> str:
        """The privacy-enhanced YouTube embed, at the position; empty for other entries.

        `enablejsapi` lets assets/js/youtube.mjs read the position, which YouTube allows only
        for the page's `origin`. `cc_load_policy=0` asks for no captions.
        """
        if not self.entry.video_id:
            return ""
        query = {
            "autoplay": 0 if self.paused else 1,
            "cc_load_policy": 0,
            "enablejsapi": 1,
            "origin": settings.SITE_URL,
            "playsinline": 1,
            "rel": 0,
            "start": int(self.state.position),
        }
        return f"https://www.youtube-nocookie.com/embed/{self.entry.video_id}?{urlencode(query)}"

    @cached_property
    def artwork(self) -> str:
        return pictures.url(pictures.candidates(self.entry))

    @property
    def length(self) -> int | None:
        return known_length(self.state.duration, self.entry.duration)

    @property
    def chapter_starts(self) -> str:
        """The chapters' starts in seconds as JSON, for the chapter keys."""
        return json.dumps([chapter["at"] for chapter in self.face.chapters])

    @cached_property
    def face(self) -> Face:
        """The audio face; chapters only from what is stored, so the start fetches nothing."""
        found, _notes = chapters.of(self.entry, self.length)
        return Face(int(self.state.position), self.length, found)


def stream(entry: Entry) -> Stream:
    """What a <video> plays; an empty stream for entries without one.

    A PeerTube entry's stream comes from its instance's API on every call. An entry whose video
    only its page names has the page read first. Raises DiscoveryError.
    """
    with http.deadline(STREAM_SECONDS):
        embeds.load(entry)
    if entry.feed.kind != FeedKind.PEERTUBE:
        return Stream(entry.media_url if entry.native_video else "")
    if not entry.embed_url:
        return Stream("")
    with http.deadline(STREAM_SECONDS):
        return discovery.peertube_stream(entry.embed_url, entry.audio_url)


def _dock(
    request: HttpRequest,
    state: PlaybackState | None = None,
    *,
    notice: str = "",
    paused: bool = False,
    found: Stream | None = None,
) -> HttpResponse:
    """The dock of `state`; without `found`, stream() looks the entry's video up first."""
    dock = None
    if state is not None:
        try:
            dock = Dock(state, paused, stream(state.entry) if found is None else found)
        except DiscoveryError:
            notice = _unreachable(state.entry)
    context = {"dock": dock, "notice": notice, "stale": _interrupted()}
    return render(request, "_player.html", context)


def _start(
    request: HttpRequest, user: User, entry_id: int, position: float | None = None
) -> HttpResponse:
    """Starts the entry once its video is known, so an unreachable instance changes nothing.

    A start ends any other player's session of the entry. Raises Entry.DoesNotExist.
    """
    entry = playback.reachable_entry(user, entry_id)
    try:
        found = stream(entry)
    except DiscoveryError:
        return _dock(request, notice=_unreachable(entry))
    return _dock(request, playback.start(user, entry_id, position), found=found)


def _following(user: User, entry_id: int) -> tuple[Entry | None, DiscoveryError | None]:
    """The next queued entry, past those whose page names no video.

    The error tells why the entry cannot play: its page was unreachable, or no later one is left.
    """
    following, entry, failed = playback.following(user, entry_id), None, None
    with http.deadline(STREAM_SECONDS):
        while following is not None:
            entry = playback.reachable_entry(user, following)
            try:
                embeds.load(entry)
                return entry, None
            except DiscoveryError as error:
                failed = error
            if failed.reason != "not_found":
                break
            following = playback.following(user, following)
    return entry, failed


@require_GET
@login_required
def rejoin(request: HttpRequest) -> HttpResponse:
    """The dock after a reload: paused when its session still owns the entry."""
    form = SessionForm(request.GET)
    if not form.is_valid():
        return _dock(request)
    user = cast(User, request.user)
    try:
        state = playback.rejoin(user, form.cleaned_data["entry"], form.cleaned_data["session"])
    except Entry.DoesNotExist:
        return _dock(request)
    except StaleSessionError:
        return _dock(request, notice=_interrupted())
    return _dock(request, state, paused=True)


@require_GET
@login_required
def check(request: HttpRequest) -> HttpResponse:
    """Whether the dock's entry is still in the library: 204, or the dock with a notice.

    assets/js/player.mjs asks after each change of the library. An unsubscribe, a removal or a
    deletion in the admin can take the entry away; the notice then replaces the player.
    """
    form = EntryForm(request.GET)
    if not form.is_valid():
        return HttpResponseBadRequest()
    if playback.reachable(cast(User, request.user), form.cleaned_data["entry"]):
        return HttpResponse(status=204)
    return _dock(request, notice=_gone())


@require_POST
@login_required
def start(request: HttpRequest) -> HttpResponse:
    form = StartForm(request.POST)
    # An invalid position only leaves that field out of cleaned_data; the entry still counts.
    form.is_valid()
    entry_id = form.cleaned_data.get("entry")
    if entry_id is None:
        return _dock(request, notice=_gone())
    user = cast(User, request.user)
    try:
        return _start(request, user, entry_id, form.cleaned_data.get("position"))
    except Entry.DoesNotExist:
        return _dock(request, notice=_gone())


@require_POST
@login_required
def progress(request: HttpRequest) -> HttpResponse:
    form = ProgressForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    data = form.cleaned_data
    try:
        playback.save(cast(User, request.user), data["entry"], data["session"], data["sample"])
    except EndedSessionError:
        return HttpResponse(status=410)
    except StaleSessionError:
        return HttpResponse(status=409)
    except Entry.DoesNotExist:
        return HttpResponse(status=404)
    return HttpResponse(status=204)


@require_POST
@login_required
def next_entry(request: HttpRequest) -> HttpResponse:
    """Ends the entry's session and, with play_on, starts the next queued entry."""
    data = _stopping(request)
    if data is None:
        return _dock(request)
    user = cast(User, request.user)
    entry_id = data["entry"]
    try:
        playback.stop(user, entry_id, data["session"], data["sample"])
    except EndedSessionError as ended:
        # A mark by hand ended the session: new closes the dock, heard or archived moves on.
        if ended.state.status == PlaybackStatus.NEW:
            return _dock(request)
    except StaleSessionError:
        return _dock(request, notice=_interrupted())
    except Entry.DoesNotExist:
        return _dock(request)
    try:
        following, failed = _following(user, entry_id) if user.play_on else (None, None)
        if following is None:
            return _dock(request)
        if failed:
            return _dock(request, notice=_unreachable(following))
        return _start(request, user, following.pk)
    except Entry.DoesNotExist:
        return _dock(request)


@require_POST
@login_required
def close(request: HttpRequest) -> HttpResponse:
    """Ends the session if it still owns the entry, and empties the dock either way."""
    data = _stopping(request)
    if data is not None:
        try:
            user = cast(User, request.user)
            playback.stop(user, data["entry"], data["session"], data["sample"])
        except StaleSessionError, Entry.DoesNotExist:
            pass
    return _dock(request)


def _stopping(request: HttpRequest) -> dict[str, Any] | None:
    """The session a stop names and its last sample; an invalid sample counts as none."""
    session = SessionForm(request.POST)
    if not session.is_valid():
        return None
    stop = StopForm(request.POST)
    return session.cleaned_data | {
        "sample": stop.cleaned_data["sample"] if stop.is_valid() else None
    }
