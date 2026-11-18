# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signals of the app, for the project to act on."""

from django.dispatch import Signal

# Sent with `user` after every session of that account ended, such as to close its streams.
signed_out_everywhere = Signal()
