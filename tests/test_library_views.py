# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime
from unittest import mock

import httpx2
from model_bakery import baker
from test_plus.test import TestCase

from sikio import rows
from sikio.models import (
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    StartView,
    Subscription,
    SubscriptionsShown,
    Tag,
    User,
)
from tests.feed_fixtures import described
from tests.test_library import daily
from tests.utils import feed_server, give_states


class LibraryViewTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice", start_view=StartView.INBOX)
        self.feed = baker.make(
            Feed, title="Small Hours", kind=FeedKind.PODCAST, url="https://example.org/feed.xml"
        )
        self.quiet = baker.make(Feed, title="Quiet Show", url="https://example.org/quiet.xml")
        self.subscription = baker.make(Subscription, user=self.alice, feed=self.feed)
        baker.make(Subscription, user=self.alice, feed=self.quiet, name="a calm one")
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        self.subscription.tags.add(self.tag)
        self.new = baker.make(Entry, feed=self.feed, title="New one")
        self.queued = baker.make(Entry, feed=self.feed, title="Queued one")
        PlaybackState.objects.create(user=self.alice, entry=self.queued, queue_rank=1)
        # The entries come from baker, not from store(); this gives them their states.
        give_states()
        self.client.force_login(self.alice)


class LibraryPageTest(LibraryViewTestCase):
    def test_signing_in_is_required(self):
        self.client.logout()

        for path in ("/", "/inbox/", "/feeds/1/"):
            with self.subTest(path):
                self.assertRedirects(
                    self.client.get(path), f"/login/?next={path}", fetch_redirect_response=False
                )

    def test_the_start_page_follows_the_preferences(self):
        page = self.get("/")
        self.assertEqual(page.context["filters"].status, "inbox")

        User.objects.filter(pk=self.alice.pk).update(start_view=StartView.QUEUE)
        self.assertEqual(self.get("/").context["filters"].status, "queue")

        User.objects.filter(pk=self.alice.pk).update(start_tag=self.tag)
        filters = self.get("/").context["filters"]
        self.assertEqual((filters.tag, filters.status), (self.tag.pk, "open"))

    def test_a_list_page_names_its_list_and_count(self):
        page = self.get("/queue/")
        self.assertEqual(page.context["filters"].status, "queue")
        self.assertContains(page, '<h1 class="text-title font-semibold">Queue</h1>', html=False)
        self.assertEqual(page.context["total"], 1)

    def test_a_feed_or_tag_page_names_it(self):
        path = f"/feeds/{self.quiet.pk}-x/"
        self.assertEqual(self.get(path).context["title"], "a calm one")
        self.assertEqual(self.get(f"/tags/{self.tag.pk}/history/").context["title"], "Talk")
        filters = self.get(f"/feeds/{self.feed.pk}/").context["filters"]
        self.assertEqual((filters.feed, filters.status), (self.feed.pk, "open"))

    def test_a_feed_or_tag_out_of_reach_is_not_found(self):
        bob = baker.make(User, username="bob")
        private = baker.make(Feed, title="Bob's private feed", url="https://example.org/p.xml")
        baker.make(Subscription, user=bob, feed=private)
        baker.make(Entry, feed=private)
        theirs = baker.make(Tag, user=bob, name="Secret")
        places = {"feed": private.pk, "tag": theirs.pk, "unknown": 999999}

        for name, pk in places.items():
            path = f"/{'tags' if name == 'tag' else 'feeds'}/{pk}/"
            with self.subTest(name):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_a_feed_reached_through_a_starred_entry_is_named(self):
        other = baker.make(Feed, title="Elsewhere", url="https://example.org/e.xml")
        self.alice.favourites.add(baker.make(Entry, feed=other))
        self.assertEqual(self.get(f"/feeds/{other.pk}/all/").context["title"], "Elsewhere")

    def test_the_day_of_the_history_counts_in_the_readers_time_zone(self):
        state = PlaybackState.objects.get(entry=self.queued)
        state.status = PlaybackStatus.HEARD
        state.completed_at = datetime(2026, 10, 6, 23, 30, tzinfo=UTC)
        state.save()
        path = "/history/?day=2026-10-07"
        self.assertEqual(self.get(path).context["total"], 0)

        self.client.cookies["tz"] = "Europe/Berlin"
        self.assertEqual(self.get(path).context["total"], 1)

    def test_no_template_comment_reaches_the_page(self):
        for path in ("/inbox/", f"/inbox/{self.new.pk}/"):
            with self.subTest(path.strip("/")):
                self.assertNotContains(self.get(path), "{#")

    def test_a_search_counts_its_matches(self):
        Entry.objects.filter(pk=self.new.pk).update(search_text="new one")
        self.assertEqual(self.get("/all/?q=new").context["total"], 1)


