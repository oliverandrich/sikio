# SPDX-License-Identifier: AGPL-3.0-or-later
"""An account's library as a document another Sikio instance imports.

The document carries the preferences, the subscriptions with their settings and tags, and the
account's entries with their states. Entries are named by feed URL and external id, never by
database id, and their content stays out: the target fetches every feed again. Passkeys,
recovery codes, sessions and invitations stay out too.

One invalid value refuses the whole file, so an import never applies half of one.
"""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.db.models import Exists, OuterRef, Q

from sikio import library, playback
from sikio.feeds import discovery, parser
from sikio.library import Existing, Source
from sikio.models import (
    URL_LENGTH,
    Delivery,
    Entry,
    Feed,
    PlaybackStatus,
    StartView,
    Subscription,
    Tag,
    User,
)

FORMAT = "sikio-account"
VERSION = 1
# An import fetches every feed, so a file stays bounded.
MAX_BYTES = 5_000_000
MAX_SUBSCRIPTIONS = 500
MAX_ENTRIES = 20_000
# External ids may join a page address and a title, so they may be longer than an address.
MAX_STRING = 8192
# The parser's digest of a guid too long to index; see parser.external_id().
HASHED = re.compile(r"\Asha256:[0-9A-Fa-f]{64}\Z")
MAX_LABEL = 2048
LOCALES = ("", "en", "de")


