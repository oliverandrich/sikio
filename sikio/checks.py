# SPDX-License-Identifier: AGPL-3.0-or-later
"""System checks for settings that the settings module itself cannot refuse."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error


def check_site_url(app_configs, **kwargs) -> list[Error]:
    """SITE_URL must be the public HTTPS origin outside DEBUG.

    WebAuthn binds every passkey to its host, so a wrong value locks accounts out.
    """
    url = urlsplit(settings.SITE_URL)
    is_origin = bool(url.netloc) and url.path == "" and not url.query and not url.fragment
    if is_origin and (settings.DEBUG or url.scheme == "https"):
        return []
    return [
        Error(
            f"SITE_URL must be the public origin, such as https://sikio.example, "
            f"not {settings.SITE_URL!r}.",
            hint="Set the SITE_URL environment variable. Outside DEBUG it must use https.",
            id="sikio.E001",
        )
    ]
