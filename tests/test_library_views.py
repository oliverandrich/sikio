# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime

from model_bakery import baker
from test_plus.test import TestCase

from sikio.models import (
    Entry,
    Feed,
    PlaybackState,
    PlaybackStatus,
    StartView,
    Subscription,
    SubscriptionsShown,
    Tag,
    User,
)


class LibraryViewTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice", start_view=StartView.INBOX)
        self.feed = baker.make(Feed, title="Small Hours", url="https://example.org/feed.xml")
        self.quiet = baker.make(Feed, title="Quiet Show", url="https://example.org/quiet.xml")
        self.subscription = baker.make(Subscription, user=self.alice, feed=self.feed)
        baker.make(Subscription, user=self.alice, feed=self.quiet, name="a calm one")
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        self.subscription.tags.add(self.tag)
        self.new = baker.make(Entry, feed=self.feed, title="New one")
        self.queued = baker.make(Entry, feed=self.feed, title="Queued one")
        PlaybackState.objects.create(user=self.alice, entry=self.queued, queue_rank=1)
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
        self.assertNotContains(page, 'id="view-heard-count"')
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