class TransferError(Exception):
    """A file that is no library document Sikio imports. `reason` names why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Preferences:
    play_on: bool
    start_view: str
    start_tag: str | None
    locale: str


@dataclass(frozen=True)
class EntryRecord:
    """An entry the account had, with its state, star and save."""

    feed_url: str
    external_id: str
    page_url: str | None
    title: str | None
    status: str
    position: float
    duration: float | None
    completed_at: datetime | None
    queue: int | None
    favourite: bool
    saved: bool


@dataclass(frozen=True)
class Document:
    preferences: Preferences
    subscriptions: list[Source]
    entries: list[EntryRecord]


def export(user: User) -> dict:
    """The account's library as plain values for JSON.

    An entry is listed when the account follows its source, starred it or saved it. Archived
    entries are left out unless starred or saved, since a new subscription archives what its
    feed already holds. `queue` numbers the queue from 1.
    """
    start_tag = Tag.objects.filter(pk=user.start_tag_id).values_list("name", flat=True).first()  # pyright: ignore[reportAttributeAccessIssue]
    subscriptions = Subscription.objects.filter(user=user).select_related("feed")
    saved = Exists(User.saved.through.objects.filter(user=user, entry=OuterRef("pk")))
    entries = list(
        library.visible(user)
        # Show notes and search text stay out; up to MAX_ENTRIES rows load at once.
        .only("external_id", "page_url", "title", "feed__url")
        .annotate(saved=saved)
        .filter(~Q(state_status=PlaybackStatus.ARCHIVED) | Q(favourite=True) | Q(saved=True))
        .order_by("feed__url", "external_id")
    )
    queued = sorted(
        (entry for entry in entries if entry.state_queue_rank is not None),
        key=lambda entry: (entry.state_queue_rank, entry.pk),
    )
    places = {entry.pk: n for n, entry in enumerate(queued, 1)}
    return {
        "format": FORMAT,
        "version": VERSION,
        "preferences": {
            "play_on": user.play_on,
            "start_view": user.start_view,
            "start_tag": start_tag,
            "locale": user.locale,
        },
        "subscriptions": [
            {
                "url": subscription.feed.url,
                "kind": subscription.feed.kind,
                "title": _label(subscription.feed.title),
                "name": _label(subscription.name),
                "paused": subscription.paused,
                "delivery": subscription.delivery,
                "shorts": subscription.shorts,
                "tags": sorted(tag.name for tag in subscription.tags.all()),
            }
            for subscription in subscriptions.prefetch_related("tags")
        ],
        "entries": [
            {
                "feed_url": entry.feed.url,
                "external_id": entry.external_id,
                "page_url": entry.page_url or None,
                "title": _label(entry.title),
                "status": entry.state_status,
                "position": entry.state_position or 0,
                "duration": entry.state_duration,
                "completed_at": entry.state_completed_at and entry.state_completed_at.isoformat(),
                "queue": places.get(entry.pk),
                "favourite": entry.favourite,
                "saved": entry.saved,  # pyright: ignore[reportAttributeAccessIssue]
            }
            for entry in entries
            if len(entry.external_id) <= MAX_STRING
        ],
    }


def _label(text: str | None) -> str | None:
    """A title or name for the reader, cut to MAX_LABEL characters."""
    return text[:MAX_LABEL] if text else text


def parse(data: bytes) -> Document:
    """Reads an exported document. Raises TransferError: too_large, invalid, version or
    too_many."""
    if len(data) > MAX_BYTES:
        raise TransferError("too_large")
    try:
        # UTF-8 alone, which an export writes; json.loads() would read UTF-16 too.
        document = json.loads(data.decode("utf-8"))
    except ValueError as error:
        raise TransferError("invalid") from error
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise TransferError("invalid")
    if document.get("version") != VERSION:
        raise TransferError("version")
    subscriptions, entries = document.get("subscriptions"), document.get("entries")
    if not isinstance(subscriptions, list) or not isinstance(entries, list):
        raise TransferError("invalid")
    if len(subscriptions) > MAX_SUBSCRIPTIONS or len(entries) > MAX_ENTRIES:
        raise TransferError("too_many")
    try:
        return Document(
            _preferences(document.get("preferences")),
            [_subscription(each) for each in subscriptions],
            [_entry(each) for each in entries],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise TransferError("invalid") from error


def _text(value: Any, limit: int, *, empty: bool = False, optional: bool = False) -> Any:
    if value is None and optional:
        return None
    if not isinstance(value, str) or len(value) > limit or (not value and not empty):
        raise ValueError(value)
    return value


def _flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(value)
    return value


def _number(value: Any, *, optional: bool = False, positive: bool = False) -> Any:
    """A position, or with `positive` a duration, within the bounds playback.Sample keeps."""
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(value)
    if not playback.valid_position(value) or (positive and value <= 0):
        raise ValueError(value)
    return float(value)


def _choice(value: Any, choices) -> str:
    if value not in choices:
        raise ValueError(value)
    return value


def _preferences(values: Any) -> Preferences:
    return Preferences(
        play_on=_flag(values["play_on"]),
        start_view=_choice(values["start_view"], StartView.values),
        start_tag=_text(values["start_tag"], MAX_LABEL, optional=True),
        # Sikio's Elixir version writes null for no locale.
        locale=_choice("" if values["locale"] is None else values["locale"], LOCALES),
    )


def _subscription(values: Any) -> Source:
    tags = values["tags"]
    if not isinstance(tags, list):
        raise ValueError(tags)
    return Source(
        url=_text(values["url"], URL_LENGTH),
        title=_text(values["title"], MAX_LABEL, empty=True, optional=True) or values["url"],
        tags=tuple(_text(tag, MAX_LABEL) for tag in tags),
        name=_text(values["name"], MAX_LABEL, empty=True, optional=True) or "",
        paused=_flag(values["paused"]),
        delivery=_choice(values["delivery"], Delivery.values),
        shorts=_flag(values["shorts"]),
    )


def _external_id(value: str) -> str:
    """The id as the parser stores it.

    Sikio's Elixir version keeps Mediathek ids of page and title unhashed. It writes a digest in
    upper case.
    """
    if HASHED.match(value):
        return value.lower()
    return parser.external_id(value)


def _entry(values: Any) -> EntryRecord:
    queue = values["queue"]
    if queue is not None and (isinstance(queue, bool) or not isinstance(queue, int) or queue < 1):
        raise ValueError(queue)
    completed = _text(values["completed_at"], 64, optional=True)
    return EntryRecord(
        feed_url=_text(values["feed_url"], URL_LENGTH),
        external_id=_external_id(_text(values["external_id"], MAX_STRING)),
        page_url=_text(values["page_url"], URL_LENGTH, optional=True),
        title=_text(values["title"], MAX_LABEL, empty=True, optional=True),
        status=_choice(values["status"], PlaybackStatus.values),
        # Sikio's Elixir version writes null for an entry never played.
        position=_number(values["position"], optional=True) or 0.0,
        duration=_number(values["duration"], optional=True, positive=True),
        completed_at=datetime.fromisoformat(completed) if completed else None,
        queue=queue,
        favourite=_flag(values["favourite"]),
        saved=_flag(values["saved"]),
    )


def restore(user: User, document: Document) -> dict:
    """Adds the document's library to the account and returns a summary.

    New subscriptions take none of their feed's present entries but those the document lists.
    An existing subscription keeps its settings and gains the document's tags. Every entry
    comes from its source, never from the document; one its feed no longer holds counts as
    missing. Preferences apply only to an account that still has the defaults.
    """
    results = library.import_sources(user, document.subscriptions, existing=Existing.NONE)
    # The account's followed feeds under their stored address and the addresses it listed.
    followed = {
        subscription.feed.url: subscription.feed_id
        for subscription in Subscription.objects.filter(user=user).select_related("feed")
    }
    fresh = set()
    for result in results:
        if result.subscription is not None:
            followed[result.source.url] = result.subscription.feed_id
            if result.status == "imported":
                fresh.add(result.subscription.feed_id)
    feeds = _store_chosen(document.entries, followed) | followed
    found, absent = _resolve(document.entries, feeds)
    recovered = _recover(absent)
    found += recovered
    missing = len(absent) - len(recovered)
    following = set(followed.values())
    _choose(user, found, following)
    written = playback.restore(
        user,
        [
            playback.Restored(
                entry_id=entry_id,
                status=record.status,
                position=record.position,
                duration=record.duration,
                completed_at=record.completed_at,
                queue=record.queue,
                replace=feed_id in fresh,
            )
            for record, entry_id, feed_id in found
        ],
    )
    _apply(user, document.preferences)
    return {
        "subscriptions": {
            "imported": sum(result.status == "imported" for result in results),
            "existing": sum(result.status == "existing" for result in results),
            "failed": [result.source.url for result in results if result.status == "failed"],
        },
        "entries": {"restored": written, "kept": len(found) - written, "missing": missing},
    }


def _store_chosen(entries: list[EntryRecord], followed: dict[str, int]) -> dict[str, int]:
    """Stores the sources of starred or saved entries nobody follows here; their URLs to ids.

    A source whose platform is off stores nothing, so its entries count as missing.
    """
    urls = list(
        dict.fromkeys(
            entry.feed_url
            for entry in entries
            if (entry.favourite or entry.saved) and entry.feed_url not in followed
        )
    )
    return {url: feed.pk for url, _found, feed in _stored(urls, discovery.fetch)}


def _resolve(
    entries: list[EntryRecord], feeds: dict[str, int]
) -> tuple[list[tuple[EntryRecord, int, int]], list[EntryRecord]]:
    """The entries found in their feeds, each with its id and its feed's, and the absent ones."""
    wanted = {
        (feed_id, entry.external_id)
        for entry in entries
        if (feed_id := feeds.get(entry.feed_url)) is not None
    }
    # Chunks by external id across every feed, matched to their feeds here.
    external_ids = sorted({external_id for _feed, external_id in wanted})
    present = {}
    for start in range(0, len(external_ids), 500):
        rows = Entry.objects.filter(
            feed__in={feed for feed, _external_id in wanted},
            external_id__in=external_ids[start : start + 500],
        ).values_list("feed", "external_id", "pk")
        present |= {(feed, ext): pk for feed, ext, pk in rows if (feed, ext) in wanted}
    found, absent = [], []
    for entry in entries:
        feed_id = feeds.get(entry.feed_url)
        if feed_id is not None and (entry_id := present.get((feed_id, entry.external_id))):
            found.append((entry, entry_id, feed_id))
        else:
            absent.append(entry)
    return found, absent