class SidebarTest(LibraryViewTestCase):
    def test_the_views_carry_their_counts_and_mark_the_current_one(self):
        heard = baker.make(Entry, feed=self.feed, title="Heard one")
        PlaybackState.objects.create(user=self.alice, entry=heard, status=PlaybackStatus.HEARD)
        page = self.get("/inbox/")
        self.assertRegex(page.content.decode(), r'href="/inbox/"\s+aria-current="page"')
        self.assertContains(page, 'id="view-inbox-count"')
        self.assertContains(page, 'id="view-queue-count"')
        # A live update needs every count in the page, so a list without one hides it.
        self.assertRegex(page.content.decode(), r'id="view-heard-count"\s+hidden')

        # A feed's history is no list of the whole library.
        within = self.get(f"/feeds/{self.feed.pk}/history/")
        self.assertNotIn('aria-current="page"', within.content.decode().split('id="view-all"')[0])

        views = {view["status"]: view["count"] for view in page.context["sidebar"]["views"]}
        self.assertEqual(views["inbox"], 1)
        self.assertEqual(views["queue"], 1)

    def test_tags_and_subscriptions_link_their_places_by_name(self):
        page = self.get(f"/feeds/{self.feed.pk}/")
        self.assertContains(page, f'href="/tags/{self.tag.pk}-talk/"')
        self.assertRegex(
            page.content.decode(),
            rf'href="/feeds/{self.feed.pk}-small-hours/"\s+aria-current="page"',
        )

        names = [row["label"] for row in page.context["sidebar"]["subscriptions"]]
        self.assertEqual(names, ["a calm one", "Small Hours"])

    def test_new_shows_only_subscriptions_with_unfinished_items_or_a_problem(self):
        User.objects.filter(pk=self.alice.pk).update(subscriptions_shown=SubscriptionsShown.NEW)
        names = lambda page: [row["label"] for row in page.context["sidebar"]["subscriptions"]]  # noqa: E731
        self.assertEqual(names(self.get("/inbox/")), ["Small Hours"])

        Feed.objects.filter(pk=self.quiet.pk).update(last_error="gone")
        self.assertEqual(names(self.get("/inbox/")), ["a calm one", "Small Hours"])

        Feed.objects.filter(pk=self.quiet.pk).update(last_error="")
        # The open feed stays listed.
        self.assertEqual(names(self.get(f"/feeds/{self.quiet.pk}/")), ["a calm one", "Small Hours"])

    def test_the_switch_saves_the_choice_and_returns_to_the_page(self):
        response = self.post(
            "library:subscriptions-shown", data={"shown": "new", "next": "/queue/"}
        )
        self.assertRedirects(response, "/queue/", fetch_redirect_response=False)

        self.alice.refresh_from_db()
        self.assertEqual(self.alice.subscriptions_shown, SubscriptionsShown.NEW)

    def test_the_switch_refuses_other_values_and_foreign_targets(self):
        response = self.post(
            "library:subscriptions-shown", data={"shown": "some", "next": "https://evil.example/"}
        )
        self.assertRedirects(response, "/", fetch_redirect_response=False)

        self.alice.refresh_from_db()
        self.assertEqual(self.alice.subscriptions_shown, SubscriptionsShown.ALL)
        self.assertEqual(self.client.get("/subscriptions/shown/").status_code, 405)


