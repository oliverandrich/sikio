# SPDX-License-Identifier: AGPL-3.0-or-later
"""System checks for settings that the settings module itself cannot refuse."""

from urllib.parse import urlsplit

from django.conf import settings
from django.core.checks import Error
from django.core.exceptions import ImproperlyConfigured

from ithibati import conf as ithibati_conf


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


def check_feed_settings(app_configs, **kwargs) -> list[Error]:
    errors = []
    # claim_due_feeds runs every five minutes, so a shorter interval cannot hold.
    if settings.FEED_POLL_MINUTES < 5:
        errors.append(
            Error(
                f"FEED_POLL_MINUTES must be at least 5, not {settings.FEED_POLL_MINUTES}.",
                hint="Set the FEED_POLL_MINUTES environment variable, such as 60.",
                id="sikio.E002",
            )
        )
    directory = settings.PICTURE_CACHE_DIR
    if directory is None or not directory.is_absolute():
        errors.append(
            Error(
                f"PICTURE_CACHE_DIR must be an absolute path, not {directory!r}.",
                hint="Set the PICTURE_CACHE_DIR environment variable, such as /srv/pictures.",
                id="sikio.E003",
            )
        )
    return errors


def check_source_url(app_configs, **kwargs) -> list[Error]:
    """SOURCE_URL must be an absolute http or https URL, so the source offer leads somewhere."""
    url = urlsplit(settings.SOURCE_URL)
    if url.scheme in ("http", "https") and url.hostname:
        return []
    return [
        Error(
            f"SOURCE_URL must be the address of Sikio's source, not {settings.SOURCE_URL!r}.",
            hint="Set the SOURCE_URL environment variable, such as https://github.com/you/sikio.",
            id="sikio.E004",
        )
    ]


def _https_origin(name: str, example: str, error_id: str) -> list[Error]:
    """An https origin: sikio.feeds.http reaches ports 80 and 443, and the API paths follow it."""
    value = getattr(settings, name)
    url = urlsplit(value)
    try:
        port = url.port
    except ValueError:
        port = -1
    # sikio.feeds.http refuses credentials in a URL.
    extra = url.path or url.query or url.fragment or url.username
    if url.scheme == "https" and url.hostname and port is None and not extra:
        return []
    return [
        Error(
            f"{name} must be an https origin, not {value!r}.",
            hint=f"Set the {name} environment variable, such as {example}.",
            id=error_id,
        )
    ]


def check_peertube_search_url(app_configs, **kwargs) -> list[Error]:
    return _https_origin("PEERTUBE_SEARCH_URL", "https://search.joinpeertube.org", "sikio.E008")


def check_mediathek_url(app_configs, **kwargs) -> list[Error]:
    return _https_origin("MEDIATHEK_URL", "https://mediathekviewweb.de", "sikio.E009")


def check_account_identity(app_configs, **kwargs) -> list[Error]:
    try:
        ithibati_conf.identifier()
    except ImproperlyConfigured as error:
        return [
            Error(
                f"ACCOUNT_IDENTITY must be username or email. {error}",
                hint="Set the ACCOUNT_IDENTITY environment variable before the first account.",
                id="sikio.E005",
            )
        ]
    return []


# Without these two, the app starts and /health answers 200, yet pages fail.
# A missing SECRET_KEY answers every page with 500 and missing ALLOWED_HOSTS with 400.
# Django's deploy checks report both only as warnings.


def check_secret_key(app_configs, **kwargs) -> list[Error]:
    if settings.DEBUG:
        return []
    try:
        # Django refuses to return an empty SECRET_KEY.
        if settings.SECRET_KEY:
            return []
    except ImproperlyConfigured:
        pass
    return [
        Error(
            "SECRET_KEY is empty.",
            hint="Set the SECRET_KEY environment variable.",
            id="settings.E001",
        )
    ]


def check_allowed_hosts(app_configs, **kwargs) -> list[Error]:
    if settings.DEBUG or settings.ALLOWED_HOSTS:
        return []
    return [
        Error(
            "ALLOWED_HOSTS is empty.",
            hint="Set the ALLOWED_HOSTS environment variable to the site's host names.",
            id="settings.E002",
        )
    ]
