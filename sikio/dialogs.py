# SPDX-License-Identifier: AGPL-3.0-or-later
"""The dialogs of a list head: where each opens, what it shows and what it does.

`views.library()` opens a dialog for `?dialog=<name>` and runs it for a POST of
`action=<name>` to the list's URL. A form is bound only to the POST.
"""

from typing import Any

from django.http import QueryDict
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from sikio import library, paths, playback
from sikio.forms import ArchiveAllForm, SubscriptionForm, TagForm
from sikio.library import Filters, Place
from sikio.models import User


class Dialog:
    name: str
    label: Promise
    icon: str
    # The head offers it only for a list with items.
    needs_items = False
    # The head has a button for it; other dialogs open from a dialog.
    in_head = True

    @property
    def template(self) -> str:
        return f"dialogs/{self.name}.html"

    def offers(self, place: Place, filters: Filters) -> bool:
        raise NotImplementedError

    def bind(self, user: User, place: Place, data: QueryDict | None) -> dict[str, Any]:
        """The dialog's form and objects; `data` is the POST, or None to show it unbound."""

        raise NotImplementedError

    def show(self, user: User, filters: Filters, bound: dict[str, Any]) -> dict[str, Any]:
        """What the dialog shows beyond its form; `bound` is what bind() returned."""

        return {}

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        """Does what the dialog confirms; the page to load next, or None for an invalid form."""

        raise NotImplementedError


class ArchiveAll(Dialog):
    name = "archive-all"
    label = _("Archive all")
    icon = "check-check"
    needs_items = True

    def offers(self, place: Place, filters: Filters) -> bool:
        return filters.status not in ("queue", "heard", "favourites")

    def bind(self, user: User, place: Place, data: QueryDict | None) -> dict[str, Any]:
        return {"form": ArchiveAllForm(data)}

    def show(self, user: User, filters: Filters, bound: dict[str, Any]) -> dict[str, Any]:
        """Four counts show at once, with and without items in progress and the item in the
        player; the checkboxes pick one in CSS. The player's checkbox shows only when it
        changes a count."""

        counts = playback.markable_counts(user, filters, keep=bound.get("playing"))
        return counts | {"offers_playing": counts["count"] != counts["count_playing"]}

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        form = bound["form"]
        if not form.is_valid():
            return None

        keep = None if form.cleaned_data["with_playing"] else bound.get("playing")
        playback.mark_all(user, filters, in_progress=form.cleaned_data["in_progress"], keep=keep)
        return paths.library_path(filters, name=place.title)


class TagDialog(Dialog):
    def offers(self, place: Place, filters: Filters) -> bool:
        return place.tag is not None

    def bind(self, user: User, place: Place, data: QueryDict | None) -> dict[str, Any]:
        return {"tag": place.tag, "form": TagForm(data, instance=place.tag)}


class RenameTag(TagDialog):
    name = "rename-tag"
    label = _("Rename tag")
    icon = "pencil"

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        form = bound["form"]
        if not form.is_valid():
            return None
        return paths.library_path(filters, name=form.save().name)


class DeleteTag(TagDialog):
    name = "delete-tag"
    label = _("Delete tag")
    icon = "trash-2"

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        # The subscriptions stay; only the tag goes.
        bound["tag"].delete()
        return reverse("library:start")


class SubscriptionDialog(Dialog):
    def offers(self, place: Place, filters: Filters) -> bool:
        # A feed reached through a starred or saved item has no subscription.
        return place.subscription is not None

    def bind(self, user: User, place: Place, data: QueryDict | None) -> dict[str, Any]:
        return {"subscription": place.subscription}


class EditSubscription(SubscriptionDialog):
    name = "subscription"
    label = _("Edit subscription")
    icon = "settings-2"

    def bind(self, user: User, place: Place, data: QueryDict | None) -> dict[str, Any]:
        return {
            "subscription": place.subscription,
            "form": SubscriptionForm(data, instance=place.subscription),
        }

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        form = bound["form"]
        if not form.is_valid():
            return None

        # The form has put its settings on the subscription; configure() saves them.
        subscription = form.instance
        library.configure(
            user,
            subscription.pk,
            name=subscription.name,
            delivery=subscription.delivery,
            shorts=subscription.shorts,
            tags=form.cleaned_data["tags"] + form.cleaned_data["new"],
        )

        return paths.library_path(filters, name=str(subscription))


class Unsubscribe(SubscriptionDialog):
    name = "unsubscribe"
    label = _("Unsubscribe")
    icon = "x"
    in_head = False

    def run(self, user: User, filters: Filters, place: Place, bound: dict[str, Any]) -> str | None:
        library.unsubscribe(user, bound["subscription"].pk)
        return reverse("library:start")


DIALOGS = {
    dialog.name: dialog
    for dialog in (ArchiveAll(), RenameTag(), DeleteTag(), EditSubscription(), Unsubscribe())
}


def in_head(place: Place, filters: Filters) -> list[Dialog]:
    """The dialogs the list's head has buttons for."""

    return [d for d in DIALOGS.values() if d.in_head and d.offers(place, filters)]


def offered(place: Place, filters: Filters, name: str) -> Dialog | None:
    """The dialog called `name`, if the list offers it."""

    dialog = DIALOGS.get(name)
    return dialog if dialog and dialog.offers(place, filters) else None
