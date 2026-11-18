# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import timedelta
from unittest import mock
from urllib.parse import unquote

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from model_bakery import baker

from ithibati import confirmation
from ithibati.admin import AdminSite

User = get_user_model()


class AdminSiteTest(TestCase):
    def landing(self, path, status=302):
        """Where the browser ends up: the admin sends refusals through its login URL first."""
        response = self.client.get(path, follow=True)
        chain = [unquote(url) for url, _status in response.redirect_chain]
        return chain[-1] if chain else response.status_code

    def confirmed(self):
        session = self.client.session
        session[confirmation.KEY] = {"user": self.user.pk, "at": timezone.now().timestamp()}
        session.save()

    def test_it_is_the_default_admin_site(self):
        self.assertIsInstance(admin.site, AdminSite)

    def test_without_an_account_it_asks_for_a_passkey(self):
        self.assertEqual(self.landing("/admin/"), "/login/?next=/admin/")

    def test_the_password_login_is_gone(self):
        self.assertEqual(
            self.landing("/admin/login/?next=/admin/sikio/feed/"), "/login/?next=/admin/sikio/feed/"
        )

    def test_a_member_is_refused(self):
        self.user = baker.make(User)
        self.client.force_login(self.user)
        response = self.client.get("/admin/", follow=True)
        self.assertEqual(response.status_code, 403)

    def test_an_administrator_confirms_first(self):
        self.user = baker.make(User, is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.assertEqual(
            self.landing("/admin/sikio/feed/"), "/account/confirm/?next=/admin/sikio/feed/"
        )

    def test_a_confirmed_administrator_enters(self):
        self.user = baker.make(User, is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.confirmed()
        self.assertEqual(self.client.get("/admin/").status_code, 200)


class SlidingConfirmationTest(TestCase):
    def setUp(self):
        self.user = baker.make(User, is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        session = self.client.session
        session[confirmation.KEY] = {"user": self.user.pk, "at": timezone.now().timestamp()}
        session.save()

    def get_at(self, minutes):
        later = timezone.now() + timedelta(minutes=minutes)
        with mock.patch("ithibati.confirmation.timezone.now", return_value=later):
            return self.client.get("/admin/")

    def test_each_admin_request_renews_the_confirmation(self):
        self.assertEqual(self.get_at(4).status_code, 200)
        # Eight minutes after confirming, but only four after the last request.
        self.assertEqual(self.get_at(8).status_code, 200)

    def test_five_idle_minutes_end_it(self):
        self.assertEqual(self.get_at(4).status_code, 200)
        self.assertEqual(self.get_at(9.1).status_code, 302)
