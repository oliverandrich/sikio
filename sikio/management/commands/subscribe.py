# SPDX-License-Identifier: AGPL-3.0-or-later
"""Subscribe an account to the feed a link leads to, to try the pipeline without the library.

Entries the feed already lists arrive as new; the library places them from phase 4 on.
"""

from importlib import import_module

import djclick as click
from django.core.management import CommandError
from django.db import transaction

from sikio.feeds import discovery, store
from sikio.models import Delivery, Platforms, Subscription, User

base = import_module("..base", __package__)


@base.command()
@click.argument("username")
@click.argument("url")
@click.option("--pick", type=int, help="Which of several feeds to take, counted from 1.")
@click.option("--delivery", type=click.Choice(Delivery.values), default=Delivery.INBOX.value)
@base.pass_logger
def main(logger, username, url, pick, delivery):
    user = User.objects.filter(username=User.normalize_username(username)).first()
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
    chosen = found[pick - 1]
    parsed = chosen.feed

    subscribed = Subscription.objects.filter(user=user, feed__url=parsed.url).exists()
    # A feed the account follows is found again whatever the platform switch says now.
    if not subscribed and not getattr(Platforms.load(), parsed.kind):
        raise CommandError(f"The platform {parsed.kind} takes no new subscriptions.")

    with transaction.atomic():
        stored = store.store(
            parsed,
            aliases=chosen.aliases,
            etag=chosen.etag,
            last_modified=chosen.last_modified,
        )
        # Created after the store, so its delivery does not place the entries the feed lists now.
        _, created = Subscription.objects.get_or_create(
            user=user, feed=stored.feed, defaults={"delivery": delivery}
        )
    done = "subscribed" if created else "was already subscribed"
    # A private feed URL may carry a token, so the log names the feed by id and title.
    logger.info('%s %s to feed %s "%s".', user.username, done, stored.feed.pk, stored.feed.title)
