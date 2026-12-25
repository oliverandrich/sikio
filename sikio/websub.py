# SPDX-License-Identifier: AGPL-3.0-or-later
"""The WebSub callback at /websub/<token>; see sikio.feeds.hub.

The hub verifies a subscription with a GET and pushes new content with a signed POST. The hub
sends no CSRF token; the callback's token and the signature prove the request instead.
"""

import structlog
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from sikio.feeds import hub
from sikio.models import HubState, HubSubscription

logger = structlog.get_logger(__name__)


@csrf_exempt
@require_http_methods(["GET", "POST"])
def callback(request: HttpRequest, token: str) -> HttpResponse:
    if request.method == "POST":
        return _push(request, token)
    return _verification(request, token)


def _verification(request: HttpRequest, token: str) -> HttpResponse:
    mode = request.GET.get("hub.mode")
    topic = request.GET.get("hub.topic")
    if mode == "subscribe":
        subscription = hub.verify(token, topic, _lease(request.GET.get("hub.lease_seconds")))
        if subscription is None:
            return HttpResponse(status=404)

        logger.debug("websub_verified", feed_id=subscription.feed_id)
        return HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
    if mode == "denied":
        subscription = hub.deny(token, topic)
        if subscription is None:
            return HttpResponse(status=404)

        # A denial is final, so an operator should see it.
        logger.warning("websub_denied", feed_id=subscription.feed_id)
        return HttpResponse()

    # Sikio never asks to unsubscribe, so such a request is not its own.
    return HttpResponse(status=404)


def _push(request: HttpRequest, token: str) -> HttpResponse:
    subscription = HubSubscription.objects.filter(token=token).first()
    if subscription is None:
        # A dropped subscription's token; 410 may end it at the hub.
        return HttpResponse(status=410)

    body = request.body
    if len(body) > hub.MAX_PUSH:
        return HttpResponse(status=413)

    signature = request.headers.get("X-Hub-Signature")
    # A wrong signature or an unverified subscription is acknowledged and ignored, as the
    # spec allows.
    if subscription.state == HubState.ACTIVE and hub.authentic(subscription, signature, body):
        hub.announce(subscription, hub.video_id(body))

    return HttpResponse(status=204)


def _lease(value: str | None) -> int | None:
    try:
        seconds = int(value or "")
    except ValueError:
        return None
    return seconds if seconds > 0 else None