def _recover(absent: list[EntryRecord]) -> list[tuple[EntryRecord, int, int]]:
    """Looks up, through its page, each absent entry the account wanted: queued, in progress,
    starred or saved. Its feed lists only the newest, or dropped it; the page still names it."""
    # Two entries may name one page; the page's own entry is the one with its external id.
    wanted: dict[str, list[EntryRecord]] = {}
    for entry in absent:
        if entry.page_url and _wanted(entry):
            wanted.setdefault(entry.page_url, []).append(entry)
    recovered = []
    for page, looked, feed in _stored(list(wanted), discovery.item):
        entry_id = (
            Entry.objects.filter(feed=feed, external_id=looked.external_id)
            .values_list("pk", flat=True)
            .first()
        )
        matching = [each for each in wanted[page] if each.external_id == looked.external_id]
        if entry_id is not None:
            # An entry stored under another id keeps its page; the first naming it takes it.
            recovered.append(((matching or wanted[page])[0], entry_id, feed.pk))
    return recovered


def _stored[T: (discovery.Found, discovery.Item)](
    urls: list[str], get: Callable[[str], T]
) -> Iterator[tuple[str, T, Feed]]:
    """What `get` finds for each URL, with its feed stored; URLs that fail or whose platform is
    off are left out."""
    for url, got in library.fetched(urls, get=get):
        if isinstance(got, discovery.DiscoveryError):
            continue
        try:
            feed = library.store_found(got if isinstance(got, discovery.Found) else got.found)
        except library.PlatformOffError:
            continue
        yield url, got, feed


def _wanted(entry: EntryRecord) -> bool:
    status = entry.status == PlaybackStatus.IN_PROGRESS
    return bool(entry.queue) or status or entry.favourite or entry.saved


def _choose(user: User, found: list[tuple[EntryRecord, int, int]], following: set[int]) -> None:
    """Stars and saves the found entries as the document says. An entry outside the followed
    feeds stays visible through its star or its save."""
    starred = [entry_id for record, entry_id, _ in found if record.favourite]
    kept = [
        entry_id
        for record, entry_id, feed_id in found
        if record.saved or (not record.favourite and feed_id not in following)
    ]
    for relation, ids in ((User.favourites.through, starred), (User.saved.through, kept)):
        relation.objects.bulk_create(
            [relation(user=user, entry_id=entry_id) for entry_id in ids], ignore_conflicts=True
        )


def _apply(user: User, preferences: Preferences) -> None:
    """Takes the document's preferences when the account still has the defaults."""
    defaults = {
        name: User._meta.get_field(name).get_default()
        for name in ("play_on", "start_view", "locale")
    }
    current = {name: getattr(user, name) for name in defaults}
    if current != defaults or user.start_tag_id is not None:  # pyright: ignore[reportAttributeAccessIssue]
        return
    user.play_on, user.start_view, user.locale = (
        preferences.play_on,
        preferences.start_view,
        preferences.locale,
    )
    user.start_tag = (
        Tag.objects.filter(user=user, name=preferences.start_tag).first()
        if preferences.start_tag
        else None
    )
    user.save(update_fields=["play_on", "start_view", "locale", "start_tag"])
