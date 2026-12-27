# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import re

import httpx2
from django.urls import reverse
from playwright.sync_api import expect

from model_bakery import baker

from sikio import library, playback
from sikio.models import Entry, Feed, FeedKind, Subscription, User
from tests.feed_fixtures import podcast
from tests.test_feeds_discovery import serve
from tests.utils import feed_server, give_states

from tests.test_browser_library import PHONE, WIDE, LibraryBrowserTestCase


class SettingsBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(WIDE)

    def stored(self) -> User:
        return User.objects.get(pk=self.user.pk)

    def test_the_menu_leads_to_the_settings_and_a_change_saves_at_once(self):
        self.page.goto(self.url("/inbox/"))
        self.page.click("#user-menu summary")
        self.page.click("#menu-settings")
        expect(self.page).to_have_url(self.url("/account/settings/"))

        self.page.select_option("#settings-start", "inbox")
        expect(self.page.locator("#settings-saved")).to_have_text("Saved.")
        self.assertEqual(self.stored().start_view, "inbox")

        with self.page.expect_response(lambda response: response.request.method == "POST"):
            self.page.click("#settings-play_on")
        self.assertFalse(self.stored().play_on)

    def test_a_change_saves_after_another_tab_changed_the_token(self):
        self.page.goto(self.url("/account/settings/"))

        # A sign-in in another tab replaces the token in the cookie of both.
        self.context.clear_cookies(name="csrftoken")
        other = self.context.new_page()
        other.goto(self.url("/account/settings/"))
        other.close()
        with self.page.expect_response("**/account/settings/") as response:
            self.page.click("#settings-play_on")

        self.assertEqual(response.value.status, 200)
        expect(self.page.locator("#settings-saved")).to_have_text("Saved.")
        self.assertFalse(self.stored().play_on)

    def test_a_checkbox_takes_the_accent_colour(self):
        self.page.goto(self.url("/account/settings/"))
        accent, expected = self.page.locator("#settings-play_on").evaluate(
            "e => { const p = document.createElement('i');"
            " p.style.color = 'var(--color-accent)'; e.after(p);"
            " const v = getComputedStyle(p).color; p.remove();"
            " return [getComputedStyle(e).accentColor, v] }"
        )

        self.assertEqual(accent, expected)

    def test_a_new_language_shows_the_page_in_it(self):
        self.page.goto(self.url("/account/settings/"))
        self.page.locator("#player-dock").evaluate("e => (e.dataset.probe = 'kept')")
        self.page.select_option("#settings-locale", "de")

        expect(self.page.locator("h1")).to_have_text("Einstellungen")
        expect(self.page.locator("#settings-locale")).to_have_value("de")
        expect(self.page.locator("#player-dock[data-probe=kept]")).to_be_attached()

    def test_account_pages_sit_beside_the_sidebar(self):
        self.page.goto(self.url(reverse("ithibati:passkeys")))
        sidebar = self.page.locator("#sidebar").bounding_box()
        content = self.page.locator("#member-content").bounding_box()
        assert sidebar and content

        self.assertLess(sidebar["x"] + sidebar["width"], content["x"] + 1)
        expect(self.page.locator("#member-content h1")).to_be_visible()


