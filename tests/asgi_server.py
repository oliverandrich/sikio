# SPDX-License-Identifier: AGPL-3.0-or-later
"""A live server thread that serves the project over ASGI with granian's embedded server.

Django's live server speaks WSGI, which cannot stream a server-sent event response.
Production runs granian over ASGI, so the browser tests run on the same stack.
"""

import asyncio
import socket

from django.core.asgi import get_asgi_application
from django.db import connections
from django.test.testcases import LiveServerThread
from django_pg_sse.hub import get_hub
from granian.constants import Interfaces
from granian.server.embed import Server


def _free_port(address: str) -> int:
    with socket.socket() as probe:
        probe.bind((address, 0))
        return probe.getsockname()[1]


class AsgiLiveServerThread(LiveServerThread):
    """Runs granian in this thread's event loop until terminate() stops it."""

    def run(self):
        if self.connections_override:
            for alias, conn in self.connections_override.items():
                connections[alias] = conn
        try:
            # granian binds an IP address, not a host name such as localhost.
            address = socket.gethostbyname(self.host)
            if self.port == 0:
                self.port = _free_port(address)
            self.server = Server(
                self.static_handler(get_asgi_application()),
                address=address,
                port=self.port,
                interface=Interfaces.ASGINL,
                log_enabled=False,
            )
            # The hook runs once the socket is bound; connections wait in its backlog.
            self.server.on_startup(self.is_ready.set)
            self.loop = asyncio.new_event_loop()
            self.loop.run_until_complete(self.server.serve())
            self.loop.run_until_complete(self._stop_hub())
        except Exception as error:
            # Django's own run() stores any exception; the stubs name only ImproperlyConfigured.
            self.error = error  # pyright: ignore[reportAttributeAccessIssue]
            self.is_ready.set()
        finally:
            connections.close_all()

    def terminate(self):
        if self.is_ready.is_set() and hasattr(self, "loop"):
            self.loop.call_soon_threadsafe(self.server.stop)
        self.join()

    async def _stop_hub(self):
        # The stream hub listens on a connection of its own, which would keep the test
        # database from being dropped.
        if (hub := get_hub(create=False)) is not None:
            await hub.stop()
