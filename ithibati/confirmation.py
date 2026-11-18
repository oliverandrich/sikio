# SPDX-License-Identifier: AGPL-3.0-or-later
"""A recent confirmation with a passkey or a recovery code, which sensitive actions require."""

from functools import wraps
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from ithibati import conf

KEY = "ithibati.confirmed"


def confirm(request: HttpRequest) -> None:
    # Bound to the account, so a session that changes hands carries no confirmation along.
    request.session[KEY] = {"user": request.user.pk, "at": timezone.now().timestamp()}


def is_recent(request: HttpRequest) -> bool:
    stored = request.session.get(KEY)
    if not stored or stored["user"] != request.user.pk:
        return False
    age = timezone.now().timestamp() - stored["at"]
    return 0 <= age <= conf.confirmation_window().total_seconds()


def confirm_url(next_url: str) -> str:
    return f"{reverse('ithibati:confirm')}?{urlencode({'next': next_url}, safe='/')}"


def confirmation_required(view):
    """Requires a sign-in and a confirmation within ITHIBATI["CONFIRMATION_SECONDS"].

    Without one, the request goes to the confirm page and comes back afterwards.
    """

    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not is_recent(request):
            return redirect(confirm_url(request.get_full_path()))
        return view(request, *args, **kwargs)

    return wrapper
