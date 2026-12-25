# SPDX-License-Identifier: AGPL-3.0-or-later
import re

from model_bakery import baker
from test_plus.test import TestCase

from sikio.models import User


class AccountMenuTest(TestCase):
    def groups(self, **account) -> list[list[str]]:
        """The menu's entries by id, split at its rules; the sign-out form counts by its URL."""

        self.client.force_login(baker.make(User, username="alice", **account))
        page = self.get("/inbox/").content.decode()
        menu = page.split('id="user-menu"')[1].split("</details>")[0]
        return [
            re.findall(r'(?:id|action)="([^"]+)"', part) for part in re.split(r"<hr[^>]*>", menu)
        ]

    def test_rules_separate_the_account_help_and_signing_out(self):
        self.assertEqual(
            self.groups(),
            [
                ["menu-subscriptions", "menu-settings"],
                ["show-shortcuts", "menu-about"],
                ["/logout/"],
            ],
        )

    def test_the_administration_follows_the_settings(self):
        first = self.groups(is_superuser=True, is_staff=True)[0]
        self.assertEqual(first, ["menu-subscriptions", "menu-settings", "menu-admin"])