class AddSourceBrowserTest(LibraryBrowserTestCase):
    def test_the_add_button_heads_the_sidebar_and_floats_on_a_phone(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/inbox/"))
        button = self.page.locator("#sidebar-add")
        expect(button).to_be_visible()
        expect(self.page.locator("#add-button")).to_be_hidden()

        lists = self.page.locator("#sidebar nav").first.bounding_box()
        box = button.bounding_box()
        assert box and lists
        self.assertLess(box["y"], lists["y"])
        # The full width of the sidebar, with a frame.
        self.assertGreater(box["width"], 200)
        self.assertNotEqual(button.evaluate("e => getComputedStyle(e).borderTopWidth"), "0px")

        self.page.set_viewport_size(PHONE)
        expect(button).to_be_hidden()

        floating = self.page.locator("#add-button")
        expect(floating).to_be_visible()

        floating.click()
        expect(self.page.locator("#add-q")).to_be_visible()

    def test_the_page_is_as_wide_as_the_subscriptions(self):
        self.page.set_viewport_size(WIDE)
        self.page.goto(self.url("/add/"))
        width = self.page.locator("#add-form").evaluate("e => e.getBoundingClientRect().width")
        self.assertGreater(width, 900)

    def test_a_link_previews_its_feed_and_subscribes_with_the_choices(self):
        self.page.set_viewport_size(WIDE)
        feed = "https://example.org/late.xml"
        with serve({feed: podcast("Late Hours")}):
            self.page.goto(self.url("/inbox/"))
            self.page.click("#sidebar-add")
            self.page.fill("#add-q", feed)
            self.page.click("#add-form button")
            expect(self.page.locator("#found-1")).to_contain_text("Late Hours")

            self.page.click("#found-1 button[command=show-modal]")
            dialog = self.page.locator("#subscribe")
            expect(dialog).to_be_visible()

            dialog.get_by_label("Queue").check()
            dialog.locator("button:not([type])").click()
            expect(self.page.locator("#page-content h1")).to_contain_text("Late Hours")

        subscription = Subscription.objects.get(user=self.user, feed__url=feed)
        self.assertEqual(subscription.delivery, "queue")
        expect(self.page.locator(f"#source-{subscription.feed.pk}")).to_be_visible()

    def test_a_search_lists_the_hits_filters_them_and_subscribes_one(self):
        from tests.test_add_source import apple
        from tests.test_youtube_search import channel, results, video

        self.page.set_viewport_size(WIDE)
        feed = "https://example.org/late.xml"
        answers = {
            "https://itunes.apple.com/search": json.dumps(apple(("Late Hours", feed))),
            "https://www.youtube.com/results": results(channel(title="Late Hours Live"), video()),
            feed: podcast("Late Hours"),
        }
        with feed_server(
            lambda request: httpx2.Response(
                200, text=answers.get(str(request.url).split("?")[0], "")
            )
        ):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "late hours")
            self.page.click("#add-form button")
            rows = self.page.locator("#add-found > li")
            expect(rows).to_have_count(3)
            self.assertEqual(rows.first.locator("p").first.inner_text(), "Late Hours")

            self.page.click("label[for=kind-video]")
            expect(self.page.locator("#add-found > li:visible")).to_have_count(1)
            expect(self.page.locator("#add-found > li:visible")).to_have_attribute(
                "data-kind", "video"
            )

            self.page.click("label[for=kind-podcast]")
            row = self.page.locator("#add-found > li:visible")
            row.locator("button[command=show-modal]").click()
            self.page.locator("dialog[open] button:not([type])").click()
            expect(self.page.locator("#page-content h1")).to_contain_text("Late Hours")

        self.assertTrue(Subscription.objects.filter(user=self.user, feed__url=feed).exists())

    def test_the_kinds_of_media_ccc_de_filter_the_hits(self):
        from tests.feed_fixtures import CCC_API, ccc_conference, ccc_event
        from tests.test_feeds_discovery import serve

        answers = {
            f"{CCC_API}/events/search": {"events": [ccc_event("opening")]},
            f"{CCC_API}/conferences": {"conferences": [ccc_conference()]},
        }
        with serve(answers):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "40c3")
            self.page.click("#add-form button")
            for kind in ("ccc-conference", "ccc-talk"):
                self.page.click(f"label[for=kind-{kind}]")
                shown = self.page.locator("#add-found > li:visible")
                expect(shown).to_have_count(1)
                expect(shown).to_have_attribute("data-kind", kind)

    def test_a_peertube_channel_hit_filters_and_subscribes_through_its_page(self):
        from tests.feed_fixtures import PEERTUBE_FEED_URL
        from tests.test_feeds_discovery import CHANNEL_HIT, INDEX, VIDEO_HIT, instance, serve

        self.page.set_viewport_size(WIDE)
        routes = {
            f"{INDEX}/api/v1/search/video-channels": {"data": [CHANNEL_HIT]},
            f"{INDEX}/api/v1/search/videos": {"data": [VIDEO_HIT]},
            CHANNEL_HIT["url"]: "<html></html>",
            **instance(),
        }
        with serve(routes):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "talks")
            self.page.click("#add-form button")
            expect(self.page.locator("#add-found > li")).to_have_count(2)

            self.page.click("label[for=kind-peertube-channel]")
            visible = self.page.locator("#add-found > li:visible")
            expect(visible).to_have_count(1)
            expect(visible).to_have_attribute("data-kind", "peertube-channel")

            video = self.page.locator('#add-found > li[data-kind="peertube-video"]')
            self.assertEqual(video.evaluate("row => getComputedStyle(row).display"), "none")

            visible.locator("button[command=show-modal]").click()
            self.page.locator("dialog[open] button:not([type])").click()
            expect(self.page.locator("#page-content h1")).to_contain_text("Talks")

        feed = Subscription.objects.get(user=self.user, feed__url=PEERTUBE_FEED_URL).feed
        self.assertEqual(feed.kind, "peertube")

    def test_a_mediathek_programme_saves_in_its_row_and_its_series_subscribes(self):
        from tests.feed_fixtures import mediathek
        from tests.feed_fixtures import (
            MAUS_SERIES,
            MEDIATHEK_PUBLIC,
            mediathek_results,
            programme,
        )

        self.page.set_viewport_size(WIDE)
        routes = {
            f"{MEDIATHEK_PUBLIC}/api/query": mediathek_results(programme()),
            MAUS_SERIES.split("?")[0]: mediathek(),
        }
        with serve(routes):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "maus")
            self.page.click("#add-form button")
            expect(self.page.locator("#add-found > li")).to_have_count(2)

            self.page.click("label[for=kind-mediathek-programme]")
            visible = self.page.locator("#add-found > li:visible")
            expect(visible).to_have_count(1)

            visible.get_by_role("button", name="To the queue").click()
            expect(visible.get_by_role("status")).to_contain_text("to the queue")
            # The list stays, so another programme or the series can follow.
            expect(self.page.locator("#add-found > li")).to_have_count(2)

            self.page.click("label[for=kind-mediathek-series]")
            series = self.page.locator('#add-found > li[data-kind="mediathek-series"]')
            series.locator("button[command=show-modal]").click()
            self.page.locator("dialog[open] button:not([type])").click()
            expect(self.page.locator("#page-content h1")).to_contain_text(
                "Die Sendung mit der Maus"
            )

        self.assertEqual(self.user.saved.get().title, "Sachgeschichte: Immer geradeaus")
        self.assertTrue(Subscription.objects.filter(user=self.user, feed__url=MAUS_SERIES).exists())

    def test_a_mediathek_programme_row_fits_a_phone(self):
        from tests.feed_fixtures import MEDIATHEK_PUBLIC, mediathek_results, programme

        self.page.set_viewport_size(PHONE)
        with serve({f"{MEDIATHEK_PUBLIC}/api/query": mediathek_results(programme())}):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "maus")
            self.page.click("#add-form button")
            row = self.page.locator('#add-found > li[data-kind="mediathek-programme"]')
            self.page.click("label[for=kind-mediathek-programme]")

            expect(row.get_by_role("button", name="To the queue")).to_be_visible()

        fits = row.evaluate("row => row.scrollWidth <= row.clientWidth")
        self.assertTrue(fits)
        self.assertLessEqual(
            self.page.evaluate("document.documentElement.scrollWidth"), PHONE["width"]
        )


class SubscriptionsBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(WIDE)
        self.subscription = Subscription.objects.get(user=self.user, feed=self.feed)
        self.row = self.page.locator(f"#subscription-{self.subscription.pk}")

    def test_a_check_clears_the_feeds_problem(self):
        Feed.objects.filter(pk=self.feed.pk).update(last_error="gone")
        with serve({self.feed.url: podcast()}):
            self.page.goto(self.url("/subscriptions/"))
            expect(self.row).to_contain_text("no longer exists")
            self.row.get_by_role("button", name="Check now").click()
            expect(self.row).not_to_contain_text("no longer exists")

        self.assertEqual(Feed.objects.get(pk=self.feed.pk).last_error, "")

    def haken(self) -> Subscription:
        feed = baker.make(
            Feed,
            title="Haken dran – das Social-Media-Update der c't",
            kind=FeedKind.PEERTUBE,
            url="https://video.example.org/feeds/videos.xml?videoChannelId=1135",
        )
        return baker.make(Subscription, user=self.user, feed=feed)

    def test_the_list_is_wide_and_shows_a_long_name_whole(self):
        haken = self.haken()
        self.page.goto(self.url("/subscriptions/"))
        width = self.page.locator("#subscriptions").evaluate("e => e.getBoundingClientRect().width")
        self.assertGreater(width, 900)

        # The address truncates first.
        name = self.page.locator(f"#subscription-{haken.pk} .subscription-name")
        self.assertLessEqual(*name.evaluate("e => [e.scrollWidth, e.clientWidth]"))

    def test_the_search_filters_the_rows_through_an_order_and_a_reload(self):
        self.haken()
        self.page.goto(self.url("/subscriptions/"))
        self.wait_for_stream(self.user.pk)
        self.page.fill("#subscriptions-q", "peertube")
        expect(self.row).to_be_hidden()
        expect(self.page).to_have_url(re.compile(r"\?q=peertube$"))

        # The order form loaded before the search and still keeps it.
        self.page.get_by_role("button", name="By date added").click()
        expect(self.page.locator("#subscriptions-order [aria-pressed=true]")).to_have_text(
            "By date added"
        )
        expect(self.row).to_be_hidden()
        expect(self.page).to_have_url(re.compile(r"\?q=peertube$"))

        # A focused field holds a live reload back.
        self.page.locator("#subscriptions-q").blur()
        library.pause(self.user, self.subscription.pk, paused=True)
        expect(self.page.locator("#subscriptions li")).to_have_count(1)
        expect(self.page.locator("#subscriptions-q")).to_have_value("peertube")

    def test_the_pencil_and_the_menu_lead_here_from_lg(self):
        self.page.goto(self.url("/inbox/"))
        pencil = self.page.locator("#sidebar-subscriptions-edit")
        heading = self.page.locator("#subscriptions-heading").bounding_box()
        box = pencil.bounding_box()
        assert box and heading
        # On the heading's line, inside the sidebar.
        self.assertAlmostEqual(
            box["y"] + box["height"] / 2, heading["y"] + heading["height"] / 2, delta=2
        )
        self.assertLessEqual(box["x"] + box["width"], 256)

        self.page.click("#user-menu summary")
        expect(self.page.locator("#menu-subscriptions")).to_be_visible()

        self.page.keyboard.press("Escape")
        pencil.click()
        expect(self.page.locator("#page-content h1")).to_have_text("Your subscriptions")

    def test_pausing_elsewhere_shows_on_the_page(self):
        self.page.goto(self.url("/subscriptions/"))
        self.wait_for_stream(self.user.pk)
        library.pause(self.user, self.subscription.pk, paused=True)
        expect(self.row).to_contain_text("Polling paused")


