# SPDX-License-Identifier: AGPL-3.0-or-later
import os
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import httpx2
from django.conf import settings
from django.templatetags.static import static
from django.test import SimpleTestCase, override_settings
from model_bakery import baker
from test_plus.test import TestCase

from sikio import pictures, tasks
from sikio.feeds import http
from sikio.models import Entry, Feed, FeedKind
from tests.feed_fixtures import MAUS_SERIES
from tests.test_feeds_discovery import page, serve
from tests.utils import feed_server

JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 20
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
GIF = b"GIF89a" + b"\0" * 20
WEBP = b"RIFF\0\0\0\0WEBP" + b"\0" * 20
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
DAY = 86_400


def image(body: bytes = JPEG, content_type: str | None = "image/jpeg", status: int = 200):
    headers = {"content-type": content_type} if content_type else {}
    return httpx2.Response(status, headers=headers, content=body)


def cache_dir(test: SimpleTestCase) -> Path:
    """Points PICTURE_CACHE_DIR at a fresh temporary directory for the rest of `test`."""

    directory = Path(test.enterContext(tempfile.TemporaryDirectory()))
    test.enterContext(override_settings(PICTURE_CACHE_DIR=directory))
    return directory


def cached(directory: Path, url: str) -> Path:
    return directory / pictures._digest(url)  # noqa: SLF001


class CandidatesTest(SimpleTestCase):
    def test_a_video_tries_the_widescreen_thumbnails_then_the_feed_icon(self):
        feed = Feed(icon_url="https://example.com/icon.png")
        entry = Entry(feed=feed, video_id="abc", image_url="https://i.ytimg.com/vi/abc/hq.jpg")

        self.assertEqual(
            pictures.candidates(entry),
            [
                "https://i.ytimg.com/vi/abc/maxresdefault.jpg",
                "https://i.ytimg.com/vi/abc/mqdefault.jpg",
                "https://example.com/icon.png",
            ],
        )

    def test_an_episode_tries_its_image_then_the_feed_icon(self):
        feed = Feed(icon_url="https://example.com/icon.png")
        entry = Entry(feed=feed, image_url="https://example.com/episode.jpg")

        self.assertEqual(
            pictures.candidates(entry),
            ["https://example.com/episode.jpg", "https://example.com/icon.png"],
        )

    def test_a_mediathek_programme_tries_its_page_then_its_broadcaster(self):
        feed = Feed(kind=FeedKind.MEDIATHEK, url=MAUS_SERIES)
        entry = Entry(feed=feed, page_url="https://www.ardmediathek.de/video/maus-1")

        self.assertEqual(
            pictures.candidates(entry),
            [
                "page https://www.ardmediathek.de/video/maus-1",
                "icon https://www.daserste.de",
            ],
        )

    def test_a_series_with_an_icon_or_an_unknown_broadcaster_keeps_its_own(self):
        own = Feed(kind=FeedKind.MEDIATHEK, url=MAUS_SERIES, icon_url="https://example.com/i.png")
        self.assertEqual(pictures.source_icons(own), ["https://example.com/i.png"])
        arte = "https://mediathekviewweb.de/feed?query=%21arte+%23x"
        self.assertEqual(pictures.source_icons(Feed(kind=FeedKind.MEDIATHEK, url=arte)), [])

    def test_empty_urls_are_left_out(self):
        self.assertEqual(pictures.candidates(Entry(feed=Feed())), [])
        self.assertEqual(pictures.source_icons(Feed()), [])


