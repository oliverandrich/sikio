# SPDX-License-Identifier: AGPL-3.0-or-later
"""The account's settings page and the language it chose."""

from collections.abc import Callable
from typing import cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.http.response import HttpResponseBase
from django.shortcuts import render
from django.urls import reverse
from django.utils import translation
from django.views.decorators.http import require_http_methods
from django_htmx.http import HttpResponseLocation

from ithibati import conf as ithibati_conf
from ithibati.models import Passkey, RecoveryCode
from sikio.forms import SettingsForm
from sikio.models import User
from sikio.views import HtmxHttpRequest


class AccountLocaleMiddleware:
    """Speaks the account's language when it chose one; otherwise LocaleMiddleware's choice
    from the browser stands. LocaleMiddleware's response names the language that ran.

    The choice lives on the account, not in Django's language cookie, so it follows the
    account to every device.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponseBase]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponseBase:
        locale = getattr(request.user, "locale", "")
        if locale:
            translation.activate(locale)
            request.LANGUAGE_CODE = locale
        return self.get_response(request)


@require_http_methods(["GET", "POST"])
@login_required
def settings_page(request: HtmxHttpRequest) -> HttpResponse:
    """Shows the settings; a change saves the field it names. Without htmx, the form saves all."""
    user = cast(User, request.user)
    if request.method == "POST":
        # Each control posts itself; htmx names it, such as "select#settings-start".
        field = (request.htmx.source or "").partition("#")[2].removeprefix("settings-")
        only = [field] if field in SettingsForm.base_fields else None
        form = SettingsForm(request.POST, user=user, only=only)
        if not form.is_valid():
            # htmx swaps a 400 too; the status line then says the change was not saved.
            return render(request, "settings.html#saved", {"refused": True}, status=400)
        form.save()
        if not request.htmx:
            return HttpResponseRedirect(reverse("settings"), status=303)
        if only == ["locale"]:
            # The page speaks the new language once it loads again.
            return HttpResponseLocation(reverse("settings"))
        return render(request, "settings.html#saved", {"saved": True})
    context = {
        "form": SettingsForm(user=user),
        "passkeys": Passkey.objects.filter(user=user).count(),
        "codes": RecoveryCode.objects.filter(user=user, used_at__isnull=True).count(),
        "admin": user.is_staff and user.is_superuser,
        "addressed": ithibati_conf.identifier() == "email",
    }
    return render(request, "settings.html", context)