class ListRowsTest(LibraryViewTestCase):
    def setUp(self):
        super().setUp()
        Entry.objects.all().delete()
        self.items = daily(self.feed, rows.BATCH * 3)

    def test_a_list_shows_its_first_batch_and_a_sentinel_below(self):
        page = self.get("/inbox/")
        self.assertContains(page, f'id="entries-{self.items[0].pk}"')
        self.assertContains(page, f'id="entries-{self.items[rows.BATCH - 1].pk}"')
        self.assertNotContains(page, f'id="entries-{self.items[rows.BATCH].pk}"')
        self.assertContains(page, 'id="group-')

        last = self.items[rows.BATCH - 1].pk
        self.assertContains(page, f'hx-get="?after={last}"')
        self.assertNotContains(page, 'id="rows-earlier"')

    def test_the_sentinel_below_loads_the_next_batch_alone(self):
        last = self.items[rows.BATCH - 1].pk
        page = self.get(f"/inbox/?after={last}")
        self.assertNotContains(page, "<html")
        self.assertContains(page, f'id="entries-{self.items[rows.BATCH].pk}"')
        self.assertNotContains(page, f'id="entries-{last}"')
        self.assertContains(page, f'hx-get="?after={self.items[2 * rows.BATCH - 1].pk}"')

        end = self.get(f"/inbox/?after={self.items[2 * rows.BATCH - 1].pk}")
        self.assertNotContains(end, 'id="rows-later"')

    def test_the_sentinel_above_loads_the_batch_above(self):
        first = self.items[rows.BATCH + 3].pk
        page = self.get(f"/inbox/?before={first}")

        self.assertNotContains(page, "<html")
        self.assertContains(page, f'id="entries-{self.items[3].pk}"')
        self.assertNotContains(page, f'id="entries-{self.items[2].pk}"')
        self.assertContains(page, f'hx-get="?before={self.items[3].pk}"')
        self.assertNotContains(page, 'id="rows-later"')

    def test_the_sentinels_keep_the_search(self):
        Entry.objects.update(search_text="match")
        page = self.get("/all/?q=match")
        self.assertContains(page, f'hx-get="?q=match&amp;after={self.items[rows.BATCH - 1].pk}"')

    def test_an_unknown_cursor_ends_the_list(self):
        for query in ("after=999999", "before=999999", "after=abc"):
            with self.subTest(query):
                page = self.get(f"/inbox/?{query}")
                self.assertEqual(page.status_code, 200)
                self.assertNotContains(page, "<html")
                self.assertNotContains(page, 'id="entries-')

    def test_an_item_opens_a_window_around_it(self):
        item = self.items[2 * rows.BATCH]
        page = self.get(f"/inbox/{item.pk}-e/")
        self.assertRegex(page.content.decode(), rf'id="play-{item.pk}"[^>]*aria-current="true"')
        self.assertNotContains(page, f'id="entries-{self.items[0].pk}"')
        self.assertContains(page, f'hx-get="?before={self.items[rows.BATCH].pk}"')

    def test_an_item_out_of_reach_is_not_found(self):
        bob = baker.make(User, username="bob")
        private = baker.make(Feed, title="Private", url="https://example.org/p.xml")
        baker.make(Subscription, user=bob, feed=private)
        theirs = baker.make(Entry, feed=private)

        self.assertEqual(self.client.get(f"/inbox/{theirs.pk}/").status_code, 404)
        self.assertEqual(self.client.get("/inbox/999999/").status_code, 404)

    def test_a_live_reload_of_an_item_that_left_shows_the_list_at_its_address(self):
        gone = f"/inbox/{self.items[0].pk}/"
        self.items[0].delete()
        page = self.client.get(gone, headers={"HX-Request": "true", "X-Live-Reload": "true"})

        self.assertEqual(page.status_code, 200)
        self.assertEqual(page["HX-Replace-Url"], "/inbox/")
        self.assertContains(page, f'id="entries-{self.items[1].pk}"')

    def test_a_row_shows_its_source_outside_the_feed(self):
        item = self.items[0]
        self.assertContains(self.get("/inbox/"), "data-source")
        within = self.get(f"/feeds/{self.feed.pk}/")
        self.assertNotContains(within, "data-source")
        self.assertContains(within, f'href="/feeds/{self.feed.pk}-small-hours/{item.pk}-e0/"')


