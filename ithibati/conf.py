# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings of the app, read from the project's ITHIBATI dict.

ORIGIN is required. Every other key has a default.
"""

from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

DEFAULTS: dict[str, Any] = {
    # The public origin, such as https://example.com. Passkeys are bound to its host.
    "ORIGIN": None,
    # Shown by the browser while it creates a passkey.
    "RP_NAME": "",
    "INVITATION_DAYS": 7,
    # How many invitations one account may create in 24 hours.
    "INVITATIONS_PER_DAY": 20,
    # How many address changes one account may ask for in 24 hours; each mails a typed address.
    "ADDRESS_REQUESTS_PER_DAY": 5,
    # How long a passkey confirmation unlocks sensitive actions.
    "CONFIRMATION_SECONDS": 300,
    "RECOVERY_CODES": 12,
    # How long a WebAuthn challenge stays valid.
    "CHALLENGE_SECONDS": 300,
    # The template that every ithibati page extends.
    "BASE_TEMPLATE": "base.html",
    # What identifies an account: "username", or "email" for an address.
    "IDENTIFIER": "username",
}

IDENTIFIERS = ("username", "email")


def _get(name: str) -> Any:
    project = getattr(settings, "ITHIBATI", {})
    unknown = set(project) - set(DEFAULTS)
    if unknown:
        raise ImproperlyConfigured(f"ITHIBATI has unknown keys: {', '.join(sorted(unknown))}.")
    return project.get(name, DEFAULTS[name])


def origin() -> str:
    value = _get("ORIGIN")
    if not value:
        raise ImproperlyConfigured('ITHIBATI["ORIGIN"] must name the public origin.')
    return value.rstrip("/")


def rp_id() -> str:
    return urlsplit(origin()).hostname or ""


def rp_name() -> str:
    return _get("RP_NAME")


def invitation_lifetime() -> timedelta:
    return timedelta(days=_get("INVITATION_DAYS"))


def invitations_per_day() -> int:
    return _get("INVITATIONS_PER_DAY")


def address_requests_per_day() -> int:
    return _get("ADDRESS_REQUESTS_PER_DAY")


def confirmation_window() -> timedelta:
    return timedelta(seconds=_get("CONFIRMATION_SECONDS"))


def recovery_code_count() -> int:
    return _get("RECOVERY_CODES")


def challenge_lifetime() -> timedelta:
    return timedelta(seconds=_get("CHALLENGE_SECONDS"))


def base_template() -> str:
    return _get("BASE_TEMPLATE")


def identifier() -> str:
    """ "username" or "email". The user model's USERNAME_FIELD holds either; its validators
    check the form."""
    value = _get("IDENTIFIER")
    if value not in IDENTIFIERS:
        raise ImproperlyConfigured(
            f"ITHIBATI['IDENTIFIER'] is {value!r}, not one of {IDENTIFIERS}."
        )
    return value
