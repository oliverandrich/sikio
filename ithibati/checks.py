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
# Django's mailer for send_mail() without `using`; the stubs lack django.core.mail.handler.
DEFAULT_MAILER = "default"
# Django's backend for a mailer that names none.
SMTP = "django.core.mail.backends.smtp.EmailBackend"


def check_mail(app_configs, **kwargs) -> list[Error]:
    """Addressed accounts join through a mailed link, so mail must leave the machine."""
    if settings.DEBUG or conf.identifier() != "email":
        return []
    mailer = getattr(settings, "MAILERS", {}).get(DEFAULT_MAILER, {})
    if (
        mailer.get("BACKEND", SMTP) in LOCAL_BACKENDS
        or settings.DEFAULT_FROM_EMAIL == "webmaster@localhost"
    ):
        return [
            Error(
                "Addressed accounts need a mail server and a sender, or nobody can join.",
                hint="Point MAILERS at a mail server and DEFAULT_FROM_EMAIL at its sender.",
                id="ithibati.E001",
            )
        ]
    return []
