# SPDX-License-Identifier: AGPL-3.0-or-later
"""System checks for the app's settings."""

from django.conf import settings
from django.core.checks import Error

from ithibati import conf

# Backends that keep a mail on this machine, so no invitee receives it.
LOCAL_BACKENDS = {
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.dummy.EmailBackend",
    "django.core.mail.backends.filebased.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
}


def check_mail(app_configs, **kwargs) -> list[Error]:
    """Addressed accounts join through a mailed link, so mail must leave the machine."""
    if settings.DEBUG or conf.identifier() != "email":
        return []
    if (
        settings.EMAIL_BACKEND in LOCAL_BACKENDS
        or settings.DEFAULT_FROM_EMAIL == "webmaster@localhost"
    ):
        return [
            Error(
                "Addressed accounts need a mail server and a sender, or nobody can join.",
                hint="Set EMAIL_BACKEND to a server's and DEFAULT_FROM_EMAIL to its sender.",
                id="ithibati.E001",
            )
        ]
    return []
