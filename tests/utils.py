# SPDX-License-Identifier: AGPL-3.0-or-later
import os
import runpy
from unittest import mock

from environs import Env

# manage.py sets it. settings.SETTINGS_MODULE is None under the test runner's override_settings.
SETTINGS_MODULE = os.environ["DJANGO_SETTINGS_MODULE"]
# The project package, such as acme_shop. Tests import its modules by this name.
PACKAGE = SETTINGS_MODULE.rpartition(".")[0]


def evaluate_settings(**environ: str) -> dict:
    """Evaluate the settings module against `environ` alone, without reading `.env`."""
    with mock.patch.dict(os.environ, environ, clear=True), mock.patch.object(Env, "read_env"):
        return runpy.run_module(SETTINGS_MODULE)


def sign_in_as_admin(client, user) -> None:
    """Signs `user` in with the fresh passkey confirmation that the admin site requires."""
    from ithibati.testing import sign_in_confirmed

    sign_in_confirmed(client, user)


def feed_server(handler):
    """Answers every request of `sikio.feeds.http` with `handler`, through httpx2.MockTransport."""
    import httpx2

    from sikio.feeds import http

    def streamed(request):
        # A Response built from `content` counts as read, so iter_raw() would refuse it. Its
        # stream holds the bytes as sent; `content` would be decompressed.
        answer = handler(request)
        return httpx2.Response(answer.status_code, headers=answer.headers, stream=answer.stream)

    client = httpx2.Client(transport=httpx2.MockTransport(streamed))
    return mock.patch.object(http, "client", lambda: client)


def give_states() -> None:
    """Gives entries made with baker the playback states that store() and subscribe() give.

    Every entry an account sees has a state; see migration 0009, whose backfill this runs.
    """
    from importlib import import_module
    from types import SimpleNamespace

    from django.apps import apps
    from django.db import connection

    migration = import_module(f"{PACKAGE}.migrations.0009_unfinished_states")
    migration.backfill(apps, SimpleNamespace(connection=connection))


# A browser extension's connection, as sikio-extension sends it.
FIREFOX = "https://" + "a1" * 20 + ".extensions.allizom.org/"
CHROME = "https://" + "abcdefghijklmnop" * 2 + ".chromiumapp.org/sikio"
# Sikio's own page, under the test runner's SITE_URL, where a tab reads the code.
TAB = "https://testserver/extension/connected"
VERIFIER = "v" * 64


def challenge(verifier: str = VERIFIER) -> str:
    """The PKCE S256 challenge of `verifier`."""
    import base64
    import hashlib

    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def connect_url(**changes: str) -> str:
    """The connect page as the extension opens it."""
    from urllib.parse import urlencode

    params = {
        "redirect_uri": FIREFOX,
        "state": "s1",
        "code_challenge": challenge(),
        "client": "Sikio for Firefox",
    } | changes
    return f"/extension/connect?{urlencode(params)}"


def query(url: str) -> dict[str, str]:
    """The single values of a URL's query."""
    from urllib.parse import parse_qs, urlsplit

    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def fragment(url: str) -> dict[str, str]:
    """The single values of a URL's fragment, written like a query."""
    from urllib.parse import parse_qs, urlsplit

    return {key: values[0] for key, values in parse_qs(urlsplit(url).fragment).items()}


def addressed():
    """Names accounts by their address, as ACCOUNT_IDENTITY=email does at startup.

    User.USERNAME_FIELD is set when the model loads, so a test switches it on the class.
    The patch works as a context manager and as a decorator of a method or a class.
    """
    from sikio.models import User

    return mock.patch.object(User, "USERNAME_FIELD", "email")
