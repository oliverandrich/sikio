# SPDX-License-Identifier: AGPL-3.0-or-later
"""0013 moves an addressed account's address from username to email."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, override_settings

BEFORE = [("sikio", "0012_hub_subscriptions")]


class IdentityMigrationTest(TransactionTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def latest(self):
        executor = MigrationExecutor(connection)
        return executor.loader.graph.leaf_nodes("sikio")

    def tearDown(self):
        self.migrate(self.latest())

    def accounts(self, identity, rows):
        old = self.migrate(BEFORE).get_model("sikio", "User")
        for username, email in rows:
            old.objects.create(username=username, email=email)

        with override_settings(ACCOUNT_IDENTITY=identity):
            new = self.migrate(self.latest()).get_model("sikio", "User")

        return list(new.objects.order_by("pk").values_list("username", "email"))

    def test_addressed_accounts_move_their_address_to_email(self):
        rows = [("ada@example.org", ""), ("grace@example.org", "old@example.org")]
        self.assertEqual(
            self.accounts("email", rows),
            [(None, "ada@example.org"), (None, "grace@example.org")],
        )

    def refused(self, identity, rows, *names):
        with self.assertRaises(ValueError) as raised:
            self.accounts(identity, rows)

        for name in names:
            self.assertIn(name, str(raised.exception))

        # The failed step rolled back to 0012; tearDown migrates forward again.
        self.migrate(BEFORE).get_model("sikio", "User").objects.all().delete()

    def test_a_username_in_address_mode_stops_with_its_name(self):
        self.refused("email", [("ada@example.org", ""), ("grace", "")], "grace")

    def test_an_address_in_username_mode_stops_with_its_name(self):
        self.refused("username", [("ada", ""), ("grace@example.org", "")], "grace@example.org")

    def test_an_address_the_new_constraint_refuses_stops_with_it(self):
        self.refused("username", [("ada", '"ada"@example.org')], '"ada"@example.org')

    def test_an_address_two_accounts_share_stops_with_it(self):
        rows = [("ada", "ops@example.org"), ("grace", "Ops@example.org")]
        self.refused("username", rows, "ops@example.org")

    def test_named_accounts_keep_their_username_and_lose_empty_addresses(self):
        rows = [("ada", ""), ("grace", "Grace@Example.org")]
        self.assertEqual(
            self.accounts("username", rows), [("ada", None), ("grace", "grace@example.org")]
        )
