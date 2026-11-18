# SPDX-License-Identifier: AGPL-3.0-or-later
"""A plain django-click command, which never sets up the logger pass_logger needs."""

from importlib import import_module

import djclick as click

# A string, so the template repository stays valid Python before startproject renders it.
pass_logger = import_module("sikio.management.base").pass_logger


@click.command()
@pass_logger
def main(logger):
    logger.info("unreachable")
