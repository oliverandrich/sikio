# SPDX-License-Identifier: AGPL-3.0-or-later
"""The member layout in Chromium. Run with `mise run test-browser`."""

import base64
import tempfile
import time
from datetime import UTC, datetime

from django.db import transaction
from django.test import override_settings
from model_bakery import baker
import httpx2
from playwright.sync_api import Locator, Route, ViewportSize, expect

from sikio import playback, rows
from sikio.feeds import store
from sikio.models import Entry, Feed, FeedKind, PlaybackState, Subscription, Tag, User
from tests.browser import BrowserTestCase
from tests.feed_fixtures import MAUS_SERIES, podcast
from tests.test_feeds_discovery import page, serve
from tests.test_library import daily
from tests.utils import feed_server, give_states

PHONE = ViewportSize(width=390, height=844)
WIDE = ViewportSize(width=1280, height=800)


class LibraryBrowserTestCase(BrowserTestCase):
    """Alice, signed in, with a subscription to one feed."""

    def setUp(self):
        super().setUp()
        self.user = baker.make(User, username="alice")
        self.feed = baker.make(
            Feed, title="Small Hours", kind=FeedKind.PODCAST, url="https://example.org/feed.xml"
        )
        baker.make(Subscription, user=self.user, feed=self.feed)
        self.sign_in(self.user)


class LiveListBrowserTest(LibraryBrowserTestCase):
    """Rows and counts follow changes made elsewhere through the account's stream."""

    def setUp(self):
        super().setUp()
        self.one, self.two = baker.make(Entry, feed=self.feed, duration=3600, _quantity=2)
        give_states()
        self.page.set_viewport_size(WIDE)

    def test_a_save_elsewhere_moves_the_rows_bar_and_time_left(self):
        # The start queues the entry, and the inbox would drop its row as it loads again.
        self.page.goto(self.url("/all/"))
        self.wait_for_stream(self.user.pk)
        bar = self.page.locator(f"#progress-{self.one.pk}")
        expect(bar).to_be_hidden()

        session = playback.start(self.user, self.one.pk).session_id
        playback.save(self.user, self.one.pk, session, playback.Sample(1, 600, 3600))
        expect(bar).to_have_attribute("aria-valuenow", "17")
        expect(bar).to_be_visible()
        expect(self.page.locator(f"#left-{self.one.pk}")).to_contain_text("50 min left")

    def test_a_save_between_the_render_and_the_streams_connect_still_arrives(self):
        saves = 0

        def save_then_connect(route: Route) -> None:
            session = playback.start(self.user, self.one.pk).session_id
            playback.save(self.user, self.one.pk, session, playback.Sample(1, 600, 3600))
            nonlocal saves
            saves += 1
            route.continue_()

        self.page.route(f"{self.stream}?*", save_then_connect, times=1)
        self.page.goto(self.url("/all/"))

        expect(self.page.locator(f"#progress-{self.one.pk}")).to_have_attribute(
            "aria-valuenow", "17"
        )
        # The save happened between the render and the connect, not before the render.
        self.assertEqual(saves, 1)

    def test_a_mark_elsewhere_lowers_the_count_and_hides_it_at_zero(self):
        self.page.goto(self.url("/inbox/"))
        self.wait_for_stream(self.user.pk)
        count = self.page.locator("#view-inbox-count")
        expect(count).to_have_text("2")

        playback.mark(self.user, self.one.pk, "heard")
        expect(count).to_have_text("1")

        playback.mark(self.user, self.two.pk, "heard")
        expect(count).to_be_hidden()


class LiveReloadBrowserTest(LibraryBrowserTestCase):
    """A library page loads again in place after a change of its lists elsewhere."""

    def setUp(self):
        super().setUp()
        self.one, self.two, self.three = baker.make(Entry, feed=self.feed, _quantity=3)
        give_states()
        self.page.set_viewport_size(WIDE)

    def open(self, path: str) -> None:
        self.page.goto(self.url(path))
        self.wait_for_stream(self.user.pk)

    def test_a_mark_elsewhere_takes_the_row_out_and_keeps_the_detail(self):
        self.open(f"/inbox/{self.one.pk}/")
        playback.mark(self.user, self.two.pk, "heard")
        expect(self.page.locator(f"#play-{self.two.pk}")).not_to_be_attached()
        expect(self.page.locator(f'#item-detail[data-entry-id="{self.one.pk}"]')).to_be_attached()
        self.assertEqual(self.page.url, self.url(f"/inbox/{self.one.pk}/"))

    def test_a_new_entry_of_the_feed_appears(self):
        self.open("/inbox/")
        newer = baker.make(Entry, feed=self.feed, title="Fresh one")
        with transaction.atomic():
            store.deliver(self.feed, [newer])
        expect(self.page.locator(f"#play-{newer.pk}")).to_be_attached()

    def test_subscribing_keeps_the_stream_and_the_dock(self):
        self.page.goto(self.url("/add/"))
        self.wait_for_stream(self.user.pk)
        self.page.locator("#player-dock").evaluate("e => (e.dataset.probe = 'kept')")
        with serve({"https://example.org/new.xml": podcast()}):
            self.page.fill("main input[name=q]", "https://example.org/new.xml")
            self.page.press("main input[name=q]", "Enter")
            self.page.click("#add-found button[command=show-modal]")
            self.page.click("#subscribe button:not([type=button])")
            self.page.wait_for_url("**/feeds/**")

        expect(self.page.locator("#player-dock[data-probe=kept]")).to_be_attached()

        self.page.evaluate("window.probed = false")
        self.wait_for_stream(self.user.pk)

    def test_an_item_that_left_the_library_gives_way_to_its_list(self):
        self.open(f"/inbox/{self.one.pk}/")
        store.remove_entries(Entry.objects.filter(pk=self.one.pk))
        expect(self.page).to_have_url(self.url("/inbox/"))
        expect(self.page.locator(f"#play-{self.one.pk}")).not_to_be_attached()

    def test_an_open_dialog_holds_the_reload_until_it_closes(self):
        self.open("/inbox/")
        self.page.locator("#page-content a[href*='dialog=']").first.click()
        dialog = self.page.locator("dialog[open]")
        expect(dialog).to_be_visible()

        playback.mark(self.user, self.two.pk, "heard")
        self.page.wait_for_timeout(1500)
        expect(dialog).to_be_visible()
        expect(self.page.locator(f"#play-{self.two.pk}")).to_be_attached()

        self.page.keyboard.press("Escape")
        expect(self.page.locator(f"#play-{self.two.pk}")).not_to_be_attached()

    def test_a_dialog_opened_during_a_reload_stays_and_the_page_reloads_after_it(self):
        self.open("/inbox/")
        held: list[Route] = []

        def hold_first_reload(route: Route) -> None:
            if "x-live-reload" in route.request.headers and not held:
                held.append(route)
            else:
                route.continue_()

        self.page.route("**/inbox/**", hold_first_reload)
        playback.mark(self.user, self.two.pk, "heard")
        self.eventually(lambda: held)
        self.page.locator("#page-content a[href*='dialog=']").first.click()
        dialog = self.page.locator("dialog[open]")
        expect(dialog).to_be_visible()

        held[0].continue_()

        # Longer than the reloader's window, whose end tries the reload again.
        self.page.wait_for_timeout(1500)
        expect(dialog).to_be_visible()

        self.page.keyboard.press("Escape")
        expect(self.page.locator(f"#play-{self.two.pk}")).not_to_be_attached()


