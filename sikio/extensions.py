# SPDX-License-Identifier: AGPL-3.0-or-later
"""Connects browser extensions to an account with an authorization code and PKCE (RFC 7636, S256).

The signed-in account confirms on `/extension/connect`. `authorize()` issues a one-time code for
the extension's redirect URI and challenge. The extension exchanges it with its verifier for a
token through `exchange()`. A code serves once, for a minute, and only with both. A token serves
the extension API until the account disconnects it.

Only an extension's own redirect URI passes: Firefox's `extensions.allizom.org`, Chrome's
`chromiumapp.org`, or Sikio's own `/extension/connected` for an extension that connects through a
tab. That page passes only under `SITE_URL`, so the code stays on Sikio's origin.
Any other address would receive the code instead.
"""

import base64
import hashlib
import hmac
import re
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render, resolve_url
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django_htmx.http import HttpResponseClientRedirect

from ithibati import confirmation

from sikio.models import EXTENSION_LABEL_LENGTH, ExtensionGrant, ExtensionToken, User

CODE_LIFETIME = timedelta(seconds=60)
LAST_USE_INTERVAL = timedelta(hours=1)

# `identity.getRedirectURL()` returns these hosts, with an optional path.
REDIRECT_URIS = (
    re.compile(r"https://[0-9a-f]{40}\.extensions\.allizom\.org/[A-Za-z0-9_/-]*"),
    re.compile(r"https://[a-p]{32}\.chromiumapp\.org/[A-Za-z0-9_/-]*"),
)
# The base64url SHA-256 digest of a verifier, without padding.
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")


def is_redirect_uri(uri: object, own: str | None = None) -> bool:
    """An extension's address, or `own`: Sikio's `/extension/connected` under `SITE_URL`."""

    if not isinstance(uri, str):
        return False
    return uri == own or any(each.fullmatch(uri) for each in REDIRECT_URIS)


def is_challenge(value: object) -> bool:
    return isinstance(value, str) and CHALLENGE.fullmatch(value) is not None


def label(client: object) -> str:
    """The name an extension is listed by: its own, trimmed and capped, or a default."""

    name = client.strip()[:EXTENSION_LABEL_LENGTH] if isinstance(client, str) else ""
    return name or "Browser extension"


def authorize(
    user: User, redirect_uri: str, code_challenge: str, client: object, own: str | None = None
) -> str:
    """Issues a one-time code. Raises ValueError for a value the connect page refuses."""

    if not is_redirect_uri(redirect_uri, own) or not is_challenge(code_challenge):
        raise ValueError("refused request")

    code = secrets.token_urlsafe(32)
    ExtensionGrant.objects.create(
        user=user,
        code_digest=_digest(code),
        code_challenge=code_challenge,
        redirect_uri=redirect_uri,
        label=label(client),
        expires_at=timezone.now() + CODE_LIFETIME,
    )

    return code


def exchange(code: str, verifier: str, redirect_uri: str) -> str | None:
    """A token for a code and its verifier, or None.

    The code is deleted on any attempt, so a wrong verifier cannot be retried. The delete also
    decides which of two concurrent exchanges gets the code.
    """

    with transaction.atomic():
        grant = ExtensionGrant.objects.filter(code_digest=_digest(code)).first()
        if grant is None or ExtensionGrant.objects.filter(pk=grant.pk).delete()[0] != 1:
            return None
        if not (
            grant.expires_at > timezone.now()
            and grant.redirect_uri == redirect_uri
            and hmac.compare_digest(_challenge(verifier), grant.code_challenge)
        ):
            return None

        token = secrets.token_urlsafe(32)
        ExtensionToken.objects.create(
            user_id=grant.user_id, token_digest=_digest(token), label=grant.label
        )
        return token


def authenticate(token: str) -> User | None:
    """The active account of a connected extension's token, or None.

    Every API request authenticates, so the last use is written at most once an hour.
    """

    connected = (
        ExtensionToken.objects.filter(token_digest=_digest(token), user__is_active=True)
        .select_related("user")
        .first()
    )
    if connected is None:
        return None

    now = timezone.now()
    if connected.last_used_at is None or now - connected.last_used_at >= LAST_USE_INTERVAL:
        ExtensionToken.objects.filter(pk=connected.pk).update(last_used_at=now)

    return connected.user


def delete_expired() -> int:
    return ExtensionGrant.objects.filter(expires_at__lte=timezone.now()).delete()[0]


def _digest(secret: str) -> bytes:
    # JSON can carry a lone surrogate, which strict UTF-8 refuses.
    return hashlib.sha256(secret.encode(errors="surrogatepass")).digest()


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(_digest(verifier)).rstrip(b"=").decode()


# Views


