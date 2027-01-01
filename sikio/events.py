# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who may read which server-sent event topic. django-pg-sse runs the streams.

PG_SSE["CAN_SUBSCRIBE"] in settings.py points here.
"""

from django.http import HttpRequest
from django_pg_sse.permissions import can_subscribe as default_can_subscribe


def can_subscribe(request: HttpRequest, topic: str) -> bool:
    """Decides whether the requesting user may receive the events of `topic`.

    The default opens `public:` topics to everyone and `user:<pk>` to that user.
    Every other kind stays closed. Add a case for each kind of topic the project adds.
    It runs when a stream opens; call close_streams() after taking access away. Logging out closes
    the session's streams. Logging in as another account without logging out closes none, since
    Django then drops the old session without a signal.

    A refused topic gets a 403. In DEBUG, django-htmx replaces the whole page with its empty body.
    """

    # kind, _, key = topic.partition(":")
    # if kind == "room":
    #     return Membership.objects.filter(room=key, user=request.user.pk).exists()
    return default_can_subscribe(request, topic)