class FetchTest(SimpleTestCase):
    def setUp(self):
        self.dir = cache_dir(self)

    def assert_retry_after(self, seconds: int):
        marker = next(self.dir.glob("*.failed"))
        self.assertAlmostEqual(marker.stat().st_mtime, time.time() + seconds, delta=60)

    def fetch(self, *urls: str, answer=None):
        requests = []

        def handler(request):
            requests.append(str(request.url))
            return answer(request) if answer else image()

        with feed_server(handler):
            picture = pictures.fetch(list(urls))

        return picture, requests

    def test_downloads_and_caches_a_picture(self):
        picture, requests = self.fetch("https://example.com/a.jpg")
        assert picture
        self.assertEqual(picture.type, "image/jpeg")
        self.assertEqual(picture.body, JPEG)
        self.assertEqual(cached(self.dir, "https://example.com/a.jpg").read_bytes(), JPEG)
        self.assertEqual(requests, ["https://example.com/a.jpg"])

        again, requests = self.fetch("https://example.com/a.jpg")
        self.assertEqual(again, picture)
        self.assertEqual(requests, [])

    def test_the_file_name_is_a_digest_of_the_url(self):
        self.fetch("https://example.com/../../etc/passwd")
        [path] = self.dir.iterdir()
        self.assertRegex(path.name, r"\A[A-Za-z0-9_-]{43}\Z")

    def test_a_cache_hit_renews_the_modification_time(self):
        self.fetch("https://example.com/a.jpg")
        path = cached(self.dir, "https://example.com/a.jpg")
        os.utime(path, (0, 0))
        self.fetch("https://example.com/a.jpg")
        self.assertGreater(path.stat().st_mtime, time.time() - 60)

    def test_a_read_only_cache_still_serves_its_pictures(self):
        self.fetch("https://example.com/a.jpg")
        with mock.patch.object(Path, "touch", side_effect=PermissionError):
            picture, _ = self.fetch("https://example.com/a.jpg")
        assert picture
        self.assertEqual(picture.body, JPEG)

    def test_the_type_comes_from_the_bytes(self):
        for body, expected in [(PNG, "image/png"), (GIF, "image/gif"), (WEBP, "image/webp")]:
            with self.subTest(expected):
                url = f"https://example.com/{expected}"
                picture, _ = self.fetch(url, answer=lambda _, b=body: image(b, "image/jpeg"))
                assert picture
                self.assertEqual(picture.type, expected)

    def test_a_response_without_a_type_passes_on_its_bytes(self):
        picture, _ = self.fetch("https://example.com/a", answer=lambda _: image(JPEG, None))
        self.assertIsNotNone(picture)

    def test_svg_and_other_documents_are_refused(self):
        refused = [
            (SVG, "image/svg+xml"),
            (JPEG, "image/svg+xml"),
            (JPEG, "text/html"),
            (SVG, None),
            (b"<html></html>", "image/jpeg"),
        ]

        for n, (body, content_type) in enumerate(refused):
            with self.subTest(content_type=content_type, body=body[:5]):
                url = f"https://example.com/{n}"
                picture, _ = self.fetch(url, answer=lambda _, b=body, t=content_type: image(b, t))
                self.assertIsNone(picture)

    def test_the_first_candidate_that_yields_a_picture_wins(self):
        def answer(request):
            return image(status=404) if request.url.path == "/missing.jpg" else image()

        picture, requests = self.fetch(
            "https://example.com/missing.jpg", "https://example.com/b.jpg", answer=answer
        )

        self.assertIsNotNone(picture)
        self.assertEqual(requests, ["https://example.com/missing.jpg", "https://example.com/b.jpg"])

    def test_a_failure_is_not_retried_for_a_day(self):
        _, requests = self.fetch("https://example.com/a", answer=lambda _: image(status=404))
        self.assertEqual(len(requests), 1)
        self.assert_retry_after(pictures.RETRY_AFTER)

        _, requests = self.fetch("https://example.com/a")
        self.assertEqual(requests, [])

    def test_a_transient_failure_is_retried_after_ten_minutes(self):
        self.fetch("https://example.com/a", answer=lambda _: image(status=503))
        self.assert_retry_after(pictures.TRANSIENT_RETRY_AFTER)

    def test_a_refused_connection_is_transient(self):
        def answer(request):
            raise httpx2.ConnectError("refused", request=request)

        self.fetch("https://example.com/a", answer=answer)
        self.assert_retry_after(pictures.TRANSIENT_RETRY_AFTER)

    def test_an_expired_marker_allows_a_new_attempt(self):
        self.fetch("https://example.com/a", answer=lambda _: image(status=404))
        marker = next(self.dir.glob("*.failed"))
        os.utime(marker, (time.time() - 1, time.time() - 1))

        picture, requests = self.fetch("https://example.com/a")

        self.assertIsNotNone(picture)
        self.assertEqual(len(requests), 1)

    def test_an_invalid_cache_file_is_fetched_again(self):
        self.fetch("https://example.com/a.jpg")
        path = cached(self.dir, "https://example.com/a.jpg")
        path.write_bytes(b"garbage")
        picture, requests = self.fetch("https://example.com/a.jpg")
        assert picture

        self.assertEqual(picture.body, JPEG)
        self.assertEqual(len(requests), 1)
        self.assertEqual(path.read_bytes(), JPEG)

    def test_a_slow_server_is_bounded_by_the_fetch_timeout(self):
        with mock.patch.object(pictures.http, "get", side_effect=pictures.http.FetchError) as get:
            pictures.fetch(["https://example.com/a.jpg"])
        self.assertEqual(get.call_args.kwargs["timeout"], pictures.FETCH_TIMEOUT)

    def test_an_unsafe_url_is_a_miss(self):
        picture, requests = self.fetch("http://example.com:8080/a.jpg")
        self.assertIsNone(picture)
        self.assertEqual(requests, [])

    def test_a_missing_cache_directory_is_created(self):
        nested = self.dir / "nested" / "pictures"
        with self.settings(PICTURE_CACHE_DIR=nested):
            picture, _ = self.fetch("https://example.com/a.jpg")
        self.assertIsNotNone(picture)
        self.assertTrue(cached(nested, "https://example.com/a.jpg").exists())

    def test_an_unwritable_cache_is_a_miss(self):
        blocked = self.dir / "file"
        blocked.write_bytes(b"")
        with self.settings(PICTURE_CACHE_DIR=blocked / "pictures"):
            picture, _ = self.fetch("https://example.com/a.jpg")

        self.assertIsNone(picture)
        self.assertEqual(list(self.dir.iterdir()), [blocked])


