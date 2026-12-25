# SPDX-License-Identifier: AGPL-3.0-or-later
import gzip
import socket
import time
import zlib
from ipaddress import ip_address
from unittest import mock

import httpcore2
import httpx2
from django.test import SimpleTestCase

from sikio.feeds import http
from tests.utils import feed_server


class NormalizeTest(SimpleTestCase):
    def test_a_bare_host_becomes_https(self):
        self.assertEqual(http.normalize(" Example.COM/feed.xml "), "https://example.com/feed.xml")

    def test_drops_the_fragment_and_keeps_the_query(self):
        self.assertEqual(http.normalize("http://example.com/a?b=1#c"), "http://example.com/a?b=1")

    def test_keeps_an_ipv6_literal(self):
        self.assertEqual(http.normalize("https://[2001:4860::1]/"), "https://[2001:4860::1]/")

    def test_web_ports_pass_whatever_the_scheme(self):
        self.assertEqual(http.normalize("http://example.com:443/"), "http://example.com:443/")
        self.assertEqual(http.normalize("https://example.com:443/"), "https://example.com/")

    def test_refuses_what_this_application_must_not_fetch(self):
        for url in (
            "ftp://example.com/feed",
            "file:///etc/passwd",
            "https://user:secret@example.com/",
            "https://example.com:8080/",
            "https://exa_mple.com/",
            "https://bücher.example/",
            "https:///path",
            "https://example.com:99999/",
            "https://example.com/" + "a" * 2048,
            "",
        ):
            with self.subTest(url=url), self.assertRaises(http.UnsafeURLError):
                http.normalize(url)


class ResolveTest(SimpleTestCase):
    def test_a_relative_href_is_next_to_the_document(self):
        resolved = http.resolve("art/1.jpg", "https://example.com/podcast/feed.xml")
        self.assertEqual(resolved, "https://example.com/podcast/art/1.jpg")

    def test_an_empty_href_is_no_link(self):
        # urljoin would return the document itself.
        self.assertIsNone(http.resolve("  ", "https://example.com/feed.xml"))

    def test_an_unsafe_href_is_no_link(self):
        self.assertIsNone(http.resolve("http://localhost:8080/", "https://example.com/"))

    def test_a_malformed_href_is_no_link(self):
        # urljoin refuses an unclosed IPv6 bracket with a ValueError.
        self.assertIsNone(http.resolve("https://[bad/x.m3u8", "https://example.com/"))


class PublicAddressTest(SimpleTestCase):
    def test_refuses_private_and_special_use_addresses(self):
        for address in (
            "0.0.0.0",
            "10.1.2.3",
            "100.64.0.1",
            "127.0.0.1",
            "169.254.169.254",
            "172.16.0.1",
            "192.0.0.1",
            "192.0.2.1",
            "192.168.1.1",
            "198.18.0.1",
            "198.51.100.1",
            "203.0.113.1",
            "224.0.0.1",
            "255.255.255.255",
            "::1",
            "::ffff:127.0.0.1",
            "fe80::1",
            "fc00::1",
            "2001:db8::1",
            "2001:0::1",
            "2002:7f00:1::",
            "3fff::1",
            "ff02::1",
            "ff0e::1",
            # NAT64: maps to 127.0.0.1 on a network with a NAT64 gateway.
            "64:ff9b::7f00:1",
        ):
            with self.subTest(address=address):
                self.assertFalse(http.public_address(ip_address(address)))

    def test_accepts_public_addresses(self):
        for address in ("93.184.215.14", "8.8.8.8", "2606:4700::1111", "2001:4860::8888"):
            with self.subTest(address=address):
                self.assertTrue(http.public_address(ip_address(address)))


class FakeConnector(httpcore2.NetworkBackend):
    """Records each connection and fails for the addresses in `failures`."""

    def __init__(self, failures: dict[str, Exception] | None = None) -> None:
        self.failures = failures or {}
        self.connected: list[tuple[str, int]] = []

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connected.append((host, port))
        if host in self.failures:
            raise self.failures[host]
        return httpcore2.MockStream([])


def addresses(*ips: str):
    return lambda host, port: list(ips)


