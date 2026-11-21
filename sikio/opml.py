# SPDX-License-Identifier: AGPL-3.0-or-later
"""Subscription lists as OPML, without credentials or playback history.

An export holds sources and their tags only; progress and paused polling stay on this instance,
because OPML files go to other applications. An import's file comes from another application,
so its limits hold while it is read: size, nodes, depth, URL length and distinct sources. A
folder outline tags the sources inside it; the innermost folder applies.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.etree import ElementTree
from xml.parsers import expat

from django.utils.translation import gettext as _

from sikio.feeds import http, refresh
from sikio.feeds.parser import InvalidFeedError, reader
from sikio.models import (
    PLATFORM_OFF,
    TAG_NAME_LENGTH,
    URL_LENGTH,
    Feed,
    Subscription,
    Tag,
    User,
)

MAX_BYTES = 1_000_000
MAX_NODES = 1000
MAX_DEPTH = 32
MAX_SOURCES = 50
# The model's limit for a feed's title.
MAX_TITLE = Feed._meta.get_field("title").max_length or 512


class OPMLError(Exception):
    """A file that is no OPML list Sikio imports. `reason` names why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Source:
    """A feed an OPML file lists, with the names of the folders it stands in."""

    url: str
    title: str
    tags: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        """Plain values, for a signed token or a task's arguments."""
        return {"url": self.url, "title": self.title, "tags": list(self.tags)}

    @classmethod
    def from_dict(cls, values: dict) -> Source:
        return cls(values["url"], values["title"], tuple(values["tags"]))


@dataclass
class _Reading:
    """The state while expat reads a file: open elements, their folders and the sources."""

    path: list[str] = field(default_factory=list)
    # Each open element's folder name, or None, so its end pops it.
    folders: list[str | None] = field(default_factory=list)
    sources: dict[str, Source] = field(default_factory=dict)
    nodes: int = 0
    body: bool = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if self.nodes >= MAX_NODES or len(self.path) >= MAX_DEPTH:
            raise OPMLError("invalid_opml")
        if not self.path and name != "opml":
            raise OPMLError("invalid_opml")
        address = attrs.get("xmlUrl")
        folder = None
        if name == "outline" and address is None:
            folder = attrs.get("text") or attrs.get("title")
        # The innermost enclosing folder, before this outline's own entry.
        around = next((each for each in reversed(self.folders) if each), None)
        self.body = self.body or (name == "body" and self.path == ["opml"])
        self.path.append(name)
        self.folders.append(folder)
        self.nodes += 1
        if name == "outline" and "body" in self.path[:-1] and address is not None:
            self._add(address, attrs, around)

    def end(self, name: str) -> None:
        self.path.pop()
        self.folders.pop()

    def _add(self, address: str, attrs: dict[str, str], folder: str | None) -> None:
        raw = address.strip()
        # Lists often repeat a feed with another host case; the normal form tells them apart.
        try:
            url = http.normalize(raw)
        except http.UnsafeURLError:
            url = raw
        if not url or len(url) > URL_LENGTH:
            raise OPMLError("invalid_opml")
        tags = (folder[:TAG_NAME_LENGTH],) if folder else ()
        if known := self.sources.get(url):
            added = tuple(tag for tag in tags if tag not in known.tags)
            self.sources[url] = Source(known.url, known.title, known.tags + added)
            return
        if len(self.sources) >= MAX_SOURCES:
            raise OPMLError("too_many_sources")
        title = (attrs.get("text") or attrs.get("title") or url)[:MAX_TITLE]
        self.sources[url] = Source(url, title, tags)


def parse(data: bytes) -> list[Source]:
    """The sources an OPML file lists, in its order. Raises OPMLError."""
    if len(data) > MAX_BYTES:
        raise OPMLError("too_large")
    reading = _Reading()
    guarded = reader()
    guarded.StartElementHandler = reading.start
    guarded.EndElementHandler = reading.end
    try:
        guarded.Parse(data, True)
    except (expat.ExpatError, InvalidFeedError) as error:
        raise OPMLError("invalid_opml") from error
    if not reading.body:
        raise OPMLError("invalid_opml")
    if not reading.sources:
        raise OPMLError("no_sources")
    return list(reading.sources.values())


def export(user: User) -> bytes:
    """The account's subscriptions as OPML 2.0: untagged ones at the top, a folder per tag.

    A subscription stands in every folder of its tags.
    """
    subscriptions = list(
        Subscription.objects.filter(user=user).select_related("feed").prefetch_related("tags")
    )
    root = ElementTree.Element("opml", version="2.0")
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "Sikio subscriptions"
    body = ElementTree.SubElement(root, "body")
    folders: dict[Tag, list[Subscription]] = {}
    for subscription in subscriptions:
        tags = subscription.tags.all()
        if not tags:
            _outline(body, subscription)
        for tag in tags:
            folders.setdefault(tag, []).append(subscription)
    for tag in sorted(folders, key=lambda each: each.name.casefold()):
        folder = ElementTree.SubElement(body, "outline", text=tag.name, title=tag.name)
        for subscription in folders[tag]:
            _outline(folder, subscription)
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def _outline(parent: ElementTree.Element, subscription: Subscription) -> None:
    feed = subscription.feed
    ElementTree.SubElement(
        parent, "outline", type="rss", text=feed.title, title=feed.title, xmlUrl=feed.url
    )


def reported(results) -> list[dict]:
    """The rows of an import's result page, from library.import_sources(), in the active
    language; a task's return value, so plain values only."""
    return [
        {
            "url": result.source.url,
            "title": result.source.title,
            "status": result.status,
            "label": _label(result.status, result.reason),
        }
        for result in results
    ]


def _label(status: str, reason: str) -> str:
    match status:
        case "imported":
            return _("Imported")
        case "existing":
            return _("Already subscribed, unchanged")
    # A source fails with a poll's reason, or with library.PLATFORM_OFF_REASON.
    if reason == "platform_off":
        return str(PLATFORM_OFF)
    return refresh.explain(reason)


def summary(rows: list[dict]) -> str:
    """How many sources the import added, found subscribed already and failed."""
    counts = {status: sum(row["status"] == status for row in rows) for status in STATUSES}
    return _("%(imported)d imported · %(existing)d already subscribed · %(failed)d failed") % counts


STATUSES = ("imported", "existing", "failed")
