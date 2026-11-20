# SPDX-License-Identifier: AGPL-3.0-or-later
"""Values every template may need, whichever view renders it."""

from django.conf import settings
from django.http import HttpRequest


def source(request: HttpRequest) -> dict[str, str]:
    """The address of the source code, which every page offers under the AGPL."""
    return {"source_url": settings.SOURCE_URL}
