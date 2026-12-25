# SPDX-License-Identifier: AGPL-3.0-or-later
"""The account's subscriptions: their state, checks on request, pausing and the order.

Editing and unsubscribing open the dialogs of the source's page, so this page holds none.
A check runs as a task; the page shows it as pending until the task tells the account's pages
to load again, through `sikio.live`.
"""

import json
from urllib.parse import urlencode
from dataclasses import dataclass
from functools import cached_property
from typing import cast

from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.core import signing
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.tasks import TaskResultStatus
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods
from django.views.decorators.vary import vary_on_headers

from sikio import library, opml, paths, pictures, tasks, transfer
from sikio.feeds import hub, refresh, store
from sikio.forms import DELIVERIES
from sikio.models import FeedKind, Subscription, SubscriptionOrder, User
from sikio.views import HtmxHttpRequest


ROWS_TARGET = "#subscription-rows"

# Each delivery's label, by its value.
DELIVERED = {str(value): label for value, label in DELIVERIES}


@dataclass(frozen=True)
class Row:
    """A subscription as the page lists it."""

    subscription: Subscription
    # Whether Google's hub announces the feed's new videos; see sikio.feeds.hub.
    announced: bool = False

    @cached_property
    def name(self) -> str:
        return str(self.subscription)

    @cached_property
    def feed(self):
        return self.subscription.feed

    @cached_property
    def link(self) -> str:
        return paths.source_path(self.feed.pk, self.name)

    @cached_property
    def picture(self) -> str:
        icons = pictures.source_icons(self.feed)
        return pictures.url(icons) if icons else ""

    @cached_property
    def address(self) -> str:
        """The feed's URL without its scheme; the page shows it whole on hover."""

        return self.feed.url.removeprefix("https://")

    @cached_property
    def kind(self) -> str:
        return str(FeedKind(self.feed.kind).label)

    @cached_property
    def delivery(self) -> str:
        return str(DELIVERED[self.subscription.delivery])

    @cached_property
    def problem(self) -> str:
        return refresh.explain(self.feed.last_error)

    def matches(self, words: list[str]) -> bool:
        """Whether every word occurs in the name, title, addresses, kind or tags, in any case."""

        feed = self.feed
        tags = [tag.name for tag in self.subscription.tags.all()]
        text = " ".join([self.name, feed.title, feed.url, feed.page_url, self.kind, *tags])
        text = text.casefold()
        return all(word in text for word in words)

    @cached_property
    def checking(self) -> bool:
        """Whether a check is pending."""

        return store.holds(self.feed.refresh_claimed_at, timezone.now())


@require_http_methods(["GET", "POST"])
@login_required
@vary_on_headers("HX-Target")
def subscriptions_page(request: HtmxHttpRequest) -> HttpResponse:
    """Lists the account's subscriptions; a POST runs `action` and shows the page again."""

    user = cast(User, request.user)
    notice = ""
    if request.method == "POST":
        try:
            notice = _act(user, request.POST.get("action", ""), request.POST)
        except Subscription.DoesNotExist:
            raise Http404 from None
        except ValueError:
            return HttpResponseBadRequest()

    subscriptions = list(
        Subscription.objects.filter(user=user).select_related("feed").prefetch_related("tags")
    )
    if user.subscriptions_order == SubscriptionOrder.ADDED:
        subscriptions.sort(key=lambda each: each.created_at, reverse=True)
    else:
        subscriptions.sort(key=lambda each: str(each).casefold())

    # A POST carries the search field's value, which may differ from the loaded address.
    q = (request.POST if request.method == "POST" else request.GET).get("q", "").strip()
    q = q[: library.MAX_SEARCH]
    words = q.casefold().split()

    announced = hub.live([each.feed_id for each in subscriptions])
    rows = [Row(each, each.feed_id in announced) for each in subscriptions]

    context = {
        "total": len(rows),
        "rows": [row for row in rows if row.matches(words)],
        "q": q,
        "active": any(not each.paused for each in subscriptions),
        "orders": SubscriptionOrder.choices,
        "order": user.subscriptions_order,
        "notice": notice,
    }

    # htmx 4 names the target as tag#id.
    if (request.htmx.target or "").endswith(ROWS_TARGET):
        return render(request, "subscriptions.html#rows", context)

    response = render(request, "subscriptions.html", context)
    if request.method == "POST":
        # The address keeps the search, so a live reload shows the same rows.
        query = f"?{urlencode({'q': q})}" if q else ""
        response["HX-Replace-Url"] = reverse("subscriptions") + query

    return response


def _act(user: User, action: str, data) -> str:
    """Runs a POSTed action; returns a notice for the page, or "".

    Raises ValueError for an unknown action or value, Subscription.DoesNotExist for another
    account's subscription.
    """

    if action == "order":
        order = data.get("order", "")
        if order not in SubscriptionOrder.values:
            raise ValueError(order)

        user.subscriptions_order = order
        user.save(update_fields=["subscriptions_order"])
        return ""
    if action == "refresh_all":
        if library.refresh_all(user):
            return ""
        return _("Every active source was checked less than a minute ago.")

    pk = data.get("subscription", "")
    if not (pk.isascii() and pk.isdigit()):
        raise ValueError(pk)

    match action:
        case "refresh":
            if library.refresh(user, int(pk)):
                return ""
            return _("This source was checked less than a minute ago.")
        case "pause" | "resume":
            library.pause(user, int(pk), paused=action == "pause")
            return ""
        case _:
            raise ValueError(action)