class PublicBackendTest(SimpleTestCase):
    def backend(self, resolver, connector=None) -> http.PublicBackend:
        return http.PublicBackend(resolver=resolver, connector=connector or FakeConnector())

    def test_connects_to_the_checked_address(self):
        connector = FakeConnector()
        self.backend(addresses("93.184.215.14"), connector).connect_tcp("example.com", 443)
        self.assertEqual(connector.connected, [("93.184.215.14", 443)])

    def test_refuses_a_name_with_one_private_address_among_public_ones(self):
        # A mix of public and private addresses is a DNS rebinding pattern.
        connector = FakeConnector()
        backend = self.backend(addresses("93.184.215.14", "127.0.0.1"), connector)
        with self.assertRaises(http.UnsafeURLError):
            backend.connect_tcp("example.com", 443)
        self.assertEqual(connector.connected, [])

    def test_refuses_an_address_with_a_scope(self):
        # getaddrinfo returns link-local addresses with their interface, such as %en0.
        with self.assertRaises(http.UnsafeURLError):
            self.backend(addresses("fe80::1%en0")).connect_tcp("example.com", 443)

    def test_refuses_other_ports(self):
        with self.assertRaises(http.UnsafeURLError):
            self.backend(addresses("93.184.215.14")).connect_tcp("example.com", 25)

    def test_a_name_without_addresses_is_unavailable(self):
        with self.assertRaises(httpcore2.ConnectError):
            self.backend(addresses()).connect_tcp("example.com", 443)

    def test_tries_the_next_address_when_one_refuses_the_connection(self):
        connector = FakeConnector({"2606:4700::1111": httpcore2.ConnectError("refused")})
        backend = self.backend(addresses("2606:4700::1111", "93.184.215.14"), connector)
        backend.connect_tcp("example.com", 443)
        self.assertEqual(connector.connected, [("2606:4700::1111", 443), ("93.184.215.14", 443)])

    def test_a_timeout_ends_the_attempt(self):
        # A timeout may cost the full connect timeout per address.
        connector = FakeConnector({"93.184.215.14": httpcore2.ConnectTimeout("slow")})
        backend = self.backend(addresses("93.184.215.14", "93.184.215.15"), connector)
        with self.assertRaises(httpcore2.ConnectTimeout):
            backend.connect_tcp("example.com", 443)
        self.assertEqual(len(connector.connected), 1)

    def test_the_system_resolver_puts_ipv4_first(self):
        def getaddrinfo(host, port, *args, **kwargs):
            return [
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:4700::1111", port, 0, 0)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", port)),
            ]

        with mock.patch.object(socket, "getaddrinfo", getaddrinfo):
            self.assertEqual(
                http.system_addresses("example.com", 443), ["93.184.215.14", "2606:4700::1111"]
            )

    def test_the_transport_connects_through_it(self):
        # An address literal resolves without the network and is refused before connecting.
        with httpx2.Client(transport=http.PublicTransport()) as client:
            with self.assertRaises(http.UnsafeURLError):
                client.get("http://127.0.0.1/")


