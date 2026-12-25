# SPDX-License-Identifier: AGPL-3.0-or-later
"""A plain django-click command, which never sets up the logger pass_logger needs."""

import djclick as click

from sikio.management.base import pass_logger


@click.command()
@pass_logger
def main(logger):
    logger.info("unreachable")
