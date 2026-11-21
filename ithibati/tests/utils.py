# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers for ithibati's tests."""

from django.utils import timezone

from ithibati import confirmation


def sign_in_confirmed(client, user) -> None:
    """Signs `user` in with a fresh passkey confirmation, as confirmation_required asks."""
    client.force_login(user)
    session = client.session
    session[confirmation.KEY] = {"user": user.pk, "at": timezone.now().timestamp()}
    session.save()
