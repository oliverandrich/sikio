# SPDX-License-Identifier: AGPL-3.0-or-later
"""Adding a source: a pasted link shows the feeds it leads to, and one of them is subscribed.

Discovery runs inside the request. The preview keeps nothing on the server: each feed carries a
signed token with its URL and aliases, and subscribing fetches the feed again through it. The
signature keeps a client from tying a link of its choice to a feed as an alias.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import cast

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods
from django_htmx.http import HttpResponseLocation

from sikio import library, paths, pictures
from sikio.feeds import discovery
from sikio.forms import SubscribeForm
from sikio.models import FeedKind, Subscription, User
from sikio.views import HtmxHttpRequest

SALT = "sikio.sources"
# A preview older than this asks for a new lookup.
TOKEN_SECONDS = 3600


@dataclass(frozen=True)
class Preview:
    """What the page shows of a feed a link leads to, with the form of its dialog."""

    number: int
    title: str
    kind: str
    picture: str
    items: int
    newest: datetime | None
    # The account's subscription's list, or empty with the form to subscribe.
    subscribed: str
    form: SubscribeForm | None

    @property
    def dialog(self) -> str:
        """The id of the preview's dialog, which prefixes its form's ids."""
        return dialog_id(self.number)


def dialog_id(number: int) -> str:
    return f"subscribe-{number}"


def _previews(user: User, found: list[discovery.Found]) -> list[Preview]:
    """The feeds found, each marked when the account follows it under any of its URLs."""
    urls = {url: n for n, each in enumerate(found) for url in (each.feed.url, *each.aliases)}
    following = {}
    for subscription in Subscription.objects.filter(user=user, feed__url__in=urls).select_related(
        "feed"
    ):
        following[urls[subscription.feed.url]] = paths.source_path(
            subscription.feed.pk, str(subscription)
        )
    previews = []
    for n, each in enumerate(found):
        feed = each.feed
        token = signing.dumps({"url": feed.url, "aliases": list(each.aliases)}, salt=SALT)
        dates = [entry.published_at for entry in feed.entries if entry.published_at]
        number = n + 1
        previews.append(
            Preview(
                number=number,
                title=feed.title,
                kind=str(FeedKind(feed.kind).label),
                picture=pictures.url([feed.icon_url]) if feed.icon_url else "",
                items=len(feed.entries),
                newest=max(dates, default=None),
                subscribed=following.get(n, ""),
                # The dialogs share the page, so each form's ids carry its number.
                form=None
                if n in following
                else SubscribeForm(initial={"token": token}, auto_id=f"{dialog_id(number)}-%s"),
            )
        )
    return previews


def _look_up(user: User, text: str) -> dict:
    """The page's result for an entered text: previews, or a notice."""
    match discovery.intent(text):
        case None:
            return {}
        case ("search", _term):
            return {"notice": _("Paste a link to a podcast or a YouTube channel or video.")}
        case (_, link):
            try:
                return {"previews": _previews(user, discovery.discover(link))}
            except discovery.DiscoveryError as error:
                return {"notice": discovery.explain(error.reason)}


@require_http_methods(["GET", "POST"])
@login_required
def add_source(request: HtmxHttpRequest) -> HttpResponse:
    """The page to add a source. `?url=` looks a link up at once, for share sheets."""
    user = cast(User, request.user)
    if request.method == "POST" and request.POST.get("action") == "subscribe":
        return _subscribe(request, user)
    text = request.POST.get("q", "") if request.method == "POST" else request.GET.get("url", "")
    context = {"q": text} | _look_up(user, text)
    if request.htmx:
        return render(request, "add_source.html#result", context)
    return render(request, "add_source.html", context)


def _subscribe(request: HtmxHttpRequest, user: User) -> HttpResponse:
    form = SubscribeForm(request.POST)
    # htmx swaps a 400 into the result too; it then asks for a new lookup.
    again = {"notice": _("This preview has expired. Look the link up again.")}
    if not form.is_valid():
        return render(request, "add_source.html#result", again, status=400)
    try:
        signed = signing.loads(form.cleaned_data["token"], salt=SALT, max_age=TOKEN_SECONDS)
        found = discovery.fetch(signed["url"], signed["aliases"])
    except signing.BadSignature:
        return render(request, "add_source.html#result", again, status=400)
    except discovery.DiscoveryError as error:
        notice = discovery.explain(error.reason)
        return render(request, "add_source.html#result", {"notice": notice})
    try:
        subscription, _created = library.subscribe(
            user,
            found,
            existing=form.cleaned_data["existing"],
            delivery=form.cleaned_data["delivery"],
        )
    except library.PlatformOffError:
        notice = _("This platform is switched off on this instance. Ask an administrator.")
        return render(request, "add_source.html#result", {"notice": notice})
    return HttpResponseLocation(paths.source_path(subscription.feed.pk, str(subscription)))
