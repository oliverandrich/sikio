# SPDX-License-Identifier: AGPL-3.0-or-later
import base64
import hashlib
import os
import secrets
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from ithibati import conf


def digest(secret: str) -> str:
    """The stored form of a token or code. They carry 80 bits or more, so SHA-256 suffices."""
    return hashlib.sha256(secret.encode()).hexdigest()


def fragment_link(view_name: str, token: str) -> str:
    """The absolute link to a page with `token` after "#".

    No request carries the fragment, so no access log or Referer records the token.
    """
    return f"{conf.origin()}{reverse(view_name)}#{token}"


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
    user_id: int
    code_hash = models.CharField(max_length=64, unique=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.user} · {self.pk}"

    @classmethod
    def redeem(cls, code: object, user=None) -> tuple[Any, list[str]]:
        """Spends `code` and returns its account, with a new set of codes if it was the last.

        With `user`, only that account's codes count; a stranger's code stays unspent.
        Returns (None, []) for an unknown or spent code, or an inactive account.
        """
        if not isinstance(code, str):
            return None, []
        # People type codes with spaces, hyphens or capitals.
        normal = "".join(code.split()).replace("-", "").lower()
        candidates = cls.objects.filter(code_hash=digest(normal), used_at__isnull=True)
        if user is not None:
            candidates = candidates.filter(user=user)
        found = candidates.first()
        if found is None:
            return None, []
        with transaction.atomic():
            # The account lock makes two last codes spent at once agree on the refill.
            user = get_user_model().objects.select_for_update().get(pk=found.user_id)
            if not user.is_active:
                return None, []
            spent = cls.objects.filter(pk=found.pk, used_at__isnull=True).update(
                used_at=timezone.now()
            )
            if not spent:
                return None, []
            if cls.objects.filter(user=user, used_at__isnull=True).exists():
                return user, []
            return user, cls.replace_for(user)

    @classmethod
    def replace_for(cls, user) -> list[str]:
        """Replaces the account's codes with new ones and returns them in plain text, once."""
        cls.objects.filter(user=user).delete()
        # 10 random bytes, 80 bits, as 16 lower-case base32 characters.
        count = conf.recovery_code_count()
        codes = [base64.b32encode(os.urandom(10)).decode().lower() for _ in range(count)]
        cls.objects.bulk_create(cls(user=user, code_hash=digest(code)) for code in codes)
        return codes


class InvitationQuerySet(models.QuerySet):
    def usable(self):
        return self.filter(accepted_at__isnull=True, expires_at__gt=timezone.now())

    def expired(self):
        """Invitations nobody accepted in time; accepted ones stay as the record."""
        return self.filter(accepted_at__isnull=True, expires_at__lte=timezone.now())

    def naming(self, identifier: str):
        """The usable invitations bound to `identifier`; one open invitation per address."""
        return self.usable().filter(identifier=identifier)


class Invitation(models.Model):
    """A link that lets one person create an account. The token travels in the URL fragment."""

    token_hash = models.CharField(max_length=64, unique=True)
    # Says whom the link is for. Optional when an address names the invitee.
    note = models.CharField(max_length=500, blank=True)
    # The account's identifier when ITHIBATI["IDENTIFIER"] is "email"; empty, the invitee
    # chooses it.
    identifier = models.CharField(max_length=254, blank=True)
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

    objects = InvitationQuerySet.as_manager()

    def __str__(self) -> str:
        return self.identifier or self.note

    @classmethod
    def issue(
        cls, *, note: str = "", identifier: str = "", invited_by=None, grants_admin: bool = False
    ) -> tuple[Invitation, str]:
        """A new invitation and its token. Only the digest is stored; show the token once."""
        token = secrets.token_urlsafe(32)
        invitation = cls.objects.create(
            token_hash=digest(token),
            note=note,
            identifier=identifier,
            invited_by=invited_by,
            grants_admin=grants_admin,
            expires_at=timezone.now() + conf.invitation_lifetime(),
        )
        return invitation, token

    @staticmethod
    def link(token: str) -> str:
        return fragment_link("ithibati:invite", token)

    @classmethod
    def sent_today(cls, user) -> int:
        since = timezone.now() - timedelta(hours=24)
        return cls.objects.filter(invited_by=user, created_at__gte=since).count()

    @classmethod
    def find(cls, token: object) -> Invitation | None:
        """The usable invitation that `token` opens, or None."""
        if not isinstance(token, str) or not token:
            return None
        return cls.objects.filter(token_hash=digest(token)).usable().first()


class AddressRequestQuerySet(models.QuerySet):
    def usable(self):
        return self.filter(expires_at__gt=timezone.now())

    def expired(self):
        return self.filter(expires_at__lte=timezone.now())


class AddressRequest(models.Model):
    """A new address an account asked for, written once the link to it is followed.

    Each account has one request at most; a new one replaces it. The row keeps the digest.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="address_request"
    )
    address = models.CharField(max_length=254)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AddressRequestQuerySet.as_manager()

    def __str__(self) -> str:
        return self.address