class PageFetchTest(SimpleTestCase):
    PAGE = "https://www.ardmediathek.de/video/maus-1"

    def setUp(self):
        self.dir = cache_dir(self)

    def fetch(self, candidate: str, routes: dict):
        requested: list[str] = []
        with serve(routes, requested):
            picture = pictures.fetch([candidate])
        return picture, requested

    def test_a_page_picture_is_cached_under_its_page(self):
        routes = {
            self.PAGE: page('<meta property="og:image" content="https://img.example.org/m.jpg">'),
            "https://img.example.org/m.jpg": image(),
        }
        picture, requested = self.fetch(f"page {self.PAGE}", routes)
        assert picture
        self.assertEqual(picture.body, JPEG)
        self.assertEqual(requested, [self.PAGE, "https://img.example.org/m.jpg"])
        self.assertTrue(cached(self.dir, f"page {self.PAGE}").exists())

        _again, requested = self.fetch(f"page {self.PAGE}", routes)
        self.assertEqual(requested, [])

    def test_a_site_icon_without_a_type_passes_on_its_bytes(self):
        # ZDF serves its icon without a content type.
        routes = {
            "https://www.zdf.de/": page('<link rel="apple-touch-icon" href="/t.png">'),
            "https://www.zdf.de/t.png": image(PNG, None),
        }
        picture, _ = self.fetch("icon https://www.zdf.de", routes)
        assert picture

        self.assertEqual(picture.type, "image/png")

    def test_a_page_without_a_picture_waits_a_day_and_a_busy_one_ten_minutes(self):
        for answer, wait in ((page(), pictures.RETRY_AFTER), (image(status=503), 600)):
            with self.subTest(wait=wait):
                for marker in self.dir.glob("*.failed"):
                    marker.unlink()

                picture, _ = self.fetch(f"page {self.PAGE}", {self.PAGE: answer})
                self.assertIsNone(picture)

                marker = next(self.dir.glob("*.failed"))
                self.assertAlmostEqual(marker.stat().st_mtime, time.time() + wait, delta=60)

    def test_a_page_without_a_free_slot_is_skipped_without_a_marker(self):
        # The picture view answers with the fallback; the next view tries again.
        full = threading.BoundedSemaphore(1)
        full.acquire()
        with (
            mock.patch.object(pictures, "_page_slots", full),
            mock.patch.object(pictures, "PAGE_WAIT", 0.01),
        ):
            picture, requested = self.fetch(f"page {self.PAGE}", {})

        self.assertEqual((picture, requested), (None, []))
        self.assertEqual(list(self.dir.glob("*.failed")), [])

    def test_at_most_four_pages_are_read_at_once(self):
        lock, active, most = threading.Lock(), [0], [0]

        def handler(request):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])

            time.sleep(0.05)
            with lock:
                active[0] -= 1

            return httpx2.Response(200, text=page())

        with feed_server(handler), ThreadPoolExecutor(8) as pool:
            fetch = http.in_context(pictures.fetch)
            list(pool.map(lambda n: fetch([f"page https://example.org/{n}"]), range(8)))

        self.assertEqual(most[0], pictures.PAGE_SLOTS)


