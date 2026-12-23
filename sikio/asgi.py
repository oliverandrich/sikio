# SPDX-License-Identifier: AGPL-3.0-or-later
"""ASGI config

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/4.1/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application
from django_static_bundle.asgi import wrap


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sikio.settings")

application = wrap(get_asgi_application(), media=True)
