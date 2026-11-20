# SPDX-License-Identifier: AGPL-3.0-or-later
"""The member layout in Chromium. Run with `mise run test-browser`."""

from django.conf import settings
from django.test import Client
from model_bakery import baker
from playwright.sync_api import Locator, ViewportSize

from sikio import rows
from sikio.models import Entry, Feed, Subscription, User
from tests.browser import BrowserTestCase
from tests.test_library import daily

PHONE = ViewportSize(width=390, height=844)
WIDE = ViewportSize(width=1280, height=800)


class LibraryBrowserTestCase(BrowserTestCase):
    """Alice, signed in, with a subscription to one feed."""

    def setUp(self):
        super().setUp()
        user = baker.make(User, username="alice")
        self.feed = baker.make(Feed, title="Small Hours", url="https://example.org/feed.xml")
        baker.make(Subscription, user=user, feed=self.feed)
        client = Client()
        client.force_login(user)
        session = client.cookies[settings.SESSION_COOKIE_NAME].value
        self.context.add_cookies(
            [{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}]
        )


class MemberLayoutBrowserTest(LibraryBrowserTestCase):
    context_options = {"timezone_id": "Europe/Berlin"}

    def setUp(self):
        super().setUp()
        baker.make(Entry, feed=self.feed, _quantity=3)

    def display(self, selector: str) -> str:
        return self.page.locator(selector).evaluate("element => getComputedStyle(element).display")

    def test_wide_screens_show_the_sidebar_and_no_tab_bar(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(self.display("#sidebar"), "flex")
        self.assertEqual(self.display("#main-navigation"), "none")
        self.assertEqual(self.page.locator("#view-inbox-count").inner_text(), "3")
        width = self.page.locator("#app-header").evaluate("element => element.offsetWidth")
        self.assertEqual(width, 256)

    def test_phones_show_the_tab_bar_and_no_sidebar(self):
        self.page.set_viewport_size(PHONE)
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(self.display("#sidebar"), "none")
        self.assertEqual(self.display("#main-navigation"), "flex")
        bar = self.page.locator("#main-navigation").bounding_box()
        assert bar
        self.assertEqual(bar["y"] + bar["height"], PHONE["height"])
        current = self.page.locator("#tab-inbox")
        self.assertEqual(current.get_attribute("aria-current"), "page")
        accent = self.page.locator("#tab-inbox").evaluate(
            "element => getComputedStyle(element).color"
        )
        muted = self.page.locator("#tab-queue").evaluate(
            "element => getComputedStyle(element).color"
        )
        self.assertNotEqual(accent, muted)

    def test_the_page_stores_the_readers_time_zone(self):
        self.page.goto(self.url("/inbox/"))
        cookies = {cookie.get("name"): cookie.get("value") for cookie in self.context.cookies()}
        self.assertEqual(cookies.get("tz"), "Europe%2FBerlin")

    def test_the_switch_lists_only_subscriptions_with_new_items(self):
        self.page.set_viewport_size(WIDE)
        Entry.objects.all().delete()
        self.page.goto(self.url("/queue/"))
        self.page.locator("[id^=source-]").first.wait_for()
        self.page.click("#subscriptions-shown button[value=new]")
        self.page.locator("#subscriptions-none").wait_for()
        self.assertEqual(self.page.url, self.url("/queue/"))
        pressed = self.page.locator("#subscriptions-shown button[value=new]")
        self.assertEqual(pressed.get_attribute("aria-pressed"), "true")


class ListBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, rows.BATCH * 3)
        self.page.set_viewport_size(WIDE)

    def row(self, n: int) -> Locator:
        return self.page.locator(f"#entries-{self.items[n].pk}")

    def loaded(self) -> list[str]:
        return self.page.locator("#list article").evaluate_all("rows => rows.map(r => r.id)")

    def test_scrolling_down_loads_the_next_batch(self):
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(len(self.loaded()), rows.BATCH)
        self.page.locator("#rows-later").scroll_into_view_if_needed()
        self.row(rows.BATCH).wait_for()
        loaded = self.loaded()
        self.assertEqual(len(loaded), 2 * rows.BATCH)
        self.assertEqual(len(set(loaded)), len(loaded))
        self.assertEqual(self.page.url, self.url("/inbox/"))

    def test_a_deep_link_shows_its_item_while_the_rows_above_load(self):
        item = self.items[2 * rows.BATCH]
        self.page.goto(self.url(f"/inbox/{item.pk}-e/"))
        self.page.wait_for_load_state("networkidle")
        link = self.page.locator(f"#play-{item.pk}")
        self.assertEqual(link.get_attribute("aria-current"), "true")
        box = link.bounding_box()
        assert box
        # Scroll anchoring keeps the item in view when a batch above arrives.
        self.assertTrue(0 <= box["y"] <= WIDE["height"] - box["height"])
        self.assertNotEqual(self.loaded()[0], f"entries-{self.items[0].pk}")

    def test_scrolling_up_loads_every_row_above(self):
        self.page.goto(self.url(f"/inbox/{self.items[-1].pk}-e/"))
        for _ in range(len(self.items)):
            earlier = self.page.locator("#rows-earlier")
            if not earlier.count():
                break
            earlier.scroll_into_view_if_needed()
            self.page.wait_for_load_state("networkidle")
        loaded = self.loaded()
        self.assertEqual(loaded[0], f"entries-{self.items[0].pk}")
        self.assertEqual(len(loaded), len(self.items))
        self.assertEqual(len(set(loaded)), len(loaded))

    def test_a_row_shows_its_picture_beside_the_text(self):
        self.page.goto(self.url("/inbox/"))
        picture = self.row(0).locator("img").bounding_box()
        assert picture
        self.assertEqual((picture["width"], picture["height"]), (112, 84))
        heading = self.page.locator("#list h2").first
        position = heading.evaluate("element => getComputedStyle(element).position")
        self.assertEqual(position, "sticky")
