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

from sikio import paths, playback
from sikio.forms import ArchiveAllForm, TagForm
from sikio.library import Filters
from sikio.models import Tag, User


class Dialog:
    name: str
    label: Promise
    icon: str
    # The head offers it only for a list with items.
    needs_items = False

    @property
    def template(self) -> str:
        return f"dialogs/{self.name}.html"

    def offers(self, filters: Filters) -> bool:
        raise NotImplementedError

    def bind(self, user: User, filters: Filters, data: QueryDict | None) -> dict[str, Any]:
        """The dialog's form and objects; `data` is the POST, or None to show it unbound."""
        raise NotImplementedError

    def show(self, user: User, filters: Filters) -> dict[str, Any]:
        """What the dialog shows beyond its form."""
        return {}

    def run(self, user: User, filters: Filters, title: str, bound: dict[str, Any]) -> str | None:
        """Does what the dialog confirms; the page to load next, or None for an invalid form."""
        raise NotImplementedError


class ArchiveAll(Dialog):
    name = "archive-all"
    label = _("Archive all")
    icon = "check-check"
    needs_items = True

    def offers(self, filters: Filters) -> bool:
        return filters.status not in ("queue", "heard", "favourites")

    def bind(self, user: User, filters: Filters, data: QueryDict | None) -> dict[str, Any]:
        return {"form": ArchiveAllForm(data)}

    def show(self, user: User, filters: Filters) -> dict[str, Any]:
        # Both counts show at once; the checkbox picks one of them in CSS.
        return {
            "count": playback.markable(user, filters),
            "unstarted": playback.markable(user, filters, in_progress=False),
        }

    def run(self, user: User, filters: Filters, title: str, bound: dict[str, Any]) -> str | None:
        form = bound["form"]
        if not form.is_valid():
            return None
        playback.mark_all(user, filters, in_progress=form.cleaned_data["in_progress"])
        return paths.library_path(filters, name=title)


class TagDialog(Dialog):
    def offers(self, filters: Filters) -> bool:
        return filters.tag is not None

    def bind(self, user: User, filters: Filters, data: QueryDict | None) -> dict[str, Any]:
        tag = Tag.objects.get(user=user, pk=filters.tag)
        return {"tag": tag, "form": TagForm(data, instance=tag)}


class RenameTag(TagDialog):
    name = "rename-tag"
    label = _("Rename tag")
    icon = "pencil"

    def run(self, user: User, filters: Filters, title: str, bound: dict[str, Any]) -> str | None:
        form = bound["form"]
        if not form.is_valid():
            return None
        return paths.library_path(filters, name=form.save().name)


class DeleteTag(TagDialog):
    name = "delete-tag"
    label = _("Delete tag")
    icon = "trash-2"

    def run(self, user: User, filters: Filters, title: str, bound: dict[str, Any]) -> str | None:
        # The subscriptions stay; only the tag goes.
        bound["tag"].delete()
        return reverse("library:start")


DIALOGS = {dialog.name: dialog for dialog in (ArchiveAll(), RenameTag(), DeleteTag())}


def available(filters: Filters) -> list[Dialog]:
    """The dialogs the list `filters` selects offers."""
    return [dialog for dialog in DIALOGS.values() if dialog.offers(filters)]


def offered(filters: Filters, name: str) -> Dialog | None:
    """The dialog called `name`, if the list `filters` selects offers it."""
    return next((dialog for dialog in available(filters) if dialog.name == name), None)
