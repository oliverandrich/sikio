# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.test import SimpleTestCase


class UserModelTest(SimpleTestCase):
    def test_user_model_is_the_project_model(self):
        # A later switch of AUTH_USER_MODEL breaks the migration history.
        user_model = get_user_model()
        self.assertEqual(user_model._meta.label, "sikio.User")
        self.assertTrue(issubclass(user_model, AbstractUser))

    def test_user_model_is_in_the_admin(self):
        self.assertTrue(admin.site.is_registered(get_user_model()))
