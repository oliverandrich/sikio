# SPDX-License-Identifier: AGPL-3.0-or-later
"""The player's endpoints. Each but progress answers with the dock for #player-dock.

progress answers 204 when saved, 409 for a stale session, 400 for an invalid sample and 404
for an entry out of reach. The browser's sendBeacon cannot set headers, so the final sample
carries its CSRF token in the body as csrfmiddlewaretoken.
"""

from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from sikio import playback
from sikio.forms import ProgressForm, SessionForm, StartForm, StopForm
from sikio.models import Entry, PlaybackState, User
from sikio.playback import StaleSessionError


def _gone() -> str:
    return _("This item is no longer in your library.")


def _interrupted() -> str:
    return _("Your progress changed in another player. Open the item to continue here.")


def _dock(
    request: HttpRequest,
    state: PlaybackState | None = None,
    *,
    notice: str = "",
    paused: bool = False,
) -> HttpResponse:
    context = {"state": state, "notice": notice, "paused": paused, "stale": _interrupted()}
    return render(request, "_player.html", context)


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
        state = playback.start(user, entry_id, form.cleaned_data.get("position"))
    except Entry.DoesNotExist:
        return _dock(request, notice=_gone())
    return _dock(request, state)


@require_POST
@login_required
def progress(request: HttpRequest) -> HttpResponse:
    form = ProgressForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest()
    data = form.cleaned_data
    try:
        playback.save(cast(User, request.user), data["entry"], data["session"], data["sample"])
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
    except StaleSessionError:
        return _dock(request, notice=_interrupted())
    except Entry.DoesNotExist:
        return _dock(request)
    following = playback.following(user, entry_id) if user.play_on else None
    if following is None:
        return _dock(request)
    try:
        return _dock(request, playback.start(user, following))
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
