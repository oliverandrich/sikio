# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import date

from django.test import SimpleTestCase
from django.urls import Resolver404, resolve

from sikio import paths
from sikio.library import Filters
from sikio.models import Entry


def item(pk: int, title: str) -> Entry:
    return Entry(pk=pk, title=title)


class LibraryPathTest(SimpleTestCase):
    def test_each_list_has_its_own_path(self):
        for status, path in [
            ("inbox", "/inbox/"),
            ("queue", "/queue/"),
            ("heard", "/history/"),
            ("favourites", "/favourites/"),
            ("", "/all/"),
        ]:
            with self.subTest(status):
                self.assertEqual(paths.library_path(Filters(status=status)), path)

    def test_a_feed_or_tag_opens_on_its_unfinished_items(self):
        open_feed = Filters(status="open", feed=106)

        self.assertEqual(
            paths.library_path(open_feed, name="Metacheles Tonspur"),
            "/feeds/106-metacheles-tonspur/",
        )
        self.assertEqual(
            paths.library_path(Filters(status="heard", tag=3), name="Talk"), "/tags/3-talk/history/"
        )
        self.assertEqual(paths.library_path(Filters(feed=106)), "/feeds/106/all/")

    def test_an_item_follows_its_list(self):
        entry = item(4056, "KI-Verfassung")

        self.assertEqual(
            paths.library_path(Filters(status="inbox"), item=entry), "/inbox/4056-ki-verfassung/"
        )
        self.assertEqual(
            paths.library_path(Filters(status="open", feed=106), name="Show", item=entry),
            "/feeds/106-show/4056-ki-verfassung/",
        )
        self.assertEqual(
            paths.library_path(Filters(status="queue", tag=3), item=entry),
            "/tags/3/queue/4056-ki-verfassung/",
        )

    def test_search_and_day_stay_in_the_query(self):
        filters = Filters(status="heard", q="a&b", day=date(2026, 10, 7))
        self.assertEqual(paths.library_path(filters), "/history/?q=a%26b&day=2026-10-07")

    def test_slugs_are_short_lower_case_ascii(self):
        self.assertEqual(paths.slug("Ärger über Öl!"), "arger-uber-ol")
        self.assertEqual(paths.slug("x " * 50), "-".join(["x"] * 30))
        self.assertEqual(paths.slug("…"), "")
        self.assertEqual(
            paths.library_path(Filters(status="inbox"), item=item(7, "…")), "/inbox/7/"
        )


class ResolveTest(SimpleTestCase):
    def kwargs(self, path: str) -> dict:
        return resolve(path).kwargs

    def test_paths_read_back_into_their_parts(self):
        self.assertEqual(self.kwargs("/"), {})
        self.assertEqual(self.kwargs("/history/"), {"status": "heard"})
        self.assertEqual(self.kwargs("/all/12-x/"), {"status": "", "item": 12})
        self.assertEqual(self.kwargs("/feeds/106-anything/"), {"feed": 106})
        self.assertEqual(
            self.kwargs("/tags/3-talk/queue/4056/"), {"tag": 3, "status": "queue", "item": 4056}
        )
        self.assertEqual(self.kwargs("/feeds/106/4056-ki/"), {"feed": 106, "item": 4056})

    def test_built_paths_resolve_to_the_same_view(self):
        for filters in (Filters(status="inbox"), Filters(status="heard", feed=5)):
            with self.subTest(filters):
                path = paths.library_path(filters, name="Show", item=item(9, "Nine"))
                self.assertEqual(resolve(path).func, resolve("/inbox/").func)

    def test_invalid_ids_and_lists_do_not_resolve(self):
        for path in (
            "/feeds/abc/",
            "/feeds/0/",
            "/tags/-1/",
            "/inbox/9223372036854775808/",
            "/new/",
            "/feeds/1/open/",
            "/inbox",
        ):
            with self.subTest(path), self.assertRaises(Resolver404):
                resolve(path)
