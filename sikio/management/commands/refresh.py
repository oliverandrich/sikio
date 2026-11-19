# SPDX-License-Identifier: AGPL-3.0-or-later
"""Refresh one feed now, named by its id, its URL or one of its aliases."""

from importlib import import_module

import djclick as click
from django.core.management import CommandError
from django.db.models import Q

from sikio.feeds import refresh
from sikio.models import Entry, Feed

base = import_module("..base", __package__)


@base.command()
@click.argument("key")
@base.pass_logger
def main(logger, key):
    named = Q(url=key) | Q(aliases__url=key)
    if key.isdigit():
        named |= Q(pk=int(key))
    feed = Feed.objects.filter(named).distinct().first()
    if not feed:
        raise CommandError(f"No feed {key}.")
    polled = refresh.refresh(feed)
    feed.refresh_from_db()
    if polled.error:
        result = f"failed: {polled.error}"
    elif polled.not_modified:
        result = "not modified"
    else:
        result = f"ok, {Entry.objects.filter(feed=feed).count()} entries"
    # A private feed URL may carry a token, so the log names the feed by id and title.
    logger.info(
        'Feed %s "%s": %s; next check at %s.', feed.pk, feed.title, result, feed.next_check_at
    )