class MemberLayoutBrowserTest(LibraryBrowserTestCase):
    context_options = {"timezone_id": "Europe/Berlin"}

    def setUp(self):
        super().setUp()
        baker.make(Entry, feed=self.feed, _quantity=3)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def display(self, selector: str) -> str:
        return self.page.locator(selector).evaluate("element => getComputedStyle(element).display")

    def test_wide_screens_show_the_sidebar(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(self.display("#sidebar"), "flex")
        self.assertEqual(self.page.locator("#view-inbox-count").inner_text(), "3")

        width = self.page.locator("#app-header").evaluate("element => element.offsetWidth")
        self.assertEqual(width, 256)

    def test_the_about_page_is_two_clicks_away(self):
        for size, path, clicks in (
            (WIDE, "/inbox/", ("#user-menu summary", "#menu-about")),
            (PHONE, "/library/", ("#home-about",)),
        ):
            with self.subTest(path=path):
                self.page.set_viewport_size(size)
                self.page.goto(self.url(path))
                for selector in clicks:
                    self.page.click(selector)

                expect(self.page).to_have_url(self.url("/about/"))
                expect(self.page.locator("#about-version")).to_be_visible()
                expect(self.page.locator("#about-source")).to_be_visible()

    def test_phones_show_neither_bars_nor_the_sidebar(self):
        self.page.set_viewport_size(PHONE)
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(self.display("#sidebar"), "none")
        self.assertEqual(self.display("#app-header"), "none")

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


class PhoneNavigationBrowserTest(LibraryBrowserTestCase):
    """Below lg the library's page is the home; every other page leads back to its parent."""

    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(PHONE)
        self.entries = baker.make(Entry, feed=self.feed, _quantity=2)
        give_states()

    def assert_round_button_at(self, selector: str, edge: str) -> None:
        button = self.page.locator(selector)
        expect(button).to_be_visible()
        box = button.bounding_box()
        assert box
        self.assertEqual(button.evaluate("e => getComputedStyle(e).position"), "fixed")
        self.assertGreaterEqual(box["width"], 44)
        self.assertLess(box["y"], 20)
        if edge == "left":
            self.assertLess(box["x"], 24)
        else:
            self.assertGreater(box["x"] + box["width"], PHONE["width"] - 24)

    def test_a_list_leads_back_to_the_library_and_stays_there_while_scrolling(self):
        self.page.goto(self.url("/inbox/"))
        self.assert_round_button_at("#list-back", "left")

        self.page.mouse.wheel(0, 400)
        self.assert_round_button_at("#list-back", "left")

        self.page.click("#list-back")
        expect(self.page).to_have_url(self.url("/library/"))

    def test_the_home_has_no_back_button_and_searches_every_item(self):
        self.page.goto(self.url("/library/"))
        expect(self.page.locator("#list-back, #page-back")).to_have_count(0)
        self.page.fill("#home-search-input", "hours")
        self.page.press("#home-search-input", "Enter")
        expect(self.page).to_have_url(self.url("/all/?q=hours"))

    def test_the_home_shows_the_wordmark_in_the_row(self):
        self.page.goto(self.url("/library/"))
        wordmark = self.page.locator("#home-wordmark")
        expect(wordmark).to_be_visible()

        box = wordmark.bounding_box()
        assert box
        # Where other pages have their back button: left, centred in the row.
        self.assertLess(box["x"], 24)

        row = self.page.locator("#top-bar").evaluate("e => e.offsetHeight")
        self.assertAlmostEqual(box["y"] + box["height"] / 2, row / 2, delta=2)

        size = wordmark.locator("span").first.evaluate("e => getComputedStyle(e).fontSize")
        self.assertEqual(size, "30px")

    def test_the_wordmark_moves_into_the_row_once_it_scrolled_away(self):
        feeds = baker.make(Feed, kind=FeedKind.PODCAST, _quantity=20)
        for feed in feeds:
            baker.make(Subscription, user=self.user, feed=feed)

        self.page.goto(self.url("/library/"))
        title = self.page.locator("#top-title")
        self.page.mouse.wheel(0, 600)

        expect(title).to_be_visible()
        expect(title).to_have_text("sikio")

    def test_wide_screens_show_the_wordmark_once(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/library/"))
        expect(self.page.locator("#home-wordmark")).to_be_hidden()
        expect(self.page.locator("#masthead")).to_contain_text("sikio")

    def test_the_home_offers_the_account_pages(self):
        self.page.goto(self.url("/library/"))
        self.page.click("#home-settings")
        expect(self.page).to_have_url(self.url("/account/settings/"))

    def test_an_item_leads_back_to_its_list(self):
        self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
        self.assert_round_button_at("#item-back", "left")
        self.page.click("#item-back")
        expect(self.page).to_have_url(self.url("/inbox/"))
        expect(self.page.locator("#list-back")).to_be_visible()

    def test_another_page_leads_back_to_the_library(self):
        self.page.goto(self.url("/account/settings/"))
        self.assert_round_button_at("#page-back", "left")
        self.page.click("#page-back")
        expect(self.page).to_have_url(self.url("/library/"))

    def test_the_list_actions_sit_in_a_menu(self):
        self.page.goto(self.url("/inbox/"))
        expect(self.page.locator("#archive-all")).to_be_hidden()
        self.assert_round_button_at("#list-menu summary", "right")

        self.page.click("#list-menu summary")
        self.page.click("#menu-archive-all")
        expect(self.page.locator("dialog[open]")).to_be_visible()

    def test_a_list_without_actions_has_no_menu(self):
        self.page.goto(self.url("/queue/"))
        expect(self.page.locator("#list-menu")).not_to_be_attached()

    def test_the_add_button_floats_at_the_bottom_right(self):
        self.page.goto(self.url("/inbox/"))
        button = self.page.locator("#add-button")
        box = button.bounding_box()
        assert box
        self.assertEqual(button.evaluate("e => getComputedStyle(e).position"), "fixed")
        self.assertGreater(box["x"] + box["width"], PHONE["width"] - 24)
        self.assertGreater(box["y"] + box["height"], PHONE["height"] - 32)

        button.click()
        expect(self.page).to_have_url(self.url("/add/"))

    def test_wide_screens_keep_the_sidebar_without_the_phones_buttons(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))

        for selector in ("#list-back", "#list-menu", "#add-button"):
            with self.subTest(selector=selector):
                expect(self.page.locator(selector)).to_be_hidden()
        expect(self.page.locator("#archive-all")).to_be_visible()

    def test_the_home_uses_the_phones_body_size(self):
        self.page.goto(self.url("/library/"))
        for selector in ("#view-inbox", f"#source-{self.feed.pk}"):
            with self.subTest(selector=selector):
                size = self.page.locator(selector).evaluate("e => getComputedStyle(e).fontSize")
                self.assertEqual(size, "17px")

    def test_the_rows_backing_lets_the_page_show_through(self):
        # As on iOS, text under the row stays recognisable as a shadow.
        self.page.goto(self.url("/library/"))
        style = self.page.locator("#top-title").evaluate(
            "e => [getComputedStyle(e).backgroundColor, getComputedStyle(e).backdropFilter]"
        )

        self.assertTrue(style[0].endswith("/ 0.6)"), style[0])
        self.assertEqual(style[1], "blur(12px)")

    def test_the_title_moves_into_the_top_row_once_it_scrolled_away(self):
        baker.make(Entry, feed=self.feed, _quantity=20)
        give_states()
        self.page.goto(self.url("/inbox/"))
        title = self.page.locator("#top-title")
        expect(title).to_be_hidden()

        self.page.mouse.wheel(0, 600)
        expect(title).to_be_visible()
        expect(title).to_have_text("Inbox")

        self.page.mouse.wheel(0, -2000)
        expect(title).to_be_hidden()

    def test_a_slightly_scrolled_detail_gets_the_rows_backing_without_a_title(self):
        Entry.objects.filter(pk=self.entries[0].pk).update(description="<p>Notes.</p>" * 200)
        self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
        title = self.page.locator("#top-title")
        expect(title).to_be_hidden()

        # A little, so the item's title still shows below the row.
        self.page.mouse.wheel(0, 40)
        expect(title).to_be_visible()
        expect(title).to_have_text("")

    def test_an_items_title_moves_into_the_row_once_its_head_passed_under_it(self):
        # Below lg the audio cue sticks under the row, and the title still shows below it.
        Entry.objects.filter(pk=self.entries[0].pk).update(
            title="Below the cue",
            media_url="https://cdn.example.org/a.mp3",
            description="<p>Notes.</p>" * 200,
        )

        self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
        expect(self.page.locator("#audio-cue")).to_be_visible()

        row = self.page.locator("#top-title").evaluate("e => e.offsetHeight")
        # Scrolls until the head with the source just passed under the row.
        title_bottom = self.page.evaluate(f"""() => {{
            const bottom = (s) => document.querySelector(s).getBoundingClientRect().bottom;
            while (bottom("#item-head") > {row}) scrollBy(0, 4);
            return bottom("#item-reading h2");
        }}""")

        cue_bottom = self.page.locator("#audio-cue").evaluate(
            "e => e.getBoundingClientRect().bottom"
        )
        self.assertGreater(title_bottom, cue_bottom)
        expect(self.page.locator("#top-title")).to_have_text("Below the cue")

    def test_an_items_actions_sit_in_its_menu(self):
        first, second = self.entries
        self.page.goto(self.url(f"/inbox/{first.pk}/"))
        for selector in ("#queue", "#archive", "#favourite"):
            with self.subTest(selector=selector):
                expect(self.page.locator(selector)).to_be_hidden()

        self.assert_round_button_at("#item-more summary", "right")

        self.page.click("#item-more summary")
        for selector in ("#menu-queue", "#menu-favourite"):
            with self.subTest(selector=selector):
                expect(self.page.locator(selector).first).to_be_visible()

        self.page.click("#menu-archive")
        expect(self.page.locator(f"#item-detail[data-entry-id='{second.pk}']")).to_be_attached()

    def test_an_items_menu_stays_at_the_top_while_the_page_scrolls(self):
        Entry.objects.filter(pk=self.entries[0].pk).update(description="<p>Notes.</p>" * 200)
        self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
        summary = self.page.locator("#item-more summary")
        expect(summary).to_be_visible()

        before = summary.evaluate("e => e.getBoundingClientRect().top")
        self.page.mouse.wheel(0, 1500)
        self.page.wait_for_function("() => scrollY > 1000")
        self.assertEqual(summary.evaluate("e => e.getBoundingClientRect().top"), before)

    def test_wide_screens_keep_an_items_actions_in_its_head(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
        expect(self.page.locator("#archive")).to_be_visible()

        summary = self.page.locator("#item-more summary")
        self.assertNotEqual(summary.evaluate("e => getComputedStyle(e).position"), "fixed")

        summary.click()
        expect(self.page.locator("#menu-archive")).to_be_hidden()

    def test_an_items_title_and_icon_move_into_the_row(self):
        Feed.objects.filter(pk=self.feed.pk).update(icon_url="https://img.example.org/1.jpg")
        Entry.objects.filter(pk=self.entries[0].pk).update(
            title="A title to keep", description="<p>Notes.</p>" * 200
        )

        # The picture view asks for the icon; a 404 shows the fallback.
        with feed_server(lambda request: httpx2.Response(404)):
            self.page.goto(self.url(f"/inbox/{self.entries[0].pk}/"))
            title = self.page.locator("#top-title")
            self.page.mouse.wheel(0, 1500)
            expect(title).to_have_text("A title to keep")
            expect(title.locator("img")).to_have_count(1)

    def test_the_title_follows_the_page(self):
        baker.make(Entry, feed=self.feed, _quantity=20)
        give_states()
        self.page.goto(self.url("/inbox/"))
        self.page.mouse.wheel(0, 600)
        expect(self.page.locator("#top-title")).to_have_text("Inbox")

        self.page.click("#list-back")
        expect(self.page).to_have_url(self.url("/library/"))
        expect(self.page.locator("#top-title")).to_be_hidden()


class ListBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, rows.BATCH * 3)
        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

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
        # A batch leaves the address alone; the wide page shows its first item there.
        self.assertEqual(self.page.url, self.url(f"/inbox/{self.items[0].pk}-e0/"))

    def test_a_deep_link_shows_its_item_in_a_window(self):
        item = self.items[2 * rows.BATCH]

        # A late app.js lets htmx watch the sentinels before the item scrolls into view.
        self.page.route("**/js/app.js", lambda route: (time.sleep(0.5), route.continue_()))
        self.page.goto(self.url(f"/inbox/{item.pk}-e/"))
        self.settle()
        link = self.page.locator(f"#play-{item.pk}")
        self.assertEqual(link.get_attribute("aria-current"), "true")

        box = link.bounding_box()
        assert box
        self.assertTrue(0 <= box["y"] <= WIDE["height"] - box["height"])
        self.assertEqual(self.loaded()[0], f"entries-{self.items[rows.BATCH].pk}")

    def test_rows_loaded_above_keep_the_rows_on_screen_in_place(self):
        self.page.goto(self.url(f"/inbox/{self.items[2 * rows.BATCH].pk}-e/"))
        top = self.row(rows.BATCH)

        # The sentinel above the first row comes into view.
        top.evaluate(
            """row => {
                const pane = row.closest("#list-scroll");
                const offset = row.getBoundingClientRect().top - pane.getBoundingClientRect().top;
                pane.scrollTop += offset - 50;
            }"""
        )

        self.row(rows.BATCH - 1).wait_for(state="attached")
        self.settle()
        box = top.bounding_box()
        assert box
        self.assertTrue(0 <= box["y"] <= WIDE["height"])

    def test_scrolling_up_loads_every_row_above(self):
        self.page.goto(self.url(f"/inbox/{self.items[-1].pk}-e/"))
        for _ in range(len(self.items)):
            self.settle()
            if not self.page.locator("#rows-earlier").count():
                break
            self.page.locator("#list-scroll").evaluate("pane => pane.scrollTop = 0")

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


class DetailBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, rows.BATCH * 2)
        Entry.objects.update(description="<p>Notes of the item</p>")
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def scroll_top(self, selector: str) -> float:
        return self.page.locator(selector).evaluate("element => element.scrollTop")

    def test_a_row_loads_its_detail_beside_the_list(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        self.page.locator("#list-scroll").evaluate("element => element.scrollTop = 600")
        item = self.items[8]
        self.page.click(f"#play-{item.pk}")
        self.page.locator(f'#item-detail[data-entry-id="{item.pk}"]').wait_for()
        self.assertEqual(self.page.url, self.url(f"/inbox/{item.pk}-e8/"))
        self.assertEqual(self.page.title(), "e8 · Sikio")
        self.assertEqual(self.scroll_top("#list-scroll"), 600)

        current = self.page.locator("#list [aria-current=true]")
        self.assertEqual(current.get_attribute("id"), f"play-{item.pk}")
        self.assertEqual(self.page.locator("#item-notes").inner_text(), "Notes of the item")

    def test_the_source_of_an_item_leads_to_its_list(self):
        for size in (WIDE, PHONE):
            with self.subTest(size=size):
                self.page.set_viewport_size(size)
                self.page.goto(self.url(f"/inbox/{self.items[0].pk}/"))
                self.page.click("#item-source")
                expect(self.page.locator("#list-head h1")).to_have_text(self.feed.title)
                self.assertIn(f"/feeds/{self.feed.pk}-", self.page.url)

    def test_the_source_is_underlined_like_the_link_below_it_on_hover(self):
        Entry.objects.update(page_url="https://example.org/episode")
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url(f"/inbox/{self.items[0].pk}/"))
        underline = """element => {
            const style = getComputedStyle(element);
            return [
                style.textDecorationLine, style.textDecorationColor, style.textUnderlineOffset,
                style.textDecorationThickness, style.textDecorationSkipInk,
            ];
        }"""

        source = self.page.locator("#item-source")
        self.assertEqual(source.evaluate(underline)[0], "none")

        source.hover()
        original = self.page.locator("#playback-status a")
        self.assertEqual(source.evaluate(underline), original.evaluate(underline))

    def test_a_clicked_row_does_not_pull_the_list_back(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        self.page.click(f"#play-{self.items[0].pk}")
        self.page.locator(f'#item-detail[data-entry-id="{self.items[0].pk}"]').wait_for()
        self.page.locator("#rows-later").scroll_into_view_if_needed()
        self.page.locator(f"#entries-{self.items[rows.BATCH].pk}").wait_for()
        self.settle()

        self.assertGreater(self.scroll_top("#list-scroll"), WIDE["height"])

    def test_a_chapters_file_loads_after_the_detail(self):
        chapters = '[{"startTime": 0, "title": "Opening"}, {"startTime": 75, "title": "Talk"}]'
        body = f'{{"chapters": {chapters}}}'.encode()
        Entry.objects.filter(pk=self.items[0].pk).update(chapters_url="https://example.org/c.json")
        self.page.set_viewport_size(WIDE)
        with feed_server(lambda request: httpx2.Response(200, content=body)):
            self.page.goto(self.url(f"/inbox/{self.items[0].pk}/"))
            self.page.locator("#item-chapters", has_text="Talk").wait_for()

        self.assertEqual(self.page.locator("#item-notes").inner_text(), "Notes of the item")

    def test_wide_screens_scroll_list_and_detail_apart(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url(f"/inbox/{self.items[3].pk}/"))
        for pane in ("#list-scroll", "#item-detail"):
            with self.subTest(pane):
                overflow = self.page.locator(pane).evaluate(
                    "element => getComputedStyle(element).overflowY"
                )
                self.assertEqual(overflow, "auto")

        height = self.page.evaluate("document.documentElement.scrollHeight")
        self.assertEqual(height, WIDE["height"])

        self.page.locator("#rows-later").scroll_into_view_if_needed()
        self.page.locator(f"#entries-{self.items[rows.BATCH].pk}").wait_for()

    def test_phones_show_the_detail_instead_of_the_list(self):
        self.page.set_viewport_size(PHONE)
        self.page.goto(self.url("/inbox/"))
        self.assertEqual(self.display("#item-detail"), "none")

        self.page.click(f"#play-{self.items[0].pk}")
        self.page.locator("#item-notes").wait_for()
        self.assertEqual(self.display("#list-pane"), "none")

        self.page.click("#item-back")
        self.page.locator("#list").wait_for()
        self.assertEqual(self.display("#list-pane"), "block")
        self.assertEqual(self.display("#item-detail"), "none")
        self.assertEqual(self.page.url, self.url("/inbox/"))

    def display(self, selector: str) -> str:
        return self.page.locator(selector).evaluate("element => getComputedStyle(element).display")


class ActionBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, 3)
        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def test_archiving_moves_the_detail_to_the_next_row(self):
        first, second = self.items[0], self.items[1]
        self.page.goto(self.url(f"/inbox/{first.pk}-e0/"))
        self.page.click("#archive")
        self.page.locator(f'#item-detail[data-entry-id="{second.pk}"]').wait_for()
        self.assertEqual(self.page.locator(f"#entries-{first.pk}").count(), 0)
        self.assertEqual(self.page.url, self.url(f"/inbox/{second.pk}-e1/"))
        self.assertEqual(self.page.locator("#view-inbox-count").inner_text(), "2")
        self.assertIn("2 items", self.page.locator("#list-total").inner_text())

        current = self.page.locator("#list [aria-current=true]")
        self.assertEqual(current.get_attribute("id"), f"play-{second.pk}")

    def test_the_star_toggles_in_place(self):
        first = self.items[0]
        self.page.goto(self.url(f"/all/{first.pk}/"))
        self.page.click("#favourite")
        self.page.locator('#favourite[aria-pressed="true"]').wait_for()
        self.page.locator(f"#entries-{first.pk} [data-favourite]").wait_for()
        self.page.click("#favourite")
        self.page.locator('#favourite[aria-pressed="false"]').wait_for()

        self.assertEqual(self.page.url, self.url(f"/all/{first.pk}/"))

    def test_the_menu_queues_and_dequeues(self):
        first = self.items[0]
        self.page.goto(self.url(f"/all/{first.pk}/"))
        self.page.click("#queue")
        self.page.locator("#mark-completed").wait_for()
        self.assertEqual(self.page.locator("#view-queue-count").inner_text(), "1")

        self.page.click("#item-more summary")
        self.page.click("#dequeue")
        self.page.locator("#queue").wait_for()
        expect(self.page.locator("#view-queue-count")).to_be_hidden()


class MenuBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, 1)
        self.page.set_viewport_size(WIDE)
        give_states()

    def test_a_click_outside_or_escape_closes_each_menu(self):
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))

        for menu in ("#user-menu", "#item-more"):
            with self.subTest(menu=menu):
                details = self.page.locator(menu)
                self.page.click(f"{menu} summary")
                expect(details).to_have_attribute("open", "")

                self.page.click("#list-total")
                expect(details).not_to_have_attribute("open", "")

                self.page.click(f"{menu} summary")
                self.page.keyboard.press("Escape")
                expect(details).not_to_have_attribute("open", "")
                expect(self.page.locator(f"{menu} summary")).to_be_focused()

    def test_an_administrator_finds_the_admin_in_the_account_menu(self):
        User.objects.filter(pk=self.user.pk).update(is_staff=True, is_superuser=True)
        self.page.goto(self.url("/inbox/"))
        self.page.click("#user-menu summary")
        expect(self.page.locator("#menu-admin")).to_be_visible()


class QueueBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, 3)
        for rank, entry in enumerate(self.items):
            PlaybackState.objects.create(user=self.user, entry=entry, queue_rank=rank)

        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.page.goto(self.url("/queue/"))

    def shown(self) -> list[str]:
        return self.page.locator("#list article").evaluate_all("rows => rows.map(r => r.id)")

    def ids(self, *numbers: int) -> list[str]:
        return [rows.row_id(self.items[n].pk) for n in numbers]

    def stored(self) -> list[str]:
        return [rows.row_id(pk) for pk in playback.queue(self.user)]

    def test_the_selected_row_shades_its_handle_too(self):
        first = self.items[0]
        self.page.goto(self.url(f"/queue/{first.pk}/"))
        link = self.page.locator(f"#play-{first.pk}")
        expect(link).to_have_attribute("aria-current", "true")

        background = "e => getComputedStyle(e).backgroundColor"
        # The handle has no background of its own, so the row's shows through.
        row = self.page.locator(f"#{rows.row_id(first.pk)}").evaluate(background)
        self.assertNotIn(row, ("rgba(0, 0, 0, 0)", "transparent"))
        self.assertEqual(link.evaluate(background), "rgba(0, 0, 0, 0)")

        # A hover keeps the selection's shade.
        link.hover()
        self.assertEqual(self.page.locator(f"#{rows.row_id(first.pk)}").evaluate(background), row)
        # The handle sits close to the text, as in Sikio's Elixir version.
        self.assertEqual(link.evaluate("e => getComputedStyle(e).paddingRight"), "0px")

    def test_the_arrow_keys_move_a_row(self):
        handle = self.page.locator(f"#move-{self.items[0].pk}")
        handle.focus()
        with self.page.expect_response(lambda response: response.request.method == "POST"):
            self.page.keyboard.press("ArrowDown")
        self.assertEqual(self.shown(), self.ids(1, 0, 2))
        self.assertEqual(self.stored(), self.ids(1, 0, 2))

        focused = self.page.evaluate("document.activeElement.id")
        self.assertEqual(focused, f"move-{self.items[0].pk}")

    def test_a_drag_moves_a_row(self):
        box = self.page.locator(f"#move-{self.items[2].pk}").bounding_box()
        top = self.page.locator(f"#entries-{self.items[0].pk}").bounding_box()
        assert box and top
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.page.mouse.down()
        self.page.mouse.move(box["x"] + box["width"] / 2, top["y"] + 5, steps=5)
        with self.page.expect_response(lambda response: response.request.method == "POST"):
            self.page.mouse.up()

        self.assertEqual(self.shown(), self.ids(2, 0, 1))
        self.assertEqual(self.stored(), self.ids(2, 0, 1))

    def test_a_refused_move_shows_the_queue_again(self):
        self.page.route(
            "**/queue/*/",
            lambda route: (
                route.fulfill(status=409) if route.request.method == "POST" else route.continue_()
            ),
        )

        self.page.evaluate("window.loaded = 'once'")
        self.page.locator(f"#move-{self.items[0].pk}").focus()
        with self.page.expect_response(lambda response: response.request.method == "GET"):
            self.page.keyboard.press("ArrowDown")
        self.settle()

        self.assertEqual(self.shown(), self.ids(0, 1, 2))
        # The page swapped its content, so the player beside it kept running.
        self.assertEqual(self.page.evaluate("window.loaded"), "once")


class SearchBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, 3)
        for entry in self.items:
            Entry.objects.filter(pk=entry.pk).update(search_text=f"episode {entry.title}")

        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.page.goto(self.url("/all/"))

    def shown(self) -> list[str]:
        return self.page.locator("#list article").evaluate_all("rows => rows.map(r => r.id)")

    def test_typing_searches_the_list_and_keeps_the_field(self):
        self.page.click("#toggle-search")
        field = self.page.locator("#search-input")
        self.assertTrue(field.evaluate("input => input === document.activeElement"))

        with self.page.expect_response(lambda response: "q=e1" in response.url):
            field.type("e1")
        self.settle()
        self.assertEqual(self.shown(), [rows.row_id(self.items[1].pk)])
        self.assertIn("1 item", self.page.locator("#list-total").inner_text())

        # The wide page shows the first match, so the address names it within the search.
        self.page.wait_for_url(self.url(f"/all/{self.items[1].pk}-e1/?q=e1"))
        self.assertTrue(field.evaluate("input => input === document.activeElement"))

    def test_closing_the_search_lists_everything_again(self):
        self.page.goto(self.url("/all/?q=e1"))
        self.assertEqual(len(self.shown()), 1)

        with self.page.expect_response(lambda response: "q=" in response.url):
            self.page.click("#toggle-search")
        self.settle()
        self.assertEqual(len(self.shown()), 3)
        self.assertTrue(self.page.locator("#search-form").is_hidden())


class ListHeadBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        Feed.objects.filter(pk=self.feed.pk).update(kind="podcast")
        self.items = daily(self.feed, 3)
        for day, entry in zip((7, 8, 8), self.items, strict=True):
            at = datetime(2026, 10, day, 12, tzinfo=UTC)
            PlaybackState.objects.create(
                user=self.user, entry=entry, status="heard", completed_at=at
            )

        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def shown(self) -> int:
        return self.page.locator("#list article").count()

    def test_the_calendar_steps_back_and_filters_a_day(self):
        self.page.goto(self.url("/history/?month=2026-11"))
        self.page.locator("#history-calendar").wait_for()
        self.page.click("#calendar-previous")
        self.page.locator("#calendar-month", has_text="October 2026").wait_for()
        dots = self.page.locator("#calendar-day-2026-10-08 [data-dot]")
        self.assertEqual(dots.count(), 2)

        self.page.click("#calendar-day-2026-10-08")
        self.page.wait_for_url(self.url("/history/?day=2026-10-08"))
        self.assertEqual(self.shown(), 2)

        self.page.click("#calendar-clear")
        self.page.wait_for_url(self.url("/history/"))
        self.assertEqual(self.shown(), 3)
        self.assertTrue(self.page.locator("#history-calendar").is_hidden())

    def test_the_calendar_button_shows_and_hides_it(self):
        self.page.goto(self.url("/history/"))
        calendar = self.page.locator("#history-calendar")
        self.assertTrue(calendar.is_hidden())

        self.page.click("#toggle-calendar")
        self.assertTrue(calendar.is_visible())

        self.page.click("#toggle-calendar")
        self.assertTrue(calendar.is_hidden())

    def test_a_search_counts_the_open_calendar_again(self):
        self.page.goto(self.url("/history/?month=2026-10"))
        self.assertEqual(self.page.locator("#history-calendar [data-dot]").count(), 3)

        self.page.click("#toggle-search")
        with self.page.expect_response(lambda response: "q=zzz" in response.url):
            self.page.locator("#search-input").type("zzz")
        self.settle()
        self.assertTrue(self.page.locator("#history-calendar").is_visible())
        self.assertEqual(self.page.locator("#calendar-month").inner_text(), "October 2026")
        self.assertEqual(self.page.locator("#history-calendar [data-dot]").count(), 0)

    def test_the_segments_switch_the_feeds_list(self):
        self.page.goto(self.url(f"/feeds/{self.feed.pk}/"))
        self.assertEqual(self.shown(), 0)
        self.page.click("nav[aria-label=Status] >> text=Listened")
        self.page.wait_for_url(self.url(f"/feeds/{self.feed.pk}-small-hours/history/"))
        self.assertEqual(self.shown(), 3)


class DialogBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.items = daily(self.feed, 2)
        PlaybackState.objects.create(
            user=self.user, entry=self.items[1], status="in_progress", position=30
        )
        self.tag = baker.make(Tag, user=self.user, name="Talk")
        Subscription.objects.get(user=self.user).tags.add(self.tag)
        baker.make(Tag, user=self.user, name="News")
        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def modal(self, name: str) -> bool:
        return self.page.locator(f"#{name}-dialog").evaluate("dialog => dialog.matches(':modal')")

    def test_archive_all_counts_and_archives(self):
        self.page.goto(self.url(f"/feeds/{self.feed.pk}/"))
        self.page.click("#archive-all")
        self.page.locator("#archive-all-dialog").wait_for()
        self.assertTrue(self.modal("archive-all"))
        self.assertIn("2 items", self.page.locator("#archive-all-count").inner_text())

        self.page.uncheck("#archive-all-dialog input[type=checkbox]")
        self.assertTrue(self.page.locator("#archive-all-count").is_hidden())
        self.assertIn("1 item", self.page.locator("#archive-all-unstarted").inner_text())

        self.page.click("#confirm-archive-all")
        self.page.locator("#list-total", has_text="1 item").wait_for()
        self.assertEqual(self.page.locator("#archive-all-dialog").count(), 0)

    def test_escape_closes_a_dialog_and_returns_the_focus(self):
        self.page.goto(self.url(f"/tags/{self.tag.pk}/"))
        self.page.click("#delete-tag")
        self.page.locator("#delete-tag-dialog").wait_for()
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.locator("#delete-tag-dialog").is_visible())
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "delete-tag")

        self.page.click("#delete-tag")
        self.page.click("#cancel-delete-tag")
        self.assertFalse(self.page.locator("#delete-tag-dialog").is_visible())

    def test_renaming_shows_errors_in_place_and_then_the_new_name(self):
        self.page.goto(self.url(f"/tags/{self.tag.pk}/"))
        self.page.click("#rename-tag")
        field = self.page.locator("#rename-tag-dialog input[name=name]")
        field.fill("news")
        self.page.click("#confirm-rename-tag")
        self.page.locator("#rename-tag-dialog .errorlist").wait_for()
        self.assertTrue(self.modal("rename-tag"))

        self.page.locator("#rename-tag-dialog input[name=name]").fill("Talks")
        self.page.click("#confirm-rename-tag")
        self.page.wait_for_url(self.url(f"/tags/{self.tag.pk}-talks/"))
        self.assertEqual(self.page.locator("h1").inner_text(), "Talks")


class SubscriptionBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        Feed.objects.filter(pk=self.feed.pk).update(kind="podcast")
        daily(self.feed, 1)
        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.page.goto(self.url(f"/feeds/{self.feed.pk}/"))

    def test_the_settings_rename_the_subscription_and_add_a_tag(self):
        self.page.click("#subscription")
        dialog = self.page.locator("#subscription-dialog")
        dialog.locator("input[name=name]").fill("Late Hours")
        dialog.locator("input[value=queue]").check()
        dialog.locator("input[name=new]").fill("Talk")
        self.page.click("#confirm-subscription")
        self.page.wait_for_url(self.url(f"/feeds/{self.feed.pk}-late-hours/"))
        self.assertEqual(self.page.locator("h1").inner_text(), "Late Hours")

        self.page.locator("#sidebar a", has_text="Talk").wait_for()
        subscription = Subscription.objects.get(user=self.user)
        self.assertEqual(subscription.delivery, "queue")

    def test_unsubscribing_asks_again_and_leaves_for_the_start(self):
        self.page.click("#subscription")
        self.page.click("#open-unsubscribe")
        self.page.locator("#unsubscribe-dialog").wait_for()
        self.assertEqual(self.page.locator("#subscription-dialog").count(), 0)

        self.page.click("#confirm-unsubscribe")
        self.page.wait_for_url(self.url("/"))
        self.assertFalse(Subscription.objects.filter(user=self.user).exists())


class KeyboardBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        Feed.objects.filter(pk=self.feed.pk).update(kind="podcast")
        self.items = daily(self.feed, 3)
        Entry.objects.filter(pk=self.items[0].pk).update(page_url="https://example.org/e0")
        self.page.set_viewport_size(WIDE)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()

    def shown(self, n: int) -> None:
        self.page.locator(f'#item-detail[data-entry-id="{self.items[n].pk}"]').wait_for()

    def test_a_wide_list_shows_its_first_item_without_a_history_entry(self):
        self.page.goto(self.url("/inbox/"))
        before = self.page.evaluate("history.length")
        self.shown(0)
        self.page.wait_for_url(self.url(f"/inbox/{self.items[0].pk}-e0/"))
        self.assertEqual(self.page.evaluate("history.length"), before)

    def test_a_phone_list_selects_nothing(self):
        self.page.set_viewport_size(PHONE)
        self.page.goto(self.url("/inbox/"))
        self.settle()
        self.assertEqual(self.page.locator("#item-detail[data-entry-id]").count(), 0)

    def test_j_and_k_move_through_the_list(self):
        self.page.goto(self.url("/inbox/"))
        self.shown(0)
        self.page.keyboard.press("j")
        self.shown(1)
        self.page.wait_for_url(self.url(f"/inbox/{self.items[1].pk}-e1/"))
        self.page.keyboard.press("k")
        self.shown(0)

    def test_m_marks_and_s_stars_the_item(self):
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))
        self.page.keyboard.press("s")
        self.page.locator('#favourite[aria-pressed="true"]').wait_for()
        self.page.keyboard.press("m")
        self.page.locator(f'#entries-{self.items[0].pk}[data-status="heard"]').wait_for()
        self.page.keyboard.press("m")
        self.page.locator(f'#entries-{self.items[0].pk}[data-status="new"]').wait_for()

    def test_f_opens_the_search_and_escape_closes_it(self):
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))
        self.page.keyboard.press("f")
        field = self.page.locator("#search-input")
        self.assertTrue(field.evaluate("input => input === document.activeElement"))
        self.assertEqual(field.input_value(), "")

        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#search-form").is_hidden())

    def test_the_overview_opens_with_a_question_mark_and_from_the_menu(self):
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))
        self.page.keyboard.press("?")
        self.assertTrue(self.page.locator("#shortcuts").is_visible())

        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#shortcuts").is_hidden())

        self.page.click("#user-menu summary")
        self.page.click("#show-shortcuts")
        self.assertTrue(self.page.locator("#shortcuts").is_visible())

    def test_share_copies_the_original_without_a_share_sheet(self):
        self.context.grant_permissions(["clipboard-read", "clipboard-write"])
        self.page.add_init_script("delete Navigator.prototype.share")
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))
        share = self.page.locator("#share")
        expect(share).to_have_attribute("aria-label", "Copy link")
        expect(share.locator(".share-icon-copy")).to_be_visible()
        expect(share.locator(".share-icon-share")).to_be_hidden()

        share.click()
        expect(share.locator(".share-icon-copied")).to_be_visible()
        expect(share.locator(".share-icon-copy")).to_be_hidden()

        # Screen readers hear the outcome; the bar shows no text.
        status = self.page.locator("#share-status")
        expect(status).to_have_text("Link copied.")
        self.assertEqual(status.evaluate("e => e.getBoundingClientRect().width"), 1)

        copied = self.page.evaluate("navigator.clipboard.readText()")
        self.assertEqual(copied, "https://example.org/e0")
        expect(share.locator(".share-icon-copy")).to_be_visible(timeout=4000)

    def test_share_names_sharing_with_a_share_sheet(self):
        self.page.add_init_script("Navigator.prototype.share = async () => {}")
        self.page.goto(self.url(f"/all/{self.items[0].pk}/"))
        share = self.page.locator("#share")

        expect(share).to_have_attribute("aria-label", "Share")
        expect(share.locator(".share-icon-share")).to_be_visible()
        expect(share.locator(".share-icon-copy")).to_be_hidden()


class MediathekPictureBrowserTest(BrowserTestCase):
    """MediathekViewWeb names no picture; the broadcaster's page does."""

    def test_a_programme_shows_the_picture_of_its_page(self):
        pixel = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
        )
        user = baker.make(User, username="alice")
        feed = baker.make(Feed, title="Maus", url=MAUS_SERIES, kind=FeedKind.MEDIATHEK)
        baker.make(Subscription, user=user, feed=feed)
        programme = "https://www.ardmediathek.de/video/maus-1"
        entry = baker.make(Entry, feed=feed, page_url=programme, image_url="")
        give_states()
        self.sign_in(user)

        routes = {
            programme: page('<meta property="og:image" content="https://img.example.org/m.png">'),
            "https://img.example.org/m.png": httpx2.Response(200, content=pixel),
        }

        self.page.set_viewport_size(WIDE)
        directory = self.enterContext(tempfile.TemporaryDirectory())
        with override_settings(PICTURE_CACHE_DIR=directory), serve(routes):
            self.page.goto(self.url("/all/"))
            picture = self.page.locator(f"#play-{entry.pk} img")

            expect(picture).to_be_visible()
            self.page.wait_for_function(
                "img => img.complete && img.naturalWidth === 1", arg=picture.element_handle()
            )
