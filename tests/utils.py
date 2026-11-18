# SPDX-License-Identifier: AGPL-3.0-or-later
import os
import runpy
from unittest import mock

from environs import Env


def evaluate_settings(**environ: str) -> dict:
    """Evaluate the settings module against `environ` alone, without reading `.env`."""
    with mock.patch.dict(os.environ, environ, clear=True), mock.patch.object(Env, "read_env"):
        return runpy.run_module("sikio.settings")


def sign_in_as_admin(client, user) -> None:
    """Signs `user` in with the fresh passkey confirmation that the admin site requires."""
    from django.utils import timezone

    from ithibati import confirmation

    client.force_login(user)
    session = client.session
    session[confirmation.KEY] = {"user": user.pk, "at": timezone.now().timestamp()}
    session.save()
