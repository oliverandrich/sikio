# SPDX-License-Identifier: AGPL-3.0-or-later
"""Serve the project's ASGI application with Granian.

Granian reads further settings from GRANIAN_* environment variables, such as GRANIAN_WORKERS.
"""

import os
import sys
from pathlib import Path

import djclick as click
from django.conf import settings

# The project package, taken from this module's path. mise tasks cannot name it: mise.toml
# must not contain the placeholder.
PACKAGE = __name__.split(".", 1)[0]

# Seconds granian waits for a worker to stop before it kills it. granian waits without limit by
# default, and a server-sent event stream stays open. 5 is below Docker's 10-second stop timeout.
KILL_TIMEOUT = "5"
RELOAD_KILL_TIMEOUT = "1"

# Requests a worker serves at once. granian's default is its backlog of 1024 divided by the
# workers, and every open server-sent event stream is one request.
BACKPRESSURE = "8192"


# Plain djclick, not management.base: the process becomes granian, so a logfile stays empty.
@click.command()
@click.option(
    "--reload", is_flag=True, help="Restart on changes in the project package, templates included."
)
def main(reload):
    base_dir = Path(settings.BASE_DIR)
    argv = [
        sys.executable,
        "-m",
        "granian",
        f"{PACKAGE}.asgi:application",
        # Django has no ASGI lifespan support; asginl skips the handshake granian would log.
        "--interface",
        "asginl",
        "--no-ws",
        "--process-name",
        f"granian [{PACKAGE}]",
        "--working-dir",
        str(base_dir),
    ]
    # The environment, not an option: a granian option would override GRANIAN_WORKERS_KILL_TIMEOUT.
    kill_timeout = RELOAD_KILL_TIMEOUT if reload else KILL_TIMEOUT
    os.environ.setdefault("GRANIAN_WORKERS_KILL_TIMEOUT", kill_timeout)
    os.environ.setdefault("GRANIAN_BACKPRESSURE", BACKPRESSURE)
    if reload:
        # Templates and translations restart the worker too: only runserver clears Django's
        # template cache, and browser-reload refreshes the page after a restart.
        argv += ["--reload", "--reload-paths", str(base_dir / PACKAGE)]
    # execv replaces the process, so unflushed output would be lost.
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, argv)
