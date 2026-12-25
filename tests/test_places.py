# SPDX-License-Identifier: AGPL-3.0-or-later
import re

from django.test import TestCase
from model_bakery import baker

from sikio.models import Entry, Feed, PlaybackState, Subscription, SubscriptionsShown, Tag, User
from tests.utils import give_states

PLACES = "/library/"


class PlacesTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, subscriptions_shown=SubscriptionsShown.ALL)
        self.small = baker.make(Feed, title="Small Hours", url="https://example.org/small.xml")
        self.late = baker.make(Feed, title="Late Hours", url="https://example.org/late.xml")
        subscription = baker.make(Subscription, user=self.alice, feed=self.small)
        baker.make(Subscription, user=self.alice, feed=self.late)
        self.tag = baker.make(Tag, user=self.alice, name="Talk")
        subscription.tags.add(self.tag)
        baker.make(Entry, feed=self.small, _quantity=2)
        give_states()
        self.client.force_login(self.alice)

    def page(self) -> str:
        content = self.client.get(PLACES).content.decode()
        return content[content.index('id="places"') :]

    def test_the_page_shows_the_lists_tags_and_subscriptions_of_the_sidebar(self):
        page = self.page()

        for path in ("/history/", "/favourites/", "/all/"):
            self.assertIn(f'href="{path}"', page)

        self.assertIn(f'href="/tags/{self.tag.pk}-talk/"', page)
        self.assertIn(f'href="/feeds/{self.small.pk}-small-hours/"', page)
        self.assertIn('href="/subscriptions/"', page)
        self.assertIn('href="/add/"', page)
        # The header leaves the sidebar out, so its ids stay unique.
        self.assertEqual(self.client.get(PLACES).content.decode().count('id="sidebar"'), 1)

    def test_a_place_shows_its_count_and_none_at_zero(self):
        page = self.page()
        small = rf'id="source-{self.small.pk}-count"[^>]*>2<'
        self.assertRegex(page, re.compile(small, re.S))
        self.assertRegex(page, rf'id="source-{self.late.pk}-count"[^>]*hidden')

    def test_the_switch_lists_only_subscriptions_with_new_items(self):
        PlaybackState.objects.filter(user=self.alice).update(status="heard")
        User.objects.filter(pk=self.alice.pk).update(subscriptions_shown=SubscriptionsShown.NEW)
        page = self.page()
        self.assertNotIn(f'id="source-{self.small.pk}"', page)
        self.assertIn("No subscription has new items.", page)

    def test_without_tags_the_tag_group_is_missing(self):
        Tag.objects.all().delete()
        self.assertNotIn('id="tags-heading"', self.page())

    def test_a_list_leads_back_here_and_the_page_itself_has_no_way_back(self):
        self.assertRegex(
            self.client.get("/inbox/").content.decode(), r'id="list-back"\s+href="/library/"'
        )

        content = self.client.get(PLACES).content.decode()
        self.assertNotIn('id="list-back"', content)
        self.assertNotIn('id="page-back"', content)

    def test_the_page_searches_every_item_and_offers_the_account_pages(self):
        page = self.page()
        self.assertRegex(page, r'id="home-search"[^>]*action="/all/"')
        self.assertIn('href="/account/settings/"', page)
        self.assertNotIn('id="home-admin"', page)

    def test_the_page_loads_again_after_a_change_elsewhere(self):
        self.assertContains(self.client.get(PLACES), "data-live-reload")
