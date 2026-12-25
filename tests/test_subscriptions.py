# SPDX-License-Identifier: AGPL-3.0-or-later
import re
from unittest import mock

from django.test import TestCase
from django.utils import timezone
from django_pg_sse.models import StreamEvent
from model_bakery import baker

from sikio import library, tasks
from sikio.feeds import refresh
from sikio.models import Feed, FeedKind, Subscription, Tag, User

PAGE = "/subscriptions/"


class SubscriptionsTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.small = baker.make(
            Feed, title="Small Hours", url="https://example.org/small.xml", kind=FeedKind.PODCAST
        )
        self.late = baker.make(
            Feed, title="Late Hours", url="https://example.org/late.xml", kind=FeedKind.PODCAST
        )
        self.first = baker.make(Subscription, user=self.alice, feed=self.late)
        self.second = baker.make(Subscription, user=self.alice, feed=self.small)
        self.client.force_login(self.alice)


class RefreshTest(SubscriptionsTestCase):
    def test_a_refresh_claims_the_feed_and_queues_its_check(self):
        with mock.patch.object(tasks, "refresh_feed") as task:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertTrue(library.refresh(self.alice, self.first.pk))
        task.enqueue.assert_called_once_with(self.late.pk, self.alice.pk)
        self.assertIsNotNone(Feed.objects.get(pk=self.late.pk).refresh_claimed_at)

    def test_a_feed_checked_within_a_minute_or_claimed_is_left_alone(self):
        Feed.objects.filter(pk=self.late.pk).update(last_checked_at=timezone.now())
        Feed.objects.filter(pk=self.small.pk).update(refresh_claimed_at=timezone.now())
        with mock.patch.object(tasks, "refresh_feed") as task:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertFalse(library.refresh(self.alice, self.first.pk))
                self.assertFalse(library.refresh(self.alice, self.second.pk))

        task.enqueue.assert_not_called()

    def test_another_accounts_subscription_cannot_be_refreshed(self):
        theirs = baker.make(Subscription, feed=baker.make(Feed, url="https://example.org/x"))
        with self.assertRaises(Subscription.DoesNotExist):
            library.refresh(self.alice, theirs.pk)

    def test_all_refreshes_every_active_feed_not_checked_just_now(self):
        Subscription.objects.filter(pk=self.first.pk).update(paused=True)
        fresh = baker.make(
            Feed, url="https://example.org/fresh.xml", last_checked_at=timezone.now()
        )
        baker.make(Subscription, user=self.alice, feed=fresh)
        with mock.patch.object(tasks, "refresh_feed") as task:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(library.refresh_all(self.alice), 1)

        task.enqueue.assert_called_once_with(self.small.pk, self.alice.pk)

    def test_the_task_tells_the_account_that_asked(self):
        Feed.objects.filter(pk=self.small.pk).update(refresh_claimed_at=timezone.now())
        polled = refresh.Polled(not_modified=True)
        with mock.patch.object(refresh, "poll", return_value=polled):
            with self.captureOnCommitCallbacks(execute=True):
                tasks.refresh_feed.call(self.small.pk, self.alice.pk)

        told = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}", event="library-changed")
        self.assertEqual(told.count(), 1)
        self.assertIsNone(Feed.objects.get(pk=self.small.pk).refresh_claimed_at)


class PageTest(SubscriptionsTestCase):
    def listed(self) -> str:
        """The list's part of the page; the sidebar names the subscriptions too."""

        page = self.client.get(PAGE).content.decode()
        return page[page.index('id="subscriptions"') :]

    def test_the_page_lists_the_subscriptions_by_name_or_by_date_added(self):
        self.client.post(PAGE, {"action": "order", "order": "name"})
        listed = self.listed()
        self.assertLess(listed.index("Late Hours"), listed.index("Small Hours"))

        self.client.post(PAGE, {"action": "order", "order": "added"})
        listed = self.listed()
        self.assertLess(listed.index("Small Hours"), listed.index("Late Hours"))

    def test_a_feeds_problem_shows_in_words(self):
        Feed.objects.filter(pk=self.small.pk).update(last_error="gone")
        page = self.client.get(PAGE)
        self.assertContains(page, "The address no longer exists on its server.")
        self.assertContains(page, "Items already imported stay.")

    def test_pausing_and_resuming(self):
        self.client.post(PAGE, {"action": "pause", "subscription": self.first.pk})
        self.assertTrue(Subscription.objects.get(pk=self.first.pk).paused)
        self.assertContains(self.client.get(PAGE), "Polling paused")
        self.client.post(PAGE, {"action": "resume", "subscription": self.first.pk})
        self.assertFalse(Subscription.objects.get(pk=self.first.pk).paused)

    def test_a_refresh_from_the_page_shows_its_check(self):
        with mock.patch.object(tasks, "refresh_feed"):
            page = self.client.post(
                PAGE,
                {"action": "refresh", "subscription": self.second.pk},
                headers={"HX-Request": "true"},
            )

        self.assertContains(page, "Checking…")

    def test_a_refresh_just_after_the_last_says_so(self):
        Feed.objects.filter(pk=self.small.pk).update(last_checked_at=timezone.now())
        page = self.client.post(
            PAGE, {"action": "refresh", "subscription": self.second.pk}, follow=True
        )
        self.assertContains(page, "checked less than a minute ago")

    def test_another_accounts_subscription_is_not_found(self):
        theirs = baker.make(Subscription, feed=baker.make(Feed, url="https://example.org/x"))
        page = self.client.post(PAGE, {"action": "pause", "subscription": theirs.pk})
        self.assertEqual(page.status_code, 404)

    def test_without_subscriptions_the_page_leads_to_adding_one(self):
        Subscription.objects.filter(user=self.alice).delete()
        page = self.client.get(PAGE)
        self.assertContains(page, "Your collection starts with one good source.")
        self.assertContains(page, 'href="/add/"')

    def test_the_sidebar_and_the_menu_lead_here(self):
        content = self.client.get("/inbox/").content.decode()

        self.assertRegex(content, r'id="subscriptions-heading"[^>]*>\s*<a href="/subscriptions/"')
        self.assertRegex(content, r'id="sidebar-subscriptions-edit"\s+href="/subscriptions/"')
        self.assertRegex(content, r'aria-label="Manage subscriptions"')
        # The menu offers it at every width.
        self.assertRegex(
            content,
            r'id="menu-subscriptions"\s+href="/subscriptions/"\s+class="(?![^"]*lg:hidden)[^"]*">'
            r"Manage subscriptions<",
        )

    def test_the_page_loads_again_after_a_change_elsewhere(self):
        self.assertContains(self.client.get(PAGE), "data-live-reload")