class GetTest(SimpleTestCase):
    def test_returns_the_document(self):
        def handler(request: httpx2.Request) -> httpx2.Response:
            self.assertEqual(request.headers["accept-encoding"], "gzip")
            self.assertEqual(request.headers["if-none-match"], '"v1"')
            self.assertTrue(request.headers["user-agent"].startswith("Sikio/"))
            return httpx2.Response(200, headers={"ETag": '"v2"'}, content=b"<rss/>")

        with feed_server(handler):
            response = http.get("example.com/feed", headers={"If-None-Match": '"v1"'})

        self.assertEqual(
            (response.status, response.headers["etag"], response.body, response.url),
            (200, '"v2"', b"<rss/>", "https://example.com/feed"),
        )

    def test_follows_relative_redirects_and_reports_the_final_url(self):
        def handler(request):
            if request.url.path == "/old":
                return httpx2.Response(301, headers={"Location": "/new"})
            return httpx2.Response(200, content=b"ok")

        with feed_server(handler):
            response = http.get("https://example.com/old")

        self.assertEqual(response.url, "https://example.com/new")

    def test_checks_every_redirect_destination(self):
        for location in ("ftp://example.com/", "https://example.com:8080/"):
            handler = lambda request, location=location: httpx2.Response(  # noqa: E731
                302, headers={"Location": location}
            )
            with self.subTest(location=location), feed_server(handler):
                with self.assertRaises(http.UnsafeURLError):
                    http.get("https://example.com/")

    def test_follows_four_redirects_and_no_more(self):
        def chain(hops):
            def handler(request):
                step = int(request.url.path.strip("/") or 0)
                if step < hops:
                    return httpx2.Response(307, headers={"Location": f"/{step + 1}"})
                return httpx2.Response(200)

            return handler

        with feed_server(chain(4)):
            self.assertEqual(http.get("https://example.com/").url, "https://example.com/4")

        with feed_server(chain(5)), self.assertRaises(http.TooManyRedirectsError):
            http.get("https://example.com/")

    def test_a_redirect_without_one_location_is_unavailable(self):
        with (
            feed_server(lambda request: httpx2.Response(302)),
            self.assertRaises(http.UnavailableError),
        ):
            http.get("https://example.com/")

    def test_a_body_past_the_limit_is_too_large(self):
        with feed_server(lambda request: httpx2.Response(200, content=b"x" * 10)):
            self.assertEqual(http.get("https://example.com/", max_bytes=10).body, b"x" * 10)
            with self.assertRaises(http.TooLargeError):
                http.get("https://example.com/", max_bytes=9)

    def compressed(self, *chunks: bytes, encoding: str = "gzip"):
        """A server that sends `chunks` as they are under `encoding`."""

        class Sent(httpx2.SyncByteStream):
            def __iter__(self):
                yield from chunks

        return feed_server(
            lambda request: httpx2.Response(
                200, headers={"Content-Encoding": encoding}, stream=Sent()
            )
        )

    def test_a_gzip_body_is_decompressed(self):
        body = gzip.compress(b"<rss/>" * 1000)
        for encoding in ("gzip", "GZIP", "x-gzip"):
            with self.subTest(encoding), self.compressed(body, encoding=encoding):
                self.assertEqual(http.get("https://example.com/").body, b"<rss/>" * 1000)

    def test_a_gzip_body_may_arrive_in_any_pieces_and_members(self):
        body = gzip.compress(b"one ") + gzip.compress(b"two")
        with self.compressed(*(body[n : n + 1] for n in range(len(body)))):
            self.assertEqual(http.get("https://example.com/").body, b"one two")

    def test_an_empty_body_needs_no_gzip_data(self):
        with self.compressed():
            self.assertEqual(http.get("https://example.com/").body, b"")

    def test_the_limit_counts_decompressed_bytes(self):
        body = gzip.compress(b"x" * 10)
        with self.compressed(body):
            self.assertEqual(http.get("https://example.com/", max_bytes=10).body, b"x" * 10)
            with self.assertRaises(http.TooLargeError):
                http.get("https://example.com/", max_bytes=9)

    def test_a_small_body_that_expands_without_end_stops_at_the_limit(self):
        bomb = gzip.compress(bytes(50_000_000))
        produced = []
        real = zlib.decompressobj

        class Counting:
            def __init__(self, *args):
                self.inner = real(*args)

            def __getattr__(self, name):
                return getattr(self.inner, name)

            def decompress(self, *args):
                out = self.inner.decompress(*args)
                produced.append(len(out))
                return out

        with (
            self.compressed(bomb),
            mock.patch.object(http.zlib, "decompressobj", Counting),
            self.assertRaises(http.TooLargeError),
        ):
            http.get("https://example.com/", max_bytes=1000)

        self.assertLessEqual(sum(produced), 1001)

    def test_a_flood_of_empty_gzip_members_stops_at_the_limit(self):
        # Each member decompresses to nothing, so only the bytes received can bound them.
        with self.compressed(gzip.compress(b"") * 1000), self.assertRaises(http.TooLargeError):
            http.get("https://example.com/", max_bytes=1000)

    def test_a_broken_or_cut_off_gzip_body_is_unavailable(self):
        whole = gzip.compress(b"<rss/>" * 1000)
        for sent in (b"<rss/>", whole[:-9], whole + whole[:-9]):
            with self.subTest(sent[-9:]), self.compressed(sent):
                with self.assertRaises(http.UnavailableError):
                    http.get("https://example.com/")

    def test_bytes_after_the_gzip_data_are_ignored(self):
        whole = gzip.compress(b"<rss/>")
        for rest in (b"\r\n", bytes(512), b"\x1f", b"\x1fx", b"x" + whole):
            sent = whole + rest
            for chunks in ((sent,), tuple(sent[n : n + 1] for n in range(len(sent)))):
                with self.subTest(rest[:3], chunks=len(chunks)), self.compressed(*chunks):
                    self.assertEqual(http.get("https://example.com/").body, b"<rss/>")

    def test_any_other_encoding_is_refused(self):
        for encoding in ("br", "deflate", "gzip, gzip"):
            with self.subTest(encoding), self.compressed(b"x", encoding=encoding):
                with self.assertRaises(http.UnsupportedEncodingError):
                    http.get("https://example.com/")

    def test_network_failures_are_unavailable(self):
        for error in (httpx2.ConnectError("refused"), httpx2.ReadTimeout("slow")):

            def handler(request, error=error):
                raise error

            with self.subTest(error=error), feed_server(handler):
                with self.assertRaises(http.UnavailableError):
                    http.get("https://example.com/")

    def test_a_url_httpx2_refuses_is_unsafe(self):
        with feed_server(lambda request: httpx2.Response(200)):
            with self.assertRaises(http.UnsafeURLError):
                http.get("https://example.com/\x00")

    def test_redirects_share_one_timeout(self):
        def handler(request):
            time.sleep(0.03)
            return httpx2.Response(302, headers={"Location": "/again"})

        started = time.monotonic()
        with feed_server(handler), self.assertRaises(http.UnavailableError):
            http.get("https://example.com/", timeout=0.05)

        self.assertLess(time.monotonic() - started, 0.2)

    def test_a_deadline_bounds_every_fetch_inside_it(self):
        def handler(request):
            time.sleep(0.03)
            return httpx2.Response(200, content=b"ok")

        with feed_server(handler), http.deadline(0.05):
            self.assertEqual(http.get("https://example.com/a").body, b"ok")
            with self.assertRaises(http.UnavailableError):
                http.get("https://example.com/b")

        with feed_server(handler):
            self.assertEqual(http.get("https://example.com/c").body, b"ok")

    def test_a_request_without_a_stub_fails_loudly(self):
        # A missing stub must not pass for a plausible server failure.
        with self.assertRaises(AssertionError):
            http.get("https://example.com/")