class EmptyListTest(LibraryViewTestCase):
    def test_an_empty_list_says_what_it_would_hold(self):
        Entry.objects.all().delete()

        for path, text in [
            ("/inbox/", "Nothing new."),
            ("/queue/", "Nothing in the queue."),
            ("/history/", "Nothing heard yet."),
            ("/favourites/", "No favourites yet."),
            ("/all/", "No items yet."),
            (f"/feeds/{self.feed.pk}/", "Nothing unfinished."),
            ("/all/?q=bridges", "Nothing matches “bridges”."),
        ]:
            with self.subTest(text):
                page = self.get(path)
                self.assertContains(page, 'id="list-empty"')
                self.assertContains(page, text)

    def test_a_list_with_items_has_no_empty_state(self):
        self.assertNotContains(self.get("/inbox/"), 'id="list-empty"')


class DetailViewTest(LibraryViewTestCase):
    def test_an_item_page_shows_the_list_and_the_detail(self):
        Entry.objects.filter(pk=self.new.pk).update(description="<p>Some notes</p>")
        page = self.get(f"/inbox/{self.new.pk}-new-one/")

        self.assertContains(page, f'data-entry-id="{self.new.pk}"')
        self.assertContains(page, 'id="item-notes"')
        self.assertContains(page, "Some notes")
        # The source has no icon, so it shows its initial.
        self.assertRegex(page.content.decode(), r'id="item-source-mark"[^>]*>\s*S\s*</a>')
        self.assertContains(page, 'id="list"')
        self.assertContains(page, "<title>New one · Sikio</title>", html=False)
        self.assertRegex(page.content.decode(), r'id="item-back"\s+href="/inbox/"')

    def test_the_detail_links_the_list_of_its_source(self):
        # The queue holds many sources; the source's list offers its settings and unsubscribing.
        url = f"/feeds/{self.feed.pk}-small-hours/"
        page = self.get(f"/queue/{self.queued.pk}/").content.decode()
        detail = page.split('id="item-detail"')[1]
        self.assertRegex(detail, rf'id="item-source"\s+href="{url}"')
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_list_page_has_an_empty_detail(self):
        page = self.get("/inbox/")
        self.assertContains(page, 'id="item-detail"')
        self.assertNotContains(page, 'data-entry-id="')

    def test_a_request_for_the_detail_renders_it_alone(self):
        page = self.client.get(
            f"/inbox/{self.new.pk}/",
            headers={"HX-Request": "true", "HX-Target": "section#item-detail"},
        )
        content = page.content.decode()

        self.assertTrue(content.lstrip().startswith("<title>New one · Sikio</title>"))
        self.assertIn(f'data-entry-id="{self.new.pk}"', content)
        self.assertNotIn('id="list"', content)
        self.assertNotIn('id="sidebar"', content)

    def test_both_answers_vary_on_the_target(self):
        for target in ("section#item-detail", ""):
            with self.subTest(target or "page"):
                page = self.client.get(f"/inbox/{self.new.pk}/", headers={"HX-Target": target})
                self.assertIn("HX-Target", page["Vary"])

    def test_a_boosted_request_renders_the_page(self):
        page = self.client.get(
            f"/inbox/{self.new.pk}/",
            headers={"HX-Request": "true", "HX-Target": "main#page-content"},
        )
        self.assertContains(page, 'id="list"')

    def test_an_item_without_notes_says_so(self):
        Entry.objects.filter(pk=self.new.pk).update(description="")
        self.assertContains(self.get(f"/inbox/{self.new.pk}/"), 'id="item-no-notes"')

    def test_the_chapters_list_their_times(self):
        chapters = [{"at": 0, "title": "Opening"}, {"at": 125, "title": "Talk"}]
        Entry.objects.filter(pk=self.new.pk).update(chapters=chapters)
        page = self.get(f"/inbox/{self.new.pk}/")
        self.assertContains(page, 'id="item-chapters"')
        self.assertContains(page, "2:05")

    def test_the_rows_load_their_detail_in_place(self):
        page = self.get("/inbox/")
        self.assertRegex(
            page.content.decode(),
            rf'id="play-{self.new.pk}"[^>]*hx-target="#item-detail"',
        )


def opening_tag(page: str, start: str) -> str:
    """The opening tag that begins with `start`."""

    tag = page[page.index(start) :]
    return tag[: tag.index(">")]


