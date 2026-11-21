# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from ithibati import conf


class ConfTest(SimpleTestCase):
    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example"})
    def test_defaults(self):
        self.assertEqual(conf.invitation_lifetime(), timedelta(days=7))
        self.assertEqual(conf.invitations_per_day(), 20)
        self.assertEqual(conf.confirmation_window(), timedelta(minutes=5))
        self.assertEqual(conf.recovery_code_count(), 12)

    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example", "INVITATIONS_PER_DAY": 3})
    def test_a_project_overrides_a_default(self):
        self.assertEqual(conf.invitations_per_day(), 3)

    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example:8443", "RP_NAME": "Sikio"})
    def test_the_relying_party_is_the_origin_s_host(self):
        self.assertEqual(conf.origin(), "https://sikio.example:8443")
        self.assertEqual(conf.rp_id(), "sikio.example")
        self.assertEqual(conf.rp_name(), "Sikio")

    @override_settings(ITHIBATI={})
    def test_an_origin_is_required(self):
        with self.assertRaises(ImproperlyConfigured):
            conf.origin()

    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example", "PASSKEYS": True})
    def test_an_unknown_key_is_refused(self):
        # A typo would otherwise fall back to the default without notice.
        with self.assertRaises(ImproperlyConfigured):
            conf.invitations_per_day()


class IdentifierTest(SimpleTestCase):
    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example"})
    def test_accounts_are_named_by_default(self):
        self.assertEqual(conf.identifier(), "username")

    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example", "IDENTIFIER": "email"})
    def test_a_project_addresses_its_accounts(self):
        self.assertEqual(conf.identifier(), "email")

    @override_settings(ITHIBATI={"ORIGIN": "https://sikio.example", "IDENTIFIER": "mail"})
    def test_another_identifier_is_refused(self):
        with self.assertRaises(ImproperlyConfigured):
            conf.identifier()
