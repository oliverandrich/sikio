# SPDX-License-Identifier: AGPL-3.0-or-later
"""Subscribe an account to the feed a link leads to, through `sikio.library.subscribe()`."""

from importlib import import_module

import djclick as click
from django.core.management import CommandError

from sikio import library
from sikio.feeds import discovery
from sikio.models import Delivery, User

base = import_module("..base", __package__)


@base.command()
@click.argument("username")
@click.argument("url")
@click.option("--pick", type=int, help="Which of several feeds to take, counted from 1.")
@click.option("--delivery", type=click.Choice(Delivery.values), default=Delivery.INBOX.value)
@click.option(
    "--existing",
    type=click.Choice(library.Existing.values),
    default=library.Existing.NEWEST.value,
    help="Which of the entries the feed lists now to receive; the others are archived.",
)
@base.pass_logger
def main(logger, username, url, pick, delivery, existing):
    user = User.objects.filter(**{User.USERNAME_FIELD: User.normalize_username(username)}).first()
    if not user:
        raise CommandError(f"No account {username}.")
    try:
        found = discovery.discover(url)
    except discovery.DiscoveryError as error:
        raise CommandError(f"No feed at {url}: {error.reason}.") from error
    if len(found) == 1:
        pick = 1
    if not 1 <= (pick or 0) <= len(found):
        listed = "\n".join(
            f"{n}. {each.feed.title} {each.feed.url}" for n, each in enumerate(found, 1)
        )
        raise CommandError(f"{url} leads to several feeds; choose one with --pick:\n{listed}")
    try:
        subscription, created = library.subscribe(
            user, found[pick - 1], existing=existing, delivery=delivery
        )
    except library.PlatformOffError as error:
        raise CommandError(f"The platform {error.kind} takes no new subscriptions.") from error
    done = "subscribed" if created else "was already subscribed"
    # A private feed URL may carry a token, so the log names the feed by id and title.
    feed = subscription.feed
    logger.info('%s %s to feed %s "%s".', user.get_username(), done, feed.pk, feed.title)
