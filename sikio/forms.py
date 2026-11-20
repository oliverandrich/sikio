# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forms of the library's dialogs."""

from django import forms
from django.utils.translation import gettext_lazy as _

from sikio.models import Tag


class ArchiveAllForm(forms.Form):
    """Which unfinished items Archive all takes."""

    in_progress = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Include items in progress"),
        widget=forms.CheckboxInput(attrs={"class": "size-4 accent-accent"}),
    )


class TagForm(forms.ModelForm):
    """Renames one of the account's tags."""

    class Meta:
        model = Tag
        fields = ["name"]
        error_messages = {"name": {"required": _("A tag needs a name.")}}
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "autofocus": True,
                    "aria-label": _("Name"),
                    "class": "w-full rounded-control border border-control bg-surface px-3 py-2"
                    " text-body text-ink focus-visible:outline-2 focus-visible:outline-accent",
                }
            )
        }

    def clean_name(self) -> str:
        name = self.cleaned_data["name"]
        others = Tag.objects.filter(user=self.instance.user, name__iexact=name)
        if others.exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("Another tag is called that already."))
        return name
