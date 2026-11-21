# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import re
from unittest import mock

from django.core import signing
from django.test import TestCase
from model_bakery import baker

from sikio import sources
from sikio.models import Entry, Feed, Platforms, Subscription, User
from tests.feed_fixtures import podcast
from tests.test_feeds_discovery import page, serve

ADD = "/add/"
FEED = "https://example.org/feed.xml"
OTHER = "https://example.org/other.xml"
SITE = "https://example.org/"


def linking(*hrefs: str) -> str:
    links = "".join(
        f'<link rel="alternate" type="application/rss+xml" href="{href}">' for href in hrefs
    )
    return page(links)


class AddSourceTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.client.force_login(self.alice)

    def look_up(self, q: str, routes: dict):
        with serve(routes):
            return self.client.post(
                ADD, {"action": "lookup", "q": q}, headers={"HX-Request": "true"}
            )

    def token(self, page) -> str:
        found = re.search(r'name="token" value="([^"]+)"', page.content.decode())
        assert found, "the preview carries no token"
        return found.group(1)


class LookupTest(AddSourceTestCase):
    def test_a_feed_link_shows_its_preview_with_the_items(self):
        page = self.look_up(FEED, {FEED: podcast()})
        self.assertContains(page, "Small Hours")
        self.assertContains(page, "1 item")
        self.assertContains(page, 'name="token"')

    def test_a_page_with_several_feeds_lists_each(self):
        routes = {SITE: linking(FEED, OTHER), FEED: podcast(), OTHER: podcast("Late Hours")}
        page = self.look_up(SITE, routes)
        self.assertContains(page, "Small Hours")
        self.assertContains(page, "Late Hours")
        self.assertEqual(page.content.decode().count('name="token"'), 2)
        for number in (1, 2):
            self.assertContains(page, f'commandfor="subscribe-{number}"', count=2)
            self.assertContains(page, f'<dialog id="subscribe-{number}"')

    def test_a_link_without_a_feed_names_why(self):
        page = self.look_up(SITE, {SITE: page_without_feeds()})
        self.assertContains(page, "No podcast or YouTube feed found")

    def test_an_unsafe_address_is_refused(self):
        # The connection refuses private addresses; normalize() refuses other ports at once.
        page = self.look_up("http://example.org:8080/feed.xml", {})
        self.assertContains(page, "public http or https URL")

    def test_a_search_term_waits_for_the_search(self):
        page = self.look_up("small hours", {})
        self.assertContains(page, "Paste a link")

    def test_a_subscribed_feed_links_to_its_place(self):
        feed = baker.make(Feed, url=FEED, title="Small Hours")
        baker.make(Subscription, user=self.alice, feed=feed)
        page = self.look_up(FEED, {FEED: podcast()})
        self.assertContains(page, "Already subscribed")
        self.assertContains(page, f'href="/feeds/{feed.pk}-small-hours/"')
        self.assertNotContains(page, 'name="token"')

    def test_a_link_in_the_address_is_looked_up_at_once(self):
        with serve({FEED: podcast()}):
            page = self.client.get(ADD, {"url": FEED})
        self.assertContains(page, f'value="{FEED}"')
        self.assertContains(page, "Small Hours")

    def test_the_sidebar_and_the_menu_lead_here(self):
        content = self.client.get("/inbox/").content.decode()
        for link in ("sidebar-add", "menu-add"):
            self.assertRegex(content, rf'id="{link}"\s+href="{ADD}"')

    def test_signing_in_is_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(ADD).status_code, 302)


class SubscribeTest(AddSourceTestCase):
    def subscribe(self, token: str, **fields):
        data = {"action": "subscribe", "token": token, "existing": "all", "delivery": "queue"}
        with serve({FEED: podcast()}):
            return self.client.post(ADD, data | fields, headers={"HX-Request": "true"})

    def test_subscribing_takes_the_choices_and_opens_the_source(self):
        page = self.subscribe(self.token(self.look_up(FEED, {FEED: podcast()})))
        subscription = Subscription.objects.get(user=self.alice)
        self.assertEqual(subscription.delivery, "queue")
        self.assertEqual(Entry.objects.filter(feed=subscription.feed).count(), 1)
        location = json.loads(page["HX-Location"])["path"]
        self.assertEqual(location, f"/feeds/{subscription.feed.pk}-small-hours/")

    def test_a_forged_token_subscribes_nothing(self):
        forged = signing.dumps({"url": FEED, "aliases": []}, salt="other")
        page = self.subscribe(forged)
        self.assertEqual(page.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_an_expired_preview_asks_for_a_new_lookup(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        with mock.patch.object(sources, "TOKEN_SECONDS", -1):
            page = self.subscribe(token)
        self.assertContains(page, "Look the link up again", status_code=400)
        self.assertFalse(Subscription.objects.exists())

    def test_an_invalid_choice_subscribes_nothing(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        self.assertEqual(self.subscribe(token, delivery="elsewhere").status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_a_platform_switched_off_says_so(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        page = self.subscribe(token)
        self.assertContains(page, "switched off")
        self.assertFalse(Subscription.objects.exists())


def page_without_feeds() -> str:
    return page("<title>Nothing here</title>")