class PruneTest(TestCase):
    def setUp(self):
        self.dir = cache_dir(self)

    def file(self, name: str, age_days: float) -> Path:
        path = self.dir / name
        path.write_bytes(b"")
        then = time.time() - age_days * DAY
        os.utime(path, (then, then))
        return path

    def test_deletes_its_own_files_not_served_for_thirty_days(self):
        digest = "a" * 43
        old = [
            self.file(digest, 31),
            self.file(f"{digest[:-1]}b.failed", 31),
            self.file(f"{digest[:-1]}c.x1y2.partial", 31),
        ]
        kept = [
            self.file(f"{digest[:-1]}d", 29),
            self.file("README", 31),
            self.file(f"{digest}.txt", 31),
        ]

        tasks.prune_pictures.enqueue()

        for path in old:
            self.assertFalse(path.exists(), path.name)

        for path in kept:
            self.assertTrue(path.exists(), path.name)

    def test_a_missing_directory_is_no_error(self):
        with self.settings(PICTURE_CACHE_DIR=self.dir / "missing"):
            pictures.prune()


class ReferenceTest(SimpleTestCase):
    def test_a_reference_round_trips(self):
        urls = ["https://example.com/a.jpg", "https://example.com/b.jpg"]
        reference = pictures.reference(urls, "images/nothing.svg")
        self.assertEqual(pictures.verify(reference), (urls, "images/nothing.svg"))

    def test_the_same_picture_always_gets_the_same_url(self):
        url = pictures.url(["https://example.com/a.jpg"])
        self.assertEqual(url, pictures.url(["https://example.com/a.jpg"]))
        self.assertTrue(url.startswith("/pictures/"))

    def test_a_tampered_reference_is_refused(self):
        reference = pictures.reference(["https://example.com/a.jpg"])
        self.assertIsNone(pictures.verify(reference[:-1] + ("A" if reference[-1] != "A" else "B")))
        self.assertIsNone(pictures.verify("garbage"))


class PictureViewTest(TestCase):
    def setUp(self):
        cache_dir(self)
        self.client.force_login(baker.make("sikio.User"))

    def test_serves_the_cached_picture(self):
        url = pictures.url(["https://example.com/a.png"])
        with feed_server(lambda _: image(PNG, "image/png")):
            response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response["Cache-Control"], "private, max-age=604800")
        self.assertEqual(response.content, PNG)

    def test_a_picture_pruned_after_the_lookup_is_still_served(self):
        url = pictures.url(["https://example.com/a.png"])
        fetch = pictures.fetch

        def pruned(urls):
            picture = fetch(urls)
            cached(settings.PICTURE_CACHE_DIR, urls[0]).unlink()
            return picture

        with (
            feed_server(lambda _: image(PNG, "image/png")),
            mock.patch.object(pictures, "fetch", pruned),
        ):
            response = self.client.get(url)

        self.assertEqual(response.content, PNG)

    def test_redirects_to_the_fallback_without_a_picture(self):
        url = pictures.url(["https://example.com/a.png"], "images/nothing.svg")
        with feed_server(lambda _: image(status=404)):
            response = self.client.get(url)
        self.assertRedirects(response, static("images/nothing.svg"), fetch_redirect_response=False)

    def test_the_default_fallback_is_the_picture_placeholder(self):
        response = self.client.get(pictures.url([]))
        self.assertRedirects(response, static("images/picture.svg"), fetch_redirect_response=False)

    def test_an_invalid_reference_is_not_found(self):
        self.assertEqual(self.client.get("/pictures/garbage").status_code, 404)

    def test_requires_a_signed_in_account(self):
        self.client.logout()
        response = self.client.get(pictures.url([]))
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
