# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the parts of an HTML page discovery needs: feed links, pictures and YouTube metadata."""

import json
import re
from html.parser import HTMLParser
from operator import itemgetter
from urllib.parse import parse_qs

from sikio.feeds import http
from sikio.feeds.discovery.base import DiscoveryError
from sikio.feeds.parser import YOUTUBE_HOSTS, embedded_video, split_link

FEED_TYPES = ("application/rss+xml", "application/atom+xml")
FEED_PATH = re.compile(r"(?:\.(?:rss|xml)|/(?:feed|rss)/?)\Z", re.IGNORECASE)
INITIAL_DATA = re.compile(r"(?:var\s+)?ytInitialData\s*=\s*(\{.*\});?\s*\Z", re.DOTALL)
# A page read for its pictures: a broadcaster's page or a website's head.
PAGE_BYTES = 2_000_000
# The picture view holds one of a few slots while it reads a page, so a hanging page is cut off.
PAGE_TIMEOUT = 5
# The width in an icon's `sizes`, such as "180x180". Pages are untrusted, so only ASCII digits.
ICON_SIZE = re.compile(r"\A([0-9]{1,5})[xX]")


class Page(HTMLParser):
    """The parts of an HTML page discovery reads: feed links, pictures and YouTube metadata."""

    def __init__(self) -> None:
        super().__init__()

        # Feed links in document order: `<link rel=alternate>` with a feed type, or an `<a>`
        # whose path looks like a feed.
        self.feed_hrefs: list[str] = []
        # Open Graph images come before `image_src`, wherever each stands.
        self.og_images: list[str] = []
        self.image_srcs: list[str] = []
        self.channel_ids: list[str] = []
        # Icons for home screens, and PNG icons, each as (size, href).
        self.touch_icons: list[tuple[int, str]] = []
        self.png_icons: list[tuple[int, str]] = []
        self.initial_data = ""
        # A watch page's publishing time, from its microdata.
        self.published = ""
        # The first YouTube video in a frame or in the Open Graph data.
        self.video_id = ""
        # The configurations of Podigee's players. One may name a script's variable instead of an
        # address; it still counts as a player.
        self.players: set[str] = set()
        self._script: list[str] | None = None

    @classmethod
    def read(cls, body: bytes) -> Page:
        page = cls()
        page.feed(body.decode("utf-8", "replace"))
        page.close()
        return page

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: (value or "").strip() for name, value in attrs}
        rel = values.get("rel", "").lower().split()
        href = values.get("href", "")
        if tag == "link" and "alternate" in rel:
            if values.get("type", "").lower() in FEED_TYPES:
                self.feed_hrefs.append(href)
            self.channel_ids.append(youtube_feed_channel(href))
        elif tag == "a" and FEED_PATH.search(split_link(href).path):
            self.feed_hrefs.append(href)
        elif tag == "link" and "image_src" in rel:
            self.image_srcs.append(href)
        elif tag == "link" and {"apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel):
            self.touch_icons.append((_icon_size(values), href))
        elif tag == "link" and "icon" in rel:
            # The picture view takes raster images, not SVG or ICO.
            png = split_link(href).path.lower().endswith(".png")
            if png or values.get("type", "").lower() == "image/png":
                self.png_icons.append((_icon_size(values), href))
        elif tag == "iframe":
            self._embed(values.get("src", ""))
        elif tag == "meta":
            if values.get("property") == "og:video":
                self._embed(values.get("content", ""))
            # The Open Graph property is meant for `property`; some pages name it with `name`.
            if "og:image" in (values.get("property"), values.get("name")):
                self.og_images.append(values.get("content", ""))
            if values.get("itemprop") == "channelId":
                self.channel_ids.append(values.get("content", ""))
            if values.get("itemprop") == "datePublished" and not self.published:
                self.published = values.get("content", "")
        if tag == "script" and "podigee-podcast-player" in values.get("class", "").split():
            self.players.add(values.get("data-configuration", ""))
        elif tag == "script" and not self.initial_data:
            # Only YouTube's `ytInitialData` script is read; after it, scripts are skipped.
            self._script = []

    def _embed(self, src: str) -> None:
        if not self.video_id:
            self.video_id = embedded_video(src)

    def handle_data(self, data: str) -> None:
        if self._script is not None:
            self._script.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._script is not None:
            text = "".join(self._script)
            if not self.initial_data and "ytInitialData" in text:
                self.initial_data = text
            self._script = None

    def picture(self, base: str) -> str:
        return next(
            filter(None, (http.resolve(href, base) for href in self.og_images + self.image_srcs)),
            "",
        )

    def channel_id(self) -> str:
        """The channel id from the feed link, the metadata tag or `ytInitialData`, in that order."""

        return next(filter(None, self.channel_ids), "") or self._metadata_id()

    def _metadata_id(self) -> str:
        try:
            channel_id = self.data()["metadata"]["channelMetadataRenderer"]["externalId"]
        except KeyError, TypeError:
            return ""
        return channel_id if isinstance(channel_id, str) else ""

    def description(self) -> str:
        """A watch page's video description from `ytInitialData`, or ""."""

        try:
            parts = self.data()["contents"]["twoColumnWatchNextResults"]["results"]["results"]
            text = next(
                part["videoSecondaryInfoRenderer"]["attributedDescription"]["content"]
                for part in parts["contents"]
                if "videoSecondaryInfoRenderer" in part
            )
        except KeyError, TypeError, StopIteration:
            return ""

        return text if isinstance(text, str) else ""

    def data(self) -> dict:
        """YouTube's `ytInitialData`, or {} when the page holds none or it does not parse."""

        if not (match := INITIAL_DATA.search(self.initial_data.strip())):
            return {}

        try:
            data = json.loads(match[1])
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}


def _icon_size(values: dict[str, str]) -> int:
    """The width an icon's `sizes` names, such as 180 for "180x180"; 0 without a plain one."""

    found = ICON_SIZE.match(values.get("sizes", ""))
    return int(found[1]) if found else 0


def page_picture(url: str) -> str:
    """The preview picture a web page names, such as a broadcaster's page of a programme.

    Raises DiscoveryError "unavailable" when the page may answer later, else "not_found".
    """

    found, base = _head_page(url)
    if picture := found.picture(base):
        return picture
    raise DiscoveryError("not_found")


def site_icon(url: str) -> str:
    """The icon a website names for home screens: its largest `apple-touch-icon`.

    Without one, its largest PNG icon stands in, else `/apple-touch-icon.png`, where many sites
    serve one unnamed. Raises DiscoveryError as page_picture() does.
    """

    found, base = _head_page(url)
    for icons in (found.touch_icons, found.png_icons):
        ranked = sorted(icons, key=itemgetter(0), reverse=True)
        if icon := next(filter(None, (http.resolve(href, base) for _size, href in ranked)), None):
            return icon
    return http.resolve("/apple-touch-icon.png", base) or ""


def _head_page(url: str) -> tuple[Page, str]:
    """A page read for what its head names, and the URL that answered."""

    try:
        response = http.get(url, max_bytes=PAGE_BYTES, timeout=PAGE_TIMEOUT)
    except http.FetchError as error:
        raise DiscoveryError("unavailable" if http.transient(error) else "not_found") from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")
    return Page.read(response.body), response.url


def youtube_feed_channel(href: str) -> str:
    """The channel id of a YouTube channel feed URL, or ""."""

    parts = split_link(href)
    if parts.hostname in YOUTUBE_HOSTS and parts.path == "/feeds/videos.xml":
        return parse_qs(parts.query).get("channel_id", [""])[0]
    return ""