FIELDS = ("redirect_uri", "state", "code_challenge", "client")
# The page the sign-in link remembers, as {"at": timestamp, "path": path}.
RETURN_KEY = "sikio.extension_return"
# A sign-in after that click, as {"user": pk, "at": timestamp}; see signed_in().
CONFIRMED_KEY = "sikio.extension_confirmed"
RETURN_WINDOW = timedelta(minutes=10)
# The extension's parameters take some 300 bytes; a longer path is no connect page of its.
RETURN_LENGTH = 1000


@require_http_methods(["GET", "POST"])
def connect(request: HttpRequest) -> HttpResponse:
    """The extension's connect page: connects the extension to the signed-in account.

    The extension opens it in a tab or through `identity.launchWebAuthFlow`. Connecting needs a
    recent confirmation, since the token gives lasting access. The answer sends the browser to the
    redirect URI through `HX-Redirect`: after a form's POST, `form-action 'self'` would block it.
    """

    params = {key: value for key in FIELDS if (value := request.GET.get(key)) is not None}

    # SITE_URL names the origin, since DEBUG trusts no proxy's scheme; reverse() adds the
    # prefix of an instance under a path.
    own = f"{settings.SITE_URL}{reverse('extension-connected')}"
    if not is_redirect_uri(params.get("redirect_uri"), own):
        kind = "foreign"
    elif not is_challenge(params.get("code_challenge")):
        kind = "incomplete"
    else:
        kind = "valid"

    confirmed = _confirmed(request)
    action = request.POST.get("action") if request.method == "POST" else None
    if action == "connect" and kind == "valid" and confirmed:
        assert isinstance(request.user, User)
        code = authorize(
            request.user,
            params["redirect_uri"],
            params["code_challenge"],
            params.get("client"),
            own,
        )
        return _back(params, own, code=code)
    if action == "decline" and kind != "foreign":
        error = "access_denied" if kind == "valid" else "invalid_request"
        return _back(params, own, error=error)

    path = request.get_full_path()
    context = {
        "kind": kind,
        "client": label(params.get("client")),
        "confirmed": confirmed,
        "confirm_url": confirmation.confirm_url(path),
        "sign_in_url": f"{reverse('extension-sign-in')}?{urlencode({'return': path})}",
    }
    return render(request, "extension_connect.html", context)


@require_GET
def sign_in(request: HttpRequest) -> HttpResponse:
    """The connect page's sign-in link: remembers the page and opens the sign-in.

    Only this click remembers it, so a crafted link alone confirms no later sign-in.
    """

    path = request.GET.get("return", "")
    if not path.startswith(f"{reverse('extension-connect')}?") or len(path) > RETURN_LENGTH:
        raise Http404
    request.session[RETURN_KEY] = {"at": timezone.now().timestamp(), "path": path}
    return redirect(f"{resolve_url(settings.LOGIN_URL)}?{urlencode({'next': path})}")


def _confirmed(request: HttpRequest) -> bool:
    """A recent confirmation, or a sign-in in this session through the connect page's link.

    That sign-in used a passkey or a recovery code. It counts for connecting only, so it
    unlocks no other page that ithibati's confirmation guards.
    """

    if not request.user.is_authenticated:
        return False
    return confirmation.is_recent(request) or confirmation.is_recent(request, CONFIRMED_KEY)


def signed_in(request: HttpRequest, user: User) -> None:
    """Records a sign-in that follows the sign-in link's click as the confirmation for
    connecting. It runs in the session that signs in, so a sign-in elsewhere confirms nothing."""

    remembered = request.session.pop(RETURN_KEY, None)
    age = timezone.now().timestamp() - remembered["at"] if remembered else -1
    if 0 <= age <= RETURN_WINDOW.total_seconds():
        confirmation.confirm(request, CONFIRMED_KEY, user=user)


def _back(params: dict[str, str], own: str, **values: str) -> HttpResponse:
    # The extension reads this navigation's address and closes its window or tab.
    query = urlencode({**values, "state": params.get("state", "")})
    uri = params["redirect_uri"]

    # On Sikio's own page a fragment keeps the code out of the navigation's request. Without the
    # verifier the code is worthless, so its place in the history is harmless.
    separator = "#" if uri == own else "?"
    return HttpResponseClientRedirect(f"{uri}{separator}{query}")


@require_GET
def connected(request: HttpRequest) -> HttpResponse:
    """The page an extension that connects through a tab reads the code from, then closes."""

    return render(request, "extension_connected.html")


@login_required
@require_GET
def extensions_page(request: HttpRequest) -> HttpResponse:
    """Lists the account's connected extensions."""

    connected = ExtensionToken.objects.filter(user=request.user).order_by("-created_at", "-pk")
    return render(request, "extensions.html", {"extensions": connected})


@login_required
@require_POST
def disconnect(request: HttpRequest, pk: int) -> HttpResponse:
    """Disconnects one of the account's extensions; its token fails at its next request."""

    get_object_or_404(ExtensionToken, pk=pk, user=request.user).delete()
    return redirect("extensions")
