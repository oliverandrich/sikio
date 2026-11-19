# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fetches publisher pictures on the server and caches them in PICTURE_CACHE_DIR.

Direct loading would expose each reader's IP address to the publisher, and the content security
policy blocks it. Each fetch goes through `sikio.feeds.http`, so picture URLs pass the same checks
as feed URLs.

Only raster formats are cached. An SVG can contain script and would be served from this origin.
Every cache path is the directory joined with a SHA-256 digest, never a name from a request.

A page links a picture through `url()`, a signed reference to its candidates. Only signed
references are fetched, so the view is no open proxy.
"""

import hashlib
import os
import re
import tempfile
import time
from base64 import urlsafe_b64encode
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.core import signing
from django.urls import reverse

from sikio.feeds import http
from sikio.models import Entry, Feed

MAX_BYTES = 2_000_000
# A whole fetch per candidate, redirects included. A list page waits on many pictures at once.
FETCH_TIMEOUT = 10
# How long a browser keeps a picture. Its requests stop meanwhile, so no hit renews the file.
BROWSER_MAX_AGE = 7 * 86_400
# A file not served for this long is pruned. It stays well above BROWSER_MAX_AGE for that reason.
MAX_AGE = 30 * 86_400
# A failed candidate waits a day, so every page listing it does not refetch it on each render.
RETRY_AFTER = 86_400
# A busy server or a failed connection may pass sooner.
TRANSIENT_RETRY_AFTER = 600
# A cached picture, a failure marker or an unfinished write. Pruning deletes nothing else.
OWN_FILE = re.compile(r"[A-Za-z0-9_-]{43}(\.failed|\.[^.]+\.partial)?")
SALT = "picture reference"
FALLBACK = "images/picture.svg"
YOUTUBE_SIZES = ("maxresdefault", "mqdefault")


@dataclass(frozen=True)
class Picture:
    # Detected from the file's bytes, never taken from the publisher's Content-Type.
    type: str
    # Read once, so a prune after the lookup cannot remove the file before it is sent.
    body: bytes


def candidates(entry: Entry) -> list[str]:
    """The URLs to try for an entry, best first. The feed icon is the last fallback.

    YouTube serves every thumbnail size under the video id. The feed links the letterboxed 4:3
    size, so the widescreen sizes come first. Not every video has `maxresdefault`.
    """
    if entry.video_id:
        own = [f"https://i.ytimg.com/vi/{entry.video_id}/{size}.jpg" for size in YOUTUBE_SIZES]
    else:
        own = [entry.image_url] if entry.image_url else []
    return own + source_icons(entry.feed)


def source_icons(feed: Feed) -> list[str]:
    """The URLs to try for a feed's icon. An empty list means the feed shows its initial."""
    return [feed.icon_url] if feed.icon_url else []


def reference(urls: list[str], fallback: str = FALLBACK) -> str:
    """A signed reference to `urls` with the static file `fallback`.

    It carries no timestamp, so the same picture always gets the same URL and the browser can
    cache it. The fallback is a static name, resolved when served, since hashed names change.
    """
    return signing.Signer(salt=SALT).sign_object([urls, fallback], compress=True)


def verify(value: str) -> tuple[list[str], str] | None:
    """The candidates and fallback of a valid reference, or None."""
    try:
        urls, fallback = signing.Signer(salt=SALT).unsign_object(value)
    except signing.BadSignature:
        return None
    return urls, fallback


def url(urls: list[str], fallback: str = FALLBACK) -> str:
    """The path of the picture view for `urls`."""
    return reverse("picture", args=[reference(urls, fallback)])


def fetch(urls: list[str]) -> Picture | None:
    """The first candidate that yields a picture, from the cache or freshly fetched.

    A missing or invalid cache file is fetched again, unless that candidate failed recently.
    """
    directory = Path(settings.PICTURE_CACHE_DIR)
    for candidate in urls:
        path = directory / _digest(candidate)
        if picture := _cached(path) or _download(candidate, path):
            return picture
    return None


def prune() -> None:
    """Deletes every cache file not served for MAX_AGE seconds.

    Serving a picture renews its modification time, so the age counts from the last request.
    """
    directory = Path(settings.PICTURE_CACHE_DIR)
    cutoff = time.time() - MAX_AGE
    try:
        paths = list(directory.iterdir())
    except FileNotFoundError:
        return
    for path in paths:
        if OWN_FILE.fullmatch(path.name) and path.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)


def _digest(candidate: str) -> str:
    return urlsafe_b64encode(hashlib.sha256(candidate.encode()).digest()).decode().rstrip("=")


def _cached(path: Path) -> Picture | None:
    try:
        body = path.read_bytes()
    except OSError:
        return None
    if not (kind := _type(body)):
        return None
    # A read-only cache still serves its pictures; only pruning loses the renewed age.
    with suppress(OSError):
        path.touch()
    return Picture(kind, body)


def _download(candidate: str, path: Path) -> Picture | None:
    if _failed_recently(path):
        return None
    try:
        response = http.get(candidate, max_bytes=MAX_BYTES, timeout=FETCH_TIMEOUT)
    except http.FetchError as error:
        return _missed(path, error)
    kind = _type(response.body)
    if response.status != 200 or not _claims_raster(response) or not kind:
        return _missed(path, response)
    try:
        _write(path, response.body)
    except OSError:
        # An unwritable cache loses the picture, not the page.
        return None
    return Picture(kind, response.body)


def _marker(path: Path) -> Path:
    # Its modification time is the time of the next attempt.
    return path.with_name(path.name + ".failed")


def _failed_recently(path: Path) -> bool:
    try:
        return time.time() < _marker(path).stat().st_mtime
    except OSError:
        return False


def _missed(path: Path, result: http.Response | Exception) -> None:
    retry = TRANSIENT_RETRY_AFTER if http.transient(result) else RETRY_AFTER
    now = time.time()
    with suppress(OSError):
        _marker(path).touch()
        os.utime(_marker(path), (now, now + retry))


def _claims_raster(response: http.Response) -> bool:
    # A missing type passes; the magic bytes decide. Some broadcasters send icons without one.
    stated = response.headers.get("content-type", "").lower()
    return not stated or (stated.startswith("image/") and "svg" not in stated)


def _type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


def _write(path: Path, body: bytes) -> None:
    # A temporary file and a rename, so no reader sees a partial file.
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".partial")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(body)
        Path(name).replace(path)
    except OSError:
        Path(name).unlink(missing_ok=True)
        raise
