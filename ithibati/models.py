# SPDX-License-Identifier: AGPL-3.0-or-later
from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class Passkey(models.Model):
    """A WebAuthn credential of an account. An account signs in with passkeys only."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="passkeys"
    )
    credential_id = models.BinaryField(max_length=1023, unique=True)
    # COSE-encoded, as py_webauthn returns it from a registration.
    public_key = models.BinaryField()
    sign_count = models.PositiveBigIntegerField(default=0)
    # WebAuthn's user.id. All passkeys of an account share it, so an authenticator
    # replaces the account's passkey instead of keeping two.
    user_handle = models.BinaryField(max_length=64)
    # Empty shows as "Passkey" in the reader's language.
    label = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return self.label or str(_("Passkey"))


class RecoveryCode(models.Model):
    """A single-use code that signs an account in without a passkey."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recovery_codes"
    )
    code_hash = models.CharField(max_length=64, unique=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.user} · {self.pk}"


class Invitation(models.Model):
    """A link that lets one person create an account. The token travels in the URL fragment."""

    token_hash = models.CharField(max_length=64, unique=True)
    # Says whom the link is for; the invitee chooses the username.
    note = models.CharField(max_length=500)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invitations_sent",
    )
    # Set on the invitation that claims a new instance.
    grants_admin = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.note
