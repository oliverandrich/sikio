# SPDX-License-Identifier: AGPL-3.0-or-later
"""The forms of the library's dialogs and of the player."""

from typing import Any, cast

from django import forms
from django.conf import settings
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from sikio.library import Existing
from sikio.models import (
    concrete_field,
    TAG_NAME_LENGTH,
    Delivery,
    FeedKind,
    StartView,
    Subscription,
    Tag,
    User,
)
from sikio.playback import Sample


FIELD = (
    "w-full rounded-control border border-control bg-surface px-3 py-2 text-body text-ink"
    " placeholder:text-muted focus-visible:outline-2 focus-visible:outline-accent"
)


# Django copies a widget's attributes per field, so the fields can share them.
CHECKBOX = {"class": "size-4 accent-accent"}


class ArchiveAllForm(forms.Form):
    """Which unfinished items Archive all takes."""

    in_progress = forms.BooleanField(
        required=False,
        initial=True,
        label=_("Include items in progress"),
        widget=forms.CheckboxInput(attrs=CHECKBOX),
    )
    # The item in this tab's player stays unless this is ticked; see dialogs.ArchiveAll.
    with_playing = forms.BooleanField(
        required=False,
        label=_("Also archive the item in the player"),
        widget=forms.CheckboxInput(attrs=CHECKBOX),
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
                    "class": FIELD,
                }
            )
        }

    def clean_name(self) -> str:
        name = self.cleaned_data["name"]
        others = Tag.objects.filter(user=self.instance.user, name__iexact=name)
        if others.exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("Another tag is called that already."))
        return name


# Where a subscription's new items go, named as their place.
DELIVERIES = [
    (Delivery.INBOX, _("The inbox")),
    (Delivery.QUEUE, _("The end of the queue")),
    (Delivery.SKIP, _("The archive, unheard")),
]


