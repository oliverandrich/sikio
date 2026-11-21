# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tasks of the project. `manage.py crontask` imports this module to register `@cron` schedules."""

from datetime import timedelta
from functools import partial

from crontask import cron
from django.core.management import call_command
from django.db import transaction
from django.db.models import Case, Exists, F, OuterRef, Q, QuerySet, URLField, Value, When
from django.tasks import DEFAULT_TASK_BACKEND_ALIAS, task, task_backends
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django_pg_sse import broadcast
from django_tasks_db import DatabaseBackend

from sikio import library, live, opml, pictures
from sikio.feeds import discovery, refresh, store
from sikio.models import Feed, Subscription, User

# A claim older than this counts as lost, such as after a worker crash.
# It must outlast the wait of a refresh task in a full queue, or a feed is enqueued twice.


@cron("0 3 * * *")
@task
def prune_task_results() -> None:
    """Delete finished task results older than two weeks from every queue."""
    # prune_db_task_results rejects any other backend.
    if isinstance(task_backends[DEFAULT_TASK_BACKEND_ALIAS], DatabaseBackend):
        call_command("prune_db_task_results", queue_name="*", min_age_days=14, verbosity=0)


@cron("17 * * * *")
@task
def prune_stream_events() -> None:
    """Delete server-sent events older than PG_SSE["RETENTION_HOURS"], the reach of replay."""
    call_command("prune_stream_events", verbosity=0)


def active_feeds():
    """Feeds with at least one unpaused subscription; only these are fetched."""
    return Feed.objects.filter(
        Exists(Subscription.objects.filter(feed=OuterRef("pk"), paused=False))
    )


@cron("17 3 * * *")
@task
def prune_pictures() -> None:
    """Delete cached pictures not served for pictures.MAX_AGE."""
    pictures.prune()


@cron("*/5 * * * *")
@task
def claim_due_feeds() -> None:
    """Claims every due feed with an unpaused subscription and enqueues one refresh for each.

    A feed is stored once, so it is fetched once, however many accounts subscribe to it.
    """
    now = timezone.now()
    # Due within the next minute, so a check is not put off by a full interval.
    claim(
        active_feeds().filter(
            Q(next_check_at__isnull=True) | Q(next_check_at__lte=now + timedelta(minutes=1))
        )
    )


def claim(feeds: QuerySet[Feed], asked_by: int | None = None) -> list[int]:
    """Claims the unclaimed `feeds` and queues one refresh_feed each; returns their ids.

    Another claim of a feed, such as by a second scheduler run, skips it. `asked_by` is the
    account that asked for the checks.
    """
    now = timezone.now()
    with transaction.atomic():
        due = list(
            feeds.filter(store.unclaimed("refresh_claimed_at", now))
            .select_for_update(skip_locked=True)
            .values_list("pk", flat=True)
        )
        Feed.objects.filter(pk__in=due).update(refresh_claimed_at=now)
        # After the commit, so an immediate task backend does not run inside the row locks.
        for feed_id in due:
            transaction.on_commit(partial(refresh_feed.enqueue, feed_id, asked_by))
    return due


@task
def refresh_feed(feed_id: int, asked_by: int | None = None) -> None:
    """Refreshes a claimed feed and releases its claim.

    It refreshes nothing when every subscription was paused or removed while the task waited.
    A failed fetch sets the feed's next check, so the task itself is never retried. `asked_by`
    is the account that asked for the check; its pages load again when the check ends.
    """
    try:
        if feed := active_feeds().filter(pk=feed_id).first():
            refresh.refresh(feed)
    finally:
        Feed.objects.filter(pk=feed_id).update(refresh_claimed_at=None)
        if asked_by is not None:
            live.changed([asked_by])


@task
def fetch_artwork(feed_id: int) -> None:
    """Takes a podcast's artwork from Apple's directory when its feed carries none.

    Some publishers send an empty channel image. A feed that brings its own artwork later
    replaces this one on the next poll. After an unreachable directory the claim stays, so the
    first store after store.CLAIM_TIMEOUT asks again.
    """
    now = timezone.now()
    feed = Feed.objects.filter(store.artwork_due(now), pk=feed_id).first()
    if not feed:
        return
    try:
        artwork = discovery.directory_artwork(feed.title, feed.url)
    except discovery.DiscoveryError:
        return
    Feed.objects.filter(pk=feed_id).update(
        # A poll may have stored the feed's own artwork meanwhile; that artwork stays.
        icon_url=Case(
            When(icon_url="", then=Value(artwork)), default=F("icon_url"), output_field=URLField()
        ),
        artwork_checked_at=now,
        artwork_claimed_at=None,
    )


@task
def import_opml(user_id: int, sources: list[dict], language: str) -> dict:
    """Imports an OPML file's sources for the account; see library.import_sources().

    The import page waits for the result, which goes to the account's pages out of band, in
    the language of the request that started the import. Returns what it sent.
    """
    user = User.objects.get(pk=user_id)
    listed = [opml.Source.from_dict(each) for each in sources]
    report, failure = None, None
    with translation.override(language):
        try:
            rows = opml.reported(library.import_sources(user, listed))
            report = {"rows": rows, "summary": opml.summary(rows)}
        except Exception as error:
            # The page waits for a result, so a failure sends one too.
            failure = error
        context = {"results": report, "stopped": failure is not None, "live": True}
        broadcast(live.topic(user_id), render_to_string("opml_import.html#result", context))
    if failure is not None:
        raise failure
    assert report is not None
    return report
