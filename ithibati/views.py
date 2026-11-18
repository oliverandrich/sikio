# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages and JSON endpoints of the passkey ceremonies."""

import json
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate, login
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render, resolve_url
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from webauthn import generate_authentication_options, options_to_json
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import UserVerificationRequirement

from ithibati import conf

CHALLENGE_KEY = "ithibati.challenge"


def _issue_challenge(request: HttpRequest, purpose: str, challenge: bytes) -> None:
    # A new challenge replaces the previous one, so each ceremony has at most one open.
    request.session[CHALLENGE_KEY] = {
        "purpose": purpose,
        "value": bytes_to_base64url(challenge),
        "expires": (timezone.now() + conf.challenge_lifetime()).timestamp(),
    }


def _take_challenge(request: HttpRequest, purpose: str) -> bytes | None:
    """The open challenge of `purpose`, removed from the session so it is used once."""
    stored = request.session.pop(CHALLENGE_KEY, None)
    if not stored or stored["purpose"] != purpose:
        return None
    if stored["expires"] < timezone.now().timestamp():
        return None
    return base64url_to_bytes(stored["value"])


def _json_body(request: HttpRequest) -> dict[str, Any]:
    try:
        body = json.loads(request.body)
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _refused(error: str) -> JsonResponse:
    return JsonResponse({"error": error}, status=400)


def _next_url(request: HttpRequest, candidate: Any) -> str:
    if isinstance(candidate, str) and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return resolve_url(settings.LOGIN_REDIRECT_URL)


def login_page(request: HttpRequest) -> HttpResponse:
    context = {"base_template": conf.base_template(), "next": request.GET.get("next", "")}
    return render(request, "ithibati/login.html", context)


@require_POST
def authentication_options(request: HttpRequest) -> HttpResponse:
    # No allowCredentials: the authenticator offers the passkeys it holds for this site.
    options = generate_authentication_options(
        rp_id=conf.rp_id(), user_verification=UserVerificationRequirement.PREFERRED
    )
    _issue_challenge(request, "authentication", options.challenge)
    return HttpResponse(options_to_json(options), content_type="application/json")


@require_POST
def authentication(request: HttpRequest) -> JsonResponse:
    body = _json_body(request)
    challenge = _take_challenge(request, "authentication")
    user = challenge and authenticate(
        request, credential=body.get("credential"), challenge=challenge
    )
    if not user:
        return _refused("passkey_refused")
    login(request, user)
    return JsonResponse({"redirect": _next_url(request, body.get("next"))})