class PlacesBrowserTest(LibraryBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(PHONE)
        self.entries = baker.make(Entry, feed=self.feed, _quantity=2)
        give_states()

    def test_a_list_leads_to_the_places_and_a_subscription_to_its_list(self):
        self.page.goto(self.url("/inbox/"))
        self.page.click("#list-back")
        expect(self.page).to_have_url(self.url("/library/"))

        # A finger needs 44 pixels; the sidebar's rows are lower elsewhere.
        link = self.page.locator(f"#source-{self.feed.pk}")
        self.assertGreaterEqual(link.evaluate("e => e.getBoundingClientRect().height"), 44)

        self.page.click(f"#source-{self.feed.pk}")
        expect(self.page.locator("#page-content h1")).to_contain_text("Small Hours")

    def test_a_change_elsewhere_counts_again(self):
        self.page.goto(self.url("/library/"))
        self.wait_for_stream(self.user.pk)
        place = self.page.locator(f"#source-{self.feed.pk}-count")
        expect(place).to_contain_text("2")

        playback.mark(self.user, self.entries[0].pk, "heard")
        expect(place).to_contain_text("1")


class OPMLBrowserTest(LibraryBrowserTestCase):
    def test_a_file_shows_its_sources_and_imports_them(self):
        from tests.test_opml import document, outline

        self.page.set_viewport_size(WIDE)
        feed = "https://example.org/late.xml"
        content = document(outline(feed, "Late Hours"))
        with serve({feed: podcast("Late Hours")}):
            self.page.goto(self.url("/subscriptions/"))
            self.page.click("#opml-import-link")
            self.page.set_input_files(
                "#opml-file", {"name": "list.opml", "mimeType": "text/xml", "buffer": content}
            )
            self.page.click("#opml-form button")
            expect(self.page.locator("#opml-sources")).to_contain_text("Late Hours")
            self.assertFalse(Subscription.objects.filter(feed__url=feed).exists())

            self.page.click("#opml-import")
            expect(self.page.locator("#opml-summary")).to_contain_text("1 imported")

        self.assertTrue(Subscription.objects.filter(user=self.user, feed__url=feed).exists())


class TransferBrowserTest(LibraryBrowserTestCase):
    def test_a_library_from_another_account_brings_its_queue_and_progress(self):
        import json

        from sikio import transfer
        from sikio.feeds import parser, store
        from sikio.models import PlaybackState

        self.page.set_viewport_size(WIDE)
        feed = "https://example.org/late.xml"
        stored = store.store(parser.parse(podcast("Late Hours"), feed))
        other = baker.make(User)
        baker.make(Subscription, user=other, feed=stored.feed)
        give_states()
        PlaybackState.objects.filter(user=other).update(
            status="in_progress", position=600, queue_rank=1
        )

        content = json.dumps(transfer.export(other)).encode()
        with serve({feed: podcast("Late Hours")}):
            self.page.goto(self.url("/subscriptions/library/"))
            with self.page.expect_download() as download:
                self.page.click("#transfer-export")
            self.assertEqual(download.value.suggested_filename, "sikio-library.json")

            self.page.set_input_files(
                "#transfer-file",
                {"name": "library.json", "mimeType": "application/json", "buffer": content},
            )
            self.page.click("#transfer-form button")
            expect(self.page.locator("#transfer-result")).to_contain_text("1 item restored")

        self.page.goto(self.url("/queue/"))
        row = self.page.locator("#page-content article").first

        expect(row).to_contain_text("One & two")
        expect(row.locator("[role=progressbar]")).to_be_visible()


class SaveItemBrowserTest(LibraryBrowserTestCase):
    def test_a_video_link_saves_the_video_alone_into_the_queue(self):
        from tests.test_item import youtube_routes

        self.page.set_viewport_size(WIDE)
        with serve(youtube_routes()):
            self.page.goto(self.url("/add/"))
            self.page.fill("#add-q", "https://youtu.be/abcdefghijk")
            self.page.click("#add-form button")
            expect(self.page.locator("#add-item")).to_contain_text("A good video")

            self.page.click("#add-item button[value=queue]")
            expect(self.page.locator("#add-saved")).to_contain_text("to the queue")

            self.page.click("#add-saved a")

        expect(self.page.locator("#page-content article").first).to_contain_text("A good video")
        self.assertFalse(
            Subscription.objects.filter(user=self.user, feed__url__contains="youtube").exists()
        )