class SubscriptionForm(forms.ModelForm):
    """A subscription's name, delivery, Shorts and tags; `library.configure()` saves them.

    The tags are named: those chosen from the account's tags, and new ones in `new`.
    """

    tags = forms.MultipleChoiceField(
        required=False, label=_("Tags"), widget=forms.CheckboxSelectMultiple
    )
    new = forms.CharField(
        required=False,
        label=_("New tags"),
        help_text=_("Separate several tags with commas."),
        widget=forms.TextInput(attrs={"class": FIELD}),
    )

    class Meta:
        model = Subscription
        fields = ["name", "delivery", "shorts"]
        labels = {"name": _("Name"), "delivery": _("New items go to"), "shorts": _("Show Shorts")}
        widgets = {
            "name": forms.TextInput(attrs={"class": FIELD}),
            "delivery": forms.RadioSelect,
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        subscription = self.instance
        names = Tag.objects.filter(user=subscription.user).order_by(Lower("name"))
        tags = cast(forms.MultipleChoiceField, self.fields["tags"])
        tags.choices = [(name, name) for name in names.values_list("name", flat=True)]
        if not self.is_bound:
            self.initial["tags"] = list(subscription.tags.values_list("name", flat=True))

        # A blank name shows the feed's title.
        self.fields["name"].widget.attrs["placeholder"] = subscription.feed.title

        delivery = cast(forms.ChoiceField, self.fields["delivery"])
        delivery.choices = DELIVERIES
        if subscription.feed.kind != FeedKind.YOUTUBE:
            del self.fields["shorts"]

    def clean_new(self) -> list[str]:
        names = [name.strip() for name in self.cleaned_data["new"].split(",") if name.strip()]
        if any(len(name) > TAG_NAME_LENGTH for name in names):
            raise forms.ValidationError(
                _("A tag name has at most %(limit)d characters."),
                params={"limit": TAG_NAME_LENGTH},
            )
        return names


class StartForm(forms.Form):
    """The entry a player starts; an invalid position counts as none."""

    entry = forms.IntegerField()
    position = forms.FloatField(required=False)


class EntryForm(forms.Form):
    """A player's entry."""

    entry = forms.IntegerField()


class SessionForm(EntryForm):
    """A player's entry and the session it holds."""

    session = forms.UUIDField()


class SampleForm(SessionForm):
    """A player's session and sample. FloatField refuses NaN and infinity; Sample checks the
    bounds."""

    duration = forms.FloatField(required=False)
    ended = forms.BooleanField(required=False)

    def clean(self) -> dict[str, Any]:
        """Adds the `sample` the fields describe, or None without a sequence and position."""

        super().clean()
        data = self.cleaned_data
        data["sample"] = None
        if self.errors or data.get("sequence") is None or data.get("position") is None:
            return data

        fields = (data["sequence"], data["position"], data["duration"], data["ended"])
        try:
            data["sample"] = Sample(*fields)
        except ValueError:
            raise forms.ValidationError(_("The sample lies outside the bounds.")) from None

        return data


class ProgressForm(SampleForm):
    """A sample, which progress requires."""

    sequence = forms.IntegerField()
    position = forms.FloatField()


class StopForm(SampleForm):
    """The last sample, which next and close may carry."""

    sequence = forms.IntegerField(required=False)
    position = forms.FloatField(required=False)


class SettingsForm(forms.Form):
    """The account's settings. `only` names the fields to save; the page saves one per change.

    A tag as start page is the choice `tag-<id>`; it replaces the list.
    """

    start = forms.ChoiceField(
        label=_("Start page"), widget=forms.Select(attrs={"class": "settings-select"})
    )
    locale = forms.ChoiceField(
        label=_("Language"),
        choices=[("", _("The browser's language")), *settings.LANGUAGES],
        required=False,
        widget=forms.Select(attrs={"class": "settings-select"}),
    )
    play_on = forms.BooleanField(
        label=_("Play on with the queue"),
        required=False,
        widget=forms.CheckboxInput(
            attrs={"class": "size-5 shrink-0 accent-accent", "aria-describedby": "settings-hint"}
        ),
    )

    def __init__(self, data: Any = None, *, user: User, only: list[str] | None = None):
        tag = concrete_field(User, "start_tag").value_from_object(user)
        initial = {
            "start": f"tag-{tag}" if tag else user.start_view,
            "locale": user.locale,
            "play_on": user.play_on,
        }
        super().__init__(data, initial=initial, auto_id="settings-%s")
        self.user = user

        tags = Tag.objects.filter(user=user).order_by(Lower("name"))
        start = cast(forms.ChoiceField, self.fields["start"])
        start.choices = [
            (StartView.QUEUE, _("Queue")),
            (StartView.INBOX, _("Inbox")),
            *((f"tag-{tag.pk}", tag.name) for tag in tags),
        ]

        # Each control posts itself on change; settings.html gives them a target to inherit.
        for field in self.fields.values():
            field.widget.attrs["hx-post"] = reverse("settings")

        if only is not None:
            for name in [name for name in self.fields if name not in only]:
                del self.fields[name]

    def save(self) -> None:
        """Saves the fields the form holds."""

        data, fields = self.cleaned_data, []
        if "start" in data:
            chosen = data["start"]
            if chosen.startswith("tag-"):
                self.user.start_tag = Tag.objects.get(pk=chosen.removeprefix("tag-"))
            else:
                self.user.start_view, self.user.start_tag = chosen, None
            fields += ["start_view", "start_tag"]

        for name in ("locale", "play_on"):
            if name in data:
                setattr(self.user, name, data[name])
                fields.append(name)

        self.user.save(update_fields=fields)


class SubscribeForm(forms.Form):
    """The choices of a new subscription, with the signed token of its feed; see sikio.sources."""

    token = forms.CharField(widget=forms.HiddenInput)
    existing = forms.ChoiceField(
        label=_("Items so far"),
        choices=Existing.choices,
        initial=Existing.NEWEST,
        widget=forms.RadioSelect(attrs={"class": "accent-accent"}),
    )
    delivery = forms.ChoiceField(
        label=_("New items go to"),
        choices=DELIVERIES,
        initial=Delivery.INBOX,
        widget=forms.RadioSelect(attrs={"class": "accent-accent"}),
    )
