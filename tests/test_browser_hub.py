# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta

from django.test import tag
from django.utils import timezone
from model_bakery import baker
from playwright.sync_api import expect

from sikio.models import HubSubscription, User
from tests.browser import BrowserTestCase
from tests.test_hub import channel, followed


@tag("browser")
class HubStateBrowserTest(BrowserTestCase):
    def test_a_channel_announced_by_its_hub_says_live(self):
        alice = baker.make(User, username="alice")
        feed = followed(channel(title="Live channel"), user=alice)
        now = timezone.now()
        baker.make(
            HubSubscription,
            feed=feed,
            state="active",
            lease_expires_at=now + timedelta(days=1),
            renew_at=now,
        )

        self.sign_in(alice)
        self.page.goto(self.url("/subscriptions/"))
        state = self.page.locator("[data-hub]")

        expect(state).to_have_text("Live")
        self.assertIn("once a day", state.get_attribute("title") or "")
        self.assertTrue(state.is_visible())
