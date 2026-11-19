# SPDX-License-Identifier: AGPL-3.0-or-later
"""The member layout in Chromium. Run with `mise run test-browser`."""

from django.conf import settings
from django.test import Client
from model_bakery import baker
from playwright.sync_api import ViewportSize

from sikio.models import Entry, Feed, Subscription, User
from tests.browser import BrowserTestCase

PHONE = ViewportSize(width=390, height=844)
WIDE = ViewportSize(width=1280, height=800)


class MemberLayoutBrowserTest(BrowserTestCase):
    context_options = {"timezone_id": "Europe/Berlin"}

    def setUp(self):
        super().setUp()
        user = baker.make(User, username="alice")
        feed = baker.make(Feed, title="Small Hours", url="https://example.org/feed.xml")
        baker.make(Subscription, user=user, feed=feed)
        baker.make(Entry, feed=feed, _quantity=3)
        client = Client()
        client.force_login(user)
        session = client.cookies[settings.SESSION_COOKIE_NAME].value
        self.context.add_cookies(
            [{"name": settings.SESSION_COOKIE_NAME, "value": session, "url": self.live_server_url}]
        )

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
