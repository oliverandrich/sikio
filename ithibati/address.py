# SPDX-License-Identifier: AGPL-3.0-or-later
"""Changes the address that identifies an account, when ITHIBATI["IDENTIFIER"] is "email".

A request mails a link to the new address and stores the request beside the account. Only a
confirmation by the same account writes the address, so the old one holds until then. Sign-in
uses passkeys without an identifier, so passkeys and sessions stay as they are.
"""

import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from ithibati import conf, mail
from ithibati.forms import address_errors, identifier_errors
from ithibati.models import AddressRequest, digest, fragment_link

# Each request mails a typed address, so a day's requests are counted per account.
BUDGET_WINDOW = timedelta(days=1)


class AddressError(Exception):
    """A request or confirmation that changed nothing; the message says why to the account."""


def refusal(user, address: str) -> str | None:
    """Why `user` cannot take `address`, or None."""
    if address == user.get_username():
        return _("This address already identifies your account.")
    errors = address_errors(address)
    return errors[0] if errors else None


def request(user, address: str) -> AddressRequest:
    """Mails a link to `address` and stores the request, replacing an earlier one.

    A failed delivery stores nothing, so an earlier request and its link keep working.
    Raises AddressError.
    """
    if _spent(user):
        raise AddressError(_("Too many requests for a new address. Try again tomorrow."))
    address = get_user_model().normalize_username(address)
    refused = refusal(user, address)
    if refused:
        raise AddressError(refused)
    token = secrets.token_urlsafe(32)
    link = fragment_link("ithibati:address_confirm", token)
    if not mail.send("address_link", address, {"link": link, "address": address}):
        raise AddressError(_("The link could not be sent. Try again."))
    pending, _created = AddressRequest.objects.update_or_create(
        user=user,
        defaults={
            "address": address,
            "token_hash": digest(token),
            "expires_at": timezone.now() + conf.invitation_lifetime(),
        },
    )
    return pending


def confirm(user, token: object) -> tuple[str, bool]:
    """Writes the requested address into the account and tells the old address.

    Returns the new address and whether the notice went out. Raises AddressError for a token
    that is not the account's usable request, or for an address taken meanwhile.
    """
    if not isinstance(token, str) or not token:
        raise AddressError(_("This link is no longer valid. It may have expired or been replaced."))
    with transaction.atomic():
        # One locked query: a request replaced meanwhile has another digest and fails here.
        pending = (
            AddressRequest.objects.select_for_update()
            .filter(user=user, token_hash=digest(token), expires_at__gt=timezone.now())
            .first()
        )
        if pending is None:
            raise AddressError(
                _("This link is no longer valid. It may have expired or been replaced.")
            )
        account = get_user_model().objects.select_for_update().get(pk=user.pk)
        old = account.get_username()
        refused = refusal(account, pending.address)
        if refused:
            raise AddressError(refused)
        setattr(account, get_user_model().USERNAME_FIELD, pending.address)
        try:
            # Another account may take the address between the check and the write.
            with transaction.atomic():
                account.save(update_fields=[get_user_model().USERNAME_FIELD])
        except IntegrityError:
            raise AddressError(identifier_errors(pending.address)[0]) from None
        pending.delete()
    told = mail.send("address_notice", old, {"address": pending.address})
    return pending.address, told


def _spent(user) -> bool:
    """Counts this request; True once the account asked more often than the day allows."""
    key = f"ithibati.address_requests.{user.pk}"
    cache.add(key, 0, timeout=int(BUDGET_WINDOW.total_seconds()))
    try:
        count = cache.incr(key)
    except ValueError:
        # The entry expired between add() and incr(); this request opens a new window.
        cache.set(key, 1, timeout=int(BUDGET_WINDOW.total_seconds()))
        count = 1
    return count > conf.address_requests_per_day()
