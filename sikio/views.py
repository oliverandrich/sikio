# SPDX-License-Identifier: AGPL-3.0-or-later
from django.http import HttpRequest, HttpResponseRedirect
from django.templatetags.static import static


def favicon(request: HttpRequest) -> HttpResponseRedirect:
    """Safari asks for /favicon.ico whatever the page links; send it to the hashed file.

    Temporary, not permanent: the hashed name changes with the icon. Resolved per request,
    since the manifest storage needs its manifest to name the file.
    """
    return HttpResponseRedirect(static("images/favicon.ico"))
