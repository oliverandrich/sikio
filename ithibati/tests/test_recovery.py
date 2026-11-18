# SPDX-License-Identifier: AGPL-3.0-or-later
import threading
from unittest import mock

from django.contrib.auth import SESSION_KEY, get_user_model
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from model_bakery import baker

from ithibati.models import RecoveryCode, digest


class RecoveryTest(TestCase):
    def setUp(self):
        self.user = baker.make(get_user_model())
        self.codes = RecoveryCode.replace_for(self.user)

    def recover(self, code, **extra):
        return self.client.post(reverse("ithibati:recover"), {"code": code, **extra})

    def test_the_login_page_links_to_recovery(self):
        self.assertContains(self.client.get(reverse("ithibati:login")), reverse("ithibati:recover"))

    def test_a_code_signs_in_once(self):
        response = self.recover(self.codes[0])
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        self.client.logout()
        response = self.recover(self.codes[0])
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_spaces_hyphens_and_case_do_not_matter(self):
        code = self.codes[0]
        typed = f" {code[:4].upper()}-{code[4:8]} {code[8:]} "
        self.assertEqual(self.recover(typed).status_code, 302)

    def test_an_unknown_code_is_refused(self):
        response = self.recover("not-a-code")
        self.assertContains(response, "not valid")
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_an_inactive_account_is_refused(self):
        self.user.is_active = False
        self.user.save()
        self.assertEqual(self.recover(self.codes[0]).status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertFalse(RecoveryCode.objects.filter(used_at__isnull=False).exists())

    def test_the_last_code_brings_a_new_set_shown_once(self):
        for code in self.codes[:-1]:
            self.recover(code)
            self.client.logout()
        response = self.recover(self.codes[-1])
        self.assertEqual(response.status_code, 200)
        fresh = response.context["recovery_codes"]
        self.assertEqual(len(fresh), 12)
        for code in fresh:
            self.assertContains(response, code)
        stored = set(
            RecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True)
        )
        self.assertEqual(stored, {digest(code) for code in fresh})
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))

    def test_the_next_page_is_followed_on_this_site_only(self):
        response = self.recover(self.codes[0], next="/queue")
        self.assertRedirects(response, "/queue", fetch_redirect_response=False)
        self.client.logout()
        response = self.recover(self.codes[1], next="https://evil.example/")
        self.assertRedirects(response, "/", fetch_redirect_response=False)


class ConcurrentRecoveryTest(TransactionTestCase):
    def test_two_requests_with_one_code_sign_in_once(self):
        user = baker.make(get_user_model())
        code = RecoveryCode.replace_for(user)[0]
        both_found_it = threading.Barrier(2, timeout=10)
        real_atomic = transaction.atomic

        def atomic_after_both_lookups(*args, **kwargs):
            # Both requests have found the unspent code before either spends it.
            both_found_it.wait()
            return real_atomic(*args, **kwargs)

        results = []

        def redeem():
            try:
                results.append(RecoveryCode.redeem(code)[0])
            finally:
                connection.close()

        with mock.patch("ithibati.models.transaction.atomic", atomic_after_both_lookups):
            threads = [threading.Thread(target=redeem) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(sorted(result is None for result in results), [False, True])
