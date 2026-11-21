# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signals of the project. sikio.receivers connects them.

`library_changed` carries `users`, the ids of the accounts whose lists hold something else now.
Modules that sikio.live imports send it, since they cannot import sikio.live themselves.
"""

from django.dispatch import Signal

library_changed = Signal()