SALT = "sikio.opml"
# A preview older than this asks for the file again.
TOKEN_SECONDS = 3600


def _refused(reason: str) -> str:
    """Why a file is no list to import, in words; see opml.OPMLError."""

    match reason:
        case "too_large":
            return _("Choose an OPML file smaller than %(megabytes)d MB.") % {
                "megabytes": opml.MAX_BYTES // 1_000_000
            }
        case "too_many_sources":
            return _(
                "Import up to %(count)d unique sources at a time. Split larger lists into "
                "smaller OPML files."
            ) % {"count": opml.MAX_SOURCES}
        case "no_sources":
            return _("This OPML file contains no feed URLs.")
        case _:
            return _("This is not a valid OPML subscription list.")


@require_http_methods(["GET", "POST"])
@login_required
def import_page(request: HtmxHttpRequest) -> HttpResponse:
    """Imports an OPML file: a preview of its sources first, then the import as a task.

    The preview carries the sources in a signed token, so the server keeps no state between
    the two steps and a client cannot slip in other sources.
    """

    user = cast(User, request.user)
    context: dict = {}
    status = 200

    action = request.POST.get("action") if request.method == "POST" else None
    if action == "preview":
        upload = request.FILES.get("file")
        try:
            if upload is None or upload.size is None or upload.size > opml.MAX_BYTES:
                raise opml.OPMLError("too_large" if upload else "invalid_opml")
            sources = opml.parse(upload.read())
        except opml.OPMLError as error:
            context["error"] = _refused(error.reason)
        else:
            listed = [source.as_dict() for source in sources]
            context |= {"sources": listed, "token": signing.dumps(listed, salt=SALT)}
    elif action == "import":
        try:
            listed = signing.loads(request.POST.get("token", ""), salt=SALT, max_age=TOKEN_SECONDS)
        except signing.BadSignature:
            context["error"] = _("This preview has expired. Choose the file again.")
            status = 400
        else:
            context |= _started(tasks.import_opml, user.pk, listed)
    elif action is not None:
        return HttpResponseBadRequest()

    return render(request, "opml_import.html", context, status=status)


def _started(task, user_id: int, values) -> dict:
    """Queues an import in the request's language; the page's context for waiting on it.

    The database backend runs the task later, and its result arrives through the stream; an
    immediate backend has finished it already.
    """

    language = translation.get_language() or settings.LANGUAGE_CODE
    started = task.enqueue(user_id, values, language)
    done = started.status == TaskResultStatus.SUCCESSFUL
    return {
        "importing": True,
        "report": started.return_value if done else None,
        "stopped": started.status == TaskResultStatus.FAILED,
    }


@require_GET
@login_required
def export_opml(request: HttpRequest) -> HttpResponse:
    """The account's subscriptions as an OPML download."""

    answer = HttpResponse(opml.export(cast(User, request.user)), content_type="text/xml")
    answer["Content-Disposition"] = 'attachment; filename="sikio-subscriptions.opml"'
    # The file lists the account's subscriptions, so no cache may keep it.
    answer["Cache-Control"] = "no-store"
    return answer


def _transfer_refused(reason: str) -> str:
    """Why a file is no library to import, in words; see transfer.TransferError."""

    match reason:
        case "too_large":
            return _("Choose a file smaller than %(megabytes)d MB.") % {
                "megabytes": transfer.MAX_BYTES // 1_000_000
            }
        case "version":
            return _("This file comes from a newer version of Sikio.")
        case "too_many":
            return _(
                "This library is larger than one import takes: at most %(subscriptions)d "
                "subscriptions and %(entries)d items."
            ) % {"subscriptions": transfer.MAX_SUBSCRIPTIONS, "entries": transfer.MAX_ENTRIES}
        case _:
            return _("This is not a Sikio library export.")


@require_http_methods(["GET", "POST"])
@login_required
def transfer_page(request: HtmxHttpRequest) -> HttpResponse:
    """Moves a library from another Sikio: the export to download, and the import of one.

    The import runs as a task; its result reaches the page through the stream. One import
    of the account at a time.
    """

    user = cast(User, request.user)
    context: dict = {}
    if request.method == "POST":
        upload = request.FILES.get("file")
        data = upload.read(transfer.MAX_BYTES + 1) if upload else b""
        try:
            transfer.parse(data)
        except transfer.TransferError as error:
            context["error"] = _transfer_refused(error.reason)
        else:
            if tasks.importing(user.pk):
                context["error"] = _("An import of your library is already running.")
            else:
                context |= _started(tasks.import_library, user.pk, data.decode())

    return render(request, "library_transfer.html", context)


@require_GET
@login_required
def export_library(request: HttpRequest) -> HttpResponse:
    """The account's library as a JSON download for another Sikio."""

    document = json.dumps(transfer.export(cast(User, request.user)), ensure_ascii=False)
    answer = HttpResponse(document, content_type="application/json")
    answer["Content-Disposition"] = 'attachment; filename="sikio-library.json"'
    # The file holds the account's library, so no cache may keep it.
    answer["Cache-Control"] = "no-store"
    return answer