class SearchViewTest(LibraryViewTestCase):
    def setUp(self):
        super().setUp()
        Entry.objects.filter(pk=self.new.pk).update(search_text="new one")
        Entry.objects.filter(pk=self.queued.pk).update(search_text="queued one")

    def search(self, path: str) -> str:
        page = self.client.get(path, headers={"HX-Request": "true", "HX-Target": "div#list-scroll"})
        self.assertEqual(page.status_code, 200)
        self.assertIn("HX-Target", page["Vary"])
        return page.content.decode()

    def test_the_field_opens_with_a_search(self):
        closed = self.get("/all/").content.decode()
        self.assertRegex(closed, r'id="toggle-search"[^>]*aria-expanded="false"')
        self.assertRegex(closed, r'<form id="search-form"[^>]*hidden')

        opened = self.get("/all/?q=new").content.decode()
        self.assertRegex(opened, r'id="toggle-search"[^>]*aria-expanded="true"')
        self.assertNotRegex(opened, r'<form id="search-form"[^>]*hidden')
        self.assertRegex(opened, r'name="q"[^>]*value="new"')

    def test_the_field_searches_the_list_as_one_types(self):
        form = opening_tag(self.get("/all/").content.decode(), '<form id="search-form"')
        self.assertIn('hx-get="/all/"', form)
        self.assertIn('hx-target="#list-scroll"', form)
        self.assertIn("delay:300ms", form)
        self.assertIn('hx-replace-url="true"', form)

    def test_a_search_renders_the_list_alone(self):
        content = self.search("/all/?q=new")

        self.assertIn('id="list-scroll"', content)
        self.assertIn(f'id="entries-{self.new.pk}"', content)
        self.assertNotIn(f'id="entries-{self.queued.pk}"', content)
        self.assertRegex(content, r'id="list-total"[^>]*hx-swap-oob="true"')
        self.assertNotIn('id="sidebar"', content)
        self.assertNotIn('id="item-detail"', content)

    def test_a_search_without_matches_says_so(self):
        self.assertIn("Nothing matches “bridges”.", self.search("/all/?q=bridges"))

    def test_a_search_keeps_the_shown_item_and_the_day(self):
        page = self.get(f"/history/{self.new.pk}/?day=2026-10-07").content.decode()
        form = opening_tag(page, '<form id="search-form"')

        self.assertIn(f'hx-get="/history/{self.new.pk}-new-one/"', form)
        self.assertRegex(page, r'name="day"\s+value="2026-10-07"')
        # The calendar's month belongs to the search form as well.
        self.assertRegex(page, r'name="month"\s+value="2026-10"\s+form="search-form"')


class ListHeadTest(LibraryViewTestCase):
    def setUp(self):
        super().setUp()
        state = PlaybackState.objects.get(entry=self.queued)
        state.status = PlaybackStatus.HEARD
        state.completed_at = datetime(2026, 10, 7, 12, tzinfo=UTC)
        state.save()

    def test_the_history_offers_a_closed_calendar(self):
        content = self.get("/history/").content.decode()
        self.assertRegex(content, r'<button id="toggle-calendar"[^>]*aria-expanded="false"')
        self.assertRegex(content, r'<div id="history-calendar"\s+hidden')
        self.assertNotIn('id="history-calendar"', self.get("/inbox/").content.decode())

    def test_a_day_opens_the_calendar_on_its_month(self):
        content = self.get("/history/?day=2026-10-07").content.decode()

        self.assertNotRegex(content, r'<div id="history-calendar"\s+hidden')
        self.assertRegex(content, r'id="calendar-month"[^>]*>\s*October 2026')
        self.assertRegex(
            content, r'id="calendar-day-2026-10-07"\s+href="/history/"\s+aria-current="date"'
        )
        self.assertRegex(content, r'<a id="toggle-calendar"\s+href="/history/"')

    def test_a_month_loads_alone_for_the_calendar(self):
        page = self.client.get(
            "/history/?month=2026-10",
            headers={"HX-Request": "true", "HX-Target": "div#history-calendar"},
        )
        content = page.content.decode()

        self.assertIn('<div id="history-calendar"', content)
        self.assertNotIn('id="list-head"', content)
        self.assertIn('href="/history/?day=2026-10-07"', content)
        self.assertIn('hx-get="?month=2026-09"', content)
        self.assertNotIn('id="list"', content)

    def test_an_invalid_month_shows_this_month(self):
        for month in ("2026-13", "x", "2026-1"):
            with self.subTest(month):
                self.assertEqual(self.get(f"/history/?month={month}").status_code, 200)

    def test_a_feed_offers_its_lists(self):
        content = self.get(f"/feeds/{self.feed.pk}/").content.decode()

        self.assertRegex(
            content, rf'href="/feeds/{self.feed.pk}-small-hours/"\s+aria-current="page"'
        )
        self.assertIn(f'href="/feeds/{self.feed.pk}-small-hours/history/"', content)
        self.assertNotIn('aria-label="Status"', self.get("/inbox/").content.decode())

    def test_a_search_in_the_history_counts_the_calendar_again(self):
        page = self.client.get(
            "/history/?q=nothing&month=2026-10",
            headers={"HX-Request": "true", "HX-Target": "div#list-scroll"},
        )
        content = page.content.decode()

        self.assertRegex(content, r'id="history-calendar"[^>]*hx-swap-oob="innerHTML"')
        self.assertNotIn("calendar-day-2026-10-07", content)
        self.assertNotIn('id="list-scroll" hx-swap-oob', content)


