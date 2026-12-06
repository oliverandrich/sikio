# SPDX-License-Identifier: AGPL-3.0-or-later
"""Static files and media outside DEBUG, served by servestatic in front of Django."""

from urllib.parse import urlsplit

from django.conf import settings
from servestatic import ServeStaticASGI


def _media_headers(headers, path: str, url: str) -> None:
    # Media skips Django's middleware and its Content-Security-Policy. An SVG or HTML upload
    # could otherwise run script on the site's origin.
    headers["X-Content-Type-Options"] = "nosniff"
    headers["Content-Security-Policy"] = "default-src 'none'; sandbox"


def wrap(application):
    """Serve STATIC_ROOT and MEDIA_ROOT in front of `application` when their URLs are local.

    granian offers the ASGI pathsend extension, so granian sends each file without a thread.
    """
    # In DEBUG, urls.py serves the app directories and MEDIA_ROOT through Django.
    if settings.DEBUG:
        return application
    if not urlsplit(settings.MEDIA_URL).netloc:
        application = ServeStaticASGI(
            application,
            root=settings.MEDIA_ROOT,
            prefix=settings.MEDIA_URL,
            # Uploads arrive while the process runs, so each request looks the file up.
            autorefresh=True,
            # Media names carry no hash. Browsers revalidate with the ETag instead.
            max_age=None,
            # The default test takes 12 hex digits before the extension for a content hash.
            immutable_file_test=lambda path, url: False,
            add_headers_function=_media_headers,
            # servestatic sends Access-Control-Allow-Origin: * by default.
            # Other sites could then read media through a signed-in user's browser.
            allow_all_origins=False,
        )
    if not urlsplit(settings.STATIC_URL).netloc:
        # Names with a 12-digit content hash get an immutable ten-year Cache-Control.
        application = ServeStaticASGI(
            application, root=settings.STATIC_ROOT, prefix=settings.STATIC_URL
        )
    return application
