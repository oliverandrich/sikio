# SPDX-License-Identifier: AGPL-3.0-or-later
"""A live server thread that serves the project over ASGI with granian's embedded server.

Django's live server speaks WSGI, which cannot stream a server-sent event response.
Production runs granian over ASGI, so the browser tests run on the same stack.
"""

import asyncio
import socket
import time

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


class Counted:
    """Counts the HTTP requests the wrapped application is answering.

    A closed page may leave requests running, such as a beacon on pagehide. The test's flush
    of the database must wait for them.
    """

    def __init__(self, application):
        self.application = application
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.application(scope, receive, send)
        self.active += 1
        try:
            return await self.application(scope, receive, send)
        finally:
            self.active -= 1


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
            self.application = Counted(self.static_handler(get_asgi_application()))
            self.server = Server(
                self.application,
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

    def wait_until_idle(self, seconds: float = 10) -> None:
        """Waits until no request runs; the event loop thread alone changes the count."""
        deadline = time.monotonic() + seconds
        while self.application.active:
            if time.monotonic() > deadline:
                raise TimeoutError(f"{self.application.active} requests still run")
            time.sleep(0.02)

    def terminate(self):
        if self.is_ready.is_set() and hasattr(self, "loop"):
            self.loop.call_soon_threadsafe(self.server.stop)
        self.join()

    async def _stop_hub(self):
        # The stream hub listens on a connection of its own, which would keep the test
        # database from being dropped.
        if (hub := get_hub(create=False)) is not None:
            await hub.stop()