class SearchTest(SubscriptionsTestCase):
    def found(self, q: str) -> str:
        """The names of the listed subscriptions, in their order."""

        page = self.client.get(PAGE, {"q": q}).content.decode()
        return " | ".join(re.findall(r'class="subscription-name[^"]*">([^<]+)</a>', page))

    def test_words_find_name_title_address_website_kind_and_tag(self):
        Subscription.objects.filter(pk=self.first.pk).update(name="Night Talk")
        Feed.objects.filter(pk=self.small.pk).update(
            kind=FeedKind.PEERTUBE, page_url="https://small.example.net/"
        )
        self.second.tags.add(baker.make(Tag, user=self.alice, name="Science"))

        for q, names in (
            ("night", "Night Talk"),
            ("LATE hours", "Night Talk"),
            ("late.xml", "Night Talk"),
            ("example.net", "Small Hours"),
            ("peertube", "Small Hours"),
            ("science", "Small Hours"),
            # Every word must match, in any order.
            ("hours small", "Small Hours"),
            ("hours", "Night Talk | Small Hours"),
            ("  ", "Night Talk | Small Hours"),
        ):
            with self.subTest(q=q):
                self.assertEqual(self.found(q), names)

    def test_a_search_counts_its_hits_or_says_none_match(self):
        page = self.client.get(PAGE, {"q": "small"})
        self.assertContains(page, "1 of 2 sources")
        self.assertContains(page, 'value="small"')

        page = self.client.get(PAGE, {"q": "nothing"})
        self.assertContains(page, "No subscription matches “nothing”.")
        self.assertNotContains(page, 'id="subscriptions-empty"')

    def test_htmx_replaces_the_rows_alone(self):
        page = self.client.get(
            PAGE,
            {"q": "small"},
            headers={"HX-Request": "true", "HX-Target": "div#subscription-rows"},
        )
        content = page.content.decode()

        self.assertTrue(content.lstrip().startswith('<div id="subscription-rows"'))
        self.assertNotIn("<h1", content)
        self.assertIn("Small Hours", content)
        # The same address answers the whole page without htmx, so a cache must keep both apart.
        self.assertIn("HX-Target", page["Vary"])

    def test_an_action_keeps_the_search_the_field_holds_now(self):
        # Each form sends the field's value, which may differ from the address it loaded with.
        page = self.client.get(PAGE, {"q": "hours"}).content.decode()
        # Check all, the order and each row's form.
        self.assertEqual(page.count('hx-include="#subscriptions-q"'), 4)
        self.assertNotIn('action="/subscriptions/?q=hours"', page)

        data = {"action": "pause", "subscription": self.second.pk, "q": "small"}
        page = self.client.post(PAGE, data, headers={"HX-Request": "true"})
        self.assertContains(page, "1 of 2 sources")
        self.assertEqual(page["HX-Replace-Url"], "/subscriptions/?q=small")

        page = self.client.post(PAGE, data | {"q": ""}, headers={"HX-Request": "true"})
        self.assertEqual(page["HX-Replace-Url"], "/subscriptions/")


class ExplainTest(TestCase):
    def test_each_reason_has_words_and_an_unknown_one_a_fallback(self):
        self.assertIn("no longer exists", refresh.explain("gone"))
        self.assertIn("Sikio can read", refresh.explain("InvalidFeedError"))
        self.assertIn("will try again", refresh.explain("unavailable"))

    def test_the_sidebar_names_a_problem_in_words(self):
        user = baker.make(User)
        feed = baker.make(Feed, url="https://example.org/broken.xml", last_error="gone")
        baker.make(Subscription, user=user, feed=feed)
        self.client.force_login(user)
        page = self.client.get("/inbox/")

        self.assertContains(page, 'title="The address no longer exists on its server."')
