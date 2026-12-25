# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bounded HTTP requests to public addresses only.

Every URL comes from user input or from a subscribed feed, so every request target is untrusted.
A check of the host name alone is open to server-side request forgery (SSRF) and DNS rebinding.
PublicBackend therefore resolves the name where it connects, refuses the name unless every
address is public, and connects to the checked address. TLS still verifies the host name.
"""

import contextvars
import functools
import math
import re
import socket
import time
import zlib
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpcore2
import httpx2

USER_AGENT = "Sikio/0.10 (feed reader)"
PORTS = (80, 443)
# The feed URL has a unique index, and an index entry must fit in an index page.
MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 4
MAX_BYTES = 8_000_000
# What gzip may add to a body that does not shrink, beyond the body's own limit.
GZIP_OVERHEAD = 1024
GZIP_MAGIC = b"\x1f\x8b"
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 10.0
# Bounds a peer that sends data slowly without end, which the read timeout alone does not.
RESPONSE_TIMEOUT = 15.0

# Outside it lie the NAT64 prefix, which can map to private IPv4 addresses, and other special uses.
GLOBAL_UNICAST_V6 = ip_network("2000::/3")
HOST = re.compile(r"\A[a-z0-9.:-]+\Z")
REDIRECTS = (301, 302, 303, 307, 308)


class FetchError(Exception):
    pass


class UnsafeURLError(FetchError):
    """The URL or one of its addresses is not one this application may fetch."""


class UnavailableError(FetchError):
    """A failed lookup, connection or response, or a timeout."""


class TooLargeError(FetchError):
    pass


class TooManyRedirectsError(FetchError):
    pass


class UnsupportedEncodingError(FetchError):
    pass


@dataclass(frozen=True)
class Response:
    status: int
    headers: httpx2.Headers
    body: bytes
    # The URL after redirects.
    url: str


def public_address(address: IPv4Address | IPv6Address) -> bool:
    """A globally routable unicast address, after the IANA special-purpose registries."""

    if not address.is_global or address.is_multicast:
        return False
    return isinstance(address, IPv4Address) or address in GLOBAL_UNICAST_V6


def normalize(url: str) -> str:
    """Parses a pasted URL into one this application may fetch. A bare host gets https."""

    url = url.strip()
    if len(url.encode()) > MAX_URL_LENGTH:
        raise UnsafeURLError(url[:100])

    if "://" not in url:
        url = f"https://{url}"

    try:
        parts = urlsplit(url)
        default = default_port(parts.scheme)
        port = parts.port or default
    except ValueError as error:
        raise UnsafeURLError(url) from error

    host = parts.hostname or ""
    if (
        parts.scheme not in ("http", "https")
        or not HOST.match(host)
        or parts.username is not None
        or port not in PORTS
    ):
        raise UnsafeURLError(url)

    netloc = f"[{host}]" if ":" in host else host
    if port != default:
        netloc = f"{netloc}:{port}"

    return urlunsplit((parts.scheme, netloc, parts.path or "/", parts.query, ""))


def default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def resolve(href: str, base: str) -> str | None:
    """Resolves an href against the URL of its document. Returns None for an unsafe or empty one.

    Unlike normalize(), a relative href stays relative: `art/1.jpg` is a file next to the feed.
    """

    href = href.strip()
    if not href:
        return None

    try:
        return normalize(urljoin(base, href))
    # urljoin() refuses a malformed address, such as an unclosed IPv6 bracket.
    except UnsafeURLError, ValueError:
        return None


def transient(result: Response | Exception) -> bool:
    """A result that may pass on its own: 408, 429, a 5xx or UnavailableError."""

    if isinstance(result, Response):
        return result.status in (408, 429) or result.status >= 500
    return isinstance(result, UnavailableError)


def system_addresses(host: str, port: int) -> list[str]:
    """The addresses of `host`, IPv4 first, in the order a connection tries them."""

    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return []

    ips = [str(info[4][0]) for info in found]
    return sorted(dict.fromkeys(ips), key=lambda ip: ":" in ip)


class PublicBackend(httpcore2.NetworkBackend):
    """Opens connections to public addresses only, checked where the connection is made."""

    def __init__(
        self,
        resolver: Callable[[str, int], list[str]] = system_addresses,
        connector: httpcore2.NetworkBackend | None = None,
    ) -> None:
        self.resolver = resolver
        self.connector = connector or httpcore2.SyncBackend()

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if port not in PORTS:
            raise UnsafeURLError(f"port {port}")

        addresses = self.resolver(host, port)
        if not addresses:
            raise httpcore2.ConnectError(f"no address for {host}")

        # Every address must be public, not only the one used: a mix is a DNS rebinding pattern.
        if not all(public_address(ip_address(address)) for address in addresses):
            raise UnsafeURLError(host)

        *others, last = addresses
        for address in others:
            # Only a refused or unreachable address tries the next one. A ConnectTimeout is no
            # ConnectError and ends the attempt: it may have taken the whole budget already.
            try:
                return self.connector.connect_tcp(
                    address, port, timeout, socket_options=socket_options
                )
            except httpcore2.ConnectError:
                continue

        return self.connector.connect_tcp(last, port, timeout, socket_options=socket_options)


class PublicTransport(httpx2.HTTPTransport):
    """HTTPTransport over PublicBackend.

    HTTPTransport takes no network backend, so this builds its pool instead of calling its
    __init__. The limits are those of httpx2.Limits(): idle connections close after 5 seconds.
    """

    def __init__(self) -> None:
        limits = httpx2.Limits()
        self._pool = httpcore2.ConnectionPool(
            ssl_context=httpx2.create_ssl_context(trust_env=False),
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            network_backend=PublicBackend(),
        )


@functools.cache
def client() -> httpx2.Client:
    """The client every request goes through. Tests replace it with tests.utils.feed_server."""

    return httpx2.Client(transport=PublicTransport(), trust_env=False)


# The monotonic time by which every fetch must end, set by deadline().
_DEADLINE: contextvars.ContextVar[float] = contextvars.ContextVar("deadline", default=math.inf)


@contextmanager
def deadline(seconds: float) -> Generator[None]:
    """Bounds every fetch inside the block, together, to `seconds` from now.

    A thread started inside inherits it only through in_context().
    """

    token = _DEADLINE.set(min(_DEADLINE.get(), time.monotonic() + seconds))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def in_context[**P, T](function: Callable[P, T]) -> Callable[P, T]:
    """`function` run in a copy of the caller's context, for a pool's thread: it keeps the
    deadline."""

    context = contextvars.copy_context()

    @functools.wraps(function)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        # A context runs in one thread at a time, so each call takes its own copy.
        return context.copy().run(function, *args, **kwargs)

    return run


def get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    max_bytes: int = MAX_BYTES,
    timeout: float | None = None,
) -> Response:
    """Fetches `url`, following up to four redirects.

    `timeout` bounds the whole fetch in seconds, every redirect included.
    """

    deadline = time.monotonic() + (math.inf if timeout is None else timeout)
    deadline = min(deadline, _DEADLINE.get())
    for _ in range(MAX_REDIRECTS + 1):
        url = normalize(url)
        response = _fetch(url, headers or {}, max_bytes, deadline)
        if response.status not in REDIRECTS:
            return response

        locations = response.headers.get_list("location")
        if len(locations) != 1:
            raise UnavailableError(f"redirect without one location: {response.status}")
        url = urljoin(url, locations[0])

    raise TooManyRedirectsError(url)


def post(
    url: str,
    form: Mapping[str, str] | None = None,
    *,
    json: object = None,
    max_bytes: int = MAX_BYTES,
    timeout: float | None = None,
) -> Response:
    """Posts `form`, or `json` as JSON, to `url` and returns the answer.

    A redirect is returned, not followed: a redirected POST would arrive without its body.
    """

    deadline = time.monotonic() + (math.inf if timeout is None else timeout)
    deadline = min(deadline, _DEADLINE.get())
    return _fetch(normalize(url), {}, max_bytes, deadline, form=form, json=json, post=True)


class _Gunzip:
    """Decompresses a gzip body piece by piece, never past the room left for it.

    A body may hold several members. What follows the last one, such as padding, is ignored.
    """

    def __init__(self) -> None:
        # The member being read; None before the first, and after the end of each.
        self._member: zlib._Decompress | None = None
        # The first bytes after a member, which tell another one from padding. None before any
        # member ended, since the body must start with one.
        self._after: bytes | None = None

    def read(self, data: bytes, room: int) -> bytes:
        """What `data` adds to the body. One byte more than `room` shows that it is too large."""

        parts = []
        while data and room >= 0:
            if self._member is None:
                if self._after is not None:
                    data = self._after + data
                    if not data.startswith(GZIP_MAGIC):
                        self._after = data[: len(GZIP_MAGIC)]
                        break

                # 16 selects the gzip format, with its checksum.
                self._member = zlib.decompressobj(16 + zlib.MAX_WBITS)

            part = self._member.decompress(data, room + 1)
            parts.append(part)
            room -= len(part)
            data = self._member.unconsumed_tail
            if self._member.eof:
                data = self._member.unused_data
                self._member, self._after = None, b""

        return b"".join(parts)

    def close(self) -> None:
        """Raises zlib.error when the body ended inside a member."""

        if self._member:
            raise zlib.error("incomplete gzip body")


def _fetch(
    url: str,
    headers: Mapping[str, str],
    max_bytes: int,
    deadline: float,
    *,
    form: Mapping[str, str] | None = None,
    json: object = None,
    post: bool = False,
) -> Response:
    started = time.monotonic()
    deadline = min(started + RESPONSE_TIMEOUT, deadline)
    left = deadline - started
    if left <= 0:
        raise UnavailableError("timeout")

    try:
        with client().stream(
            "POST" if post else "GET",
            url,
            data=form,
            json=json,
            headers={"User-Agent": USER_AGENT, **headers, "Accept-Encoding": "gzip"},
            timeout=httpx2.Timeout(min(left, READ_TIMEOUT), connect=min(left, CONNECT_TIMEOUT)),
        ) as answer:
            # A redirect's body is never read.
            if answer.status_code in REDIRECTS:
                return Response(answer.status_code, answer.headers, b"", url)

            encoding = answer.headers.get("content-encoding", "identity").lower()
            if encoding not in ("identity", "gzip", "x-gzip"):
                raise UnsupportedEncodingError(encoding)

            # iter_bytes() would decompress a whole chunk before its size is known.
            gunzip = None if encoding == "identity" else _Gunzip()
            chunks, size, received = [], 0, 0
            for chunk in answer.iter_raw():
                received += len(chunk)
                if gunzip:
                    chunk = gunzip.read(chunk, max_bytes - size)

                chunks.append(chunk)
                size += len(chunk)
                if size > max_bytes or received > max_bytes + GZIP_OVERHEAD:
                    raise TooLargeError(url)
                if time.monotonic() > deadline:
                    raise UnavailableError("timeout")

            if gunzip:
                gunzip.close()

            return Response(answer.status_code, answer.headers, b"".join(chunks), url)
    except httpx2.InvalidURL as error:
        raise UnsafeURLError(url) from error
    except (httpx2.TransportError, zlib.error) as error:
        raise UnavailableError(str(error)) from error