class TotalTest(LibraryViewTestCase):
    def test_a_page_takes_its_total_from_the_sidebars_tally(self):
        with mock.patch("sikio.views.library_queries.count") as count:
            page = self.get("/queue/")
            action = {"action": "star", "starred": "true"}
            self.client.post(f"/inbox/{self.new.pk}/", action, headers={"HX-Request": "true"})

        count.assert_not_called()
        self.assertEqual(page.context["total"], 1)

    def test_the_lists_of_finished_entries_count_on_their_own(self):
        for path in ("/history/", "/favourites/", "/all/"):
            with (
                self.subTest(path.strip("/")),
                mock.patch("sikio.views.library_queries.count", return_value=7) as count,
            ):
                self.assertEqual(self.get(path).context["total"], 7)
                count.assert_called_once()

    def test_a_search_or_a_day_counts_on_its_own(self):
        Entry.objects.filter(pk=self.new.pk).update(search_text="new one")
        self.assertEqual(self.get("/all/?q=new").context["total"], 1)
        self.assertEqual(self.get("/history/?day=2026-10-07").context["total"], 0)


class ReadingTest(LibraryViewTestCase):
    def setUp(self):
        super().setUp()
        Entry.objects.filter(pk=self.new.pk).update(chapters_url="https://example.org/c.json")

    def test_a_pending_chapters_file_loads_after_the_detail(self):
        content = self.get(f"/inbox/{self.new.pk}/").content.decode()
        self.assertRegex(
            content,
            rf'id="item-reading"\s+hx-get="/inbox/{self.new.pk}-new-one/"[^>]*hx-trigger="load"',
        )

    def test_the_reading_part_fetches_the_chapters(self):
        body = b'{"chapters": [{"startTime": 0, "title": "A"}, {"startTime": 75, "title": "B"}]}'
        with feed_server(lambda request: httpx2.Response(200, content=body)):
            part = self.get(f"/inbox/{self.new.pk}/?part=reading")

        content = part.content.decode()
        self.assertTrue(content.lstrip().startswith('<section id="item-reading"'))
        self.assertIn('id="item-chapters"', content)
        self.assertNotIn('hx-trigger="load"', content)


class VideoReadingTest(LibraryViewTestCase):
    def test_a_video_without_a_description_loads_it_after_the_detail(self):
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)
        Entry.objects.filter(pk=self.new.pk).update(video_id="abcdefghijk", description="")
        content = self.get(f"/inbox/{self.new.pk}/").content.decode()
        self.assertRegex(content, r'id="item-reading"\s+hx-get="[^"]+"[^>]*hx-trigger="load"')

        with feed_server(lambda request: httpx2.Response(200, text=described("About the video."))):
            part = self.get(f"/inbox/{self.new.pk}/?part=reading")
        self.assertContains(part, "About the video.")
        self.assertNotContains(part, 'hx-trigger="load"')
