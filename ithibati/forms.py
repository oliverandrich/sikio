# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forms of the app. Their labels are evaluated at import, so they translate lazily."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from ithibati import conf
from ithibati.models import Invitation, Passkey


class AccountForm(forms.ModelForm):
    """The new account's username, checked by the user model's own validators and uniqueness."""

    class Meta:
        model = get_user_model()
        fields = [get_user_model().USERNAME_FIELD]


def identifier_errors(identifier: object) -> list[str]:
    """Why a new account could not take `identifier`: the user model's validators and
    uniqueness. Empty when it could."""
    form = AccountForm({get_user_model().USERNAME_FIELD: identifier})
    if form.is_valid():
        return []
    return [str(message) for errors in form.errors.values() for message in errors]


def address_errors(address: str) -> list[str]:
    """Why no account or invitation could take `address`: identifier_errors(), or an open
    invitation that names it already."""
    errors = identifier_errors(address)
    if not errors and Invitation.objects.all().naming(address).exists():
        errors = [str(_("An open invitation names this address already."))]
    return errors


class RecoveryForm(forms.Form):
    code = forms.CharField(max_length=64, strip=True)


class InvitationForm(forms.ModelForm):
    """Names the invitee by a note, or by the address the link goes to for addressed accounts.

    An address is checked like a new account's identifier, and no open invitation may name it.
    """

    class Meta:
        model = Invitation
        fields = ["identifier", "note"]
        labels = {"identifier": _("Their email address"), "note": _("Whom is the link for?")}

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        if conf.identifier() == "email":
            self.fields["identifier"].required = True
            self.fields["note"].label = _("Note (optional)")
        else:
            del self.fields["identifier"]
            self.fields["note"].required = True

    def clean_identifier(self) -> str:
        address = get_user_model().normalize_username(self.cleaned_data["identifier"])
        errors = address_errors(address)
        if errors:
            raise forms.ValidationError(errors)
        return address


class PasskeyLabelForm(forms.ModelForm):
    class Meta:
        model = Passkey
        fields = ["label"]
