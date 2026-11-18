# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forms of the app. Their labels are evaluated at import, so they translate lazily."""

from django import forms
from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from ithibati.models import Invitation, Passkey


class AccountForm(forms.ModelForm):
    """The new account's username, checked by the user model's own validators and uniqueness."""

    class Meta:
        model = get_user_model()
        fields = [get_user_model().USERNAME_FIELD]


class RecoveryForm(forms.Form):
    code = forms.CharField(max_length=64, strip=True)


class InvitationForm(forms.ModelForm):
    class Meta:
        model = Invitation
        fields = ["note"]
        labels = {"note": _("Whom is the link for?")}


class PasskeyLabelForm(forms.ModelForm):
    class Meta:
        model = Passkey
        fields = ["label"]
