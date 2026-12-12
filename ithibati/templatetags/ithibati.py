# SPDX-License-Identifier: AGPL-3.0-or-later
"""Template tags of ithibati's pages."""

from django import template
from django.conf import settings
from django.middleware.csrf import get_token
from django.utils.html import format_html

register = template.Library()


@register.simple_tag(takes_context=True)
def csrf_attributes(context) -> str:
    """The CSRF header and token for passkeys.mjs, as data attributes of its element.

    The page renders them, so the script works with any CSRF_COOKIE_NAME, CSRF_HEADER_NAME,
    CSRF_USE_SESSIONS or CSRF_COOKIE_HTTPONLY.
    """
    # CSRF_HEADER_NAME is a WSGI environ key, such as HTTP_X_CSRFTOKEN for X-CSRFToken.
    header = settings.CSRF_HEADER_NAME.removeprefix("HTTP_").replace("_", "-")
    return format_html(
        'data-csrf-header="{}" data-csrf-token="{}"', header, get_token(context["request"])
    )