class PostTest(SimpleTestCase):
    def test_sends_a_form_and_returns_the_answer_without_following_a_redirect(self):
        seen = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append((request.method, request.headers["content-type"], request.content))
            return httpx2.Response(302, headers={"Location": "/elsewhere"})

        with feed_server(handler):
            answer = http.post("https://hub.example/subscribe", {"hub.mode": "subscribe"})

        self.assertEqual(answer.status, 302)
        self.assertEqual(
            seen, [("POST", "application/x-www-form-urlencoded", b"hub.mode=subscribe")]
        )

    def test_refuses_what_get_refuses(self):
        with self.assertRaises(http.UnsafeURLError):
            http.post("ftp://hub.example/subscribe", {})

    def test_sends_json_and_caps_the_answer(self):
        seen = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen.append((request.headers["content-type"], request.content))
            return httpx2.Response(200, content=b"x" * 11)

        with feed_server(handler):
            answer = http.post("https://api.example/query", json={"size": 1}, max_bytes=11)
            with self.assertRaises(http.TooLargeError):
                http.post("https://api.example/query", json={"size": 1}, max_bytes=10)

        self.assertEqual(answer.body, b"x" * 11)
        self.assertEqual(seen[0], ("application/json", b'{"size":1}'))


class TransientTest(SimpleTestCase):
    def test_server_trouble_may_pass(self):
        for status in (408, 429, 500, 503):
            with self.subTest(status=status):
                self.assertTrue(
                    http.transient(http.Response(status, httpx2.Headers(), b"", "https://e.x/"))
                )
        self.assertTrue(http.transient(http.UnavailableError()))

    def test_other_results_stay(self):
        self.assertFalse(http.transient(http.Response(404, httpx2.Headers(), b"", "https://e.x/")))
        self.assertFalse(http.transient(http.UnsafeURLError()))
