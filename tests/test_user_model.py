# SPDX-License-Identifier: AGPL-3.0-or-later
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import SimpleTestCase, TestCase
from model_bakery import baker

from sikio.models import User
from tests.utils import addressed


class UserModelTest(SimpleTestCase):
    def test_user_model_is_the_project_model(self):
        # A later switch of AUTH_USER_MODEL breaks the migration history.
        user_model = get_user_model()
        self.assertEqual(user_model._meta.label, "sikio.User")
        self.assertTrue(issubclass(user_model, AbstractUser))

    def test_user_model_is_in_the_admin(self):
        self.assertTrue(admin.site.is_registered(get_user_model()))


class UsernameTest(TestCase):
    def test_input_is_trimmed_and_lower_case(self):
        self.assertEqual(User.normalize_username("  Ada_1 "), "ada_1")

    def test_letters_digits_and_underscore_up_to_thirty(self):
        for username in ("ada", "ada_lovelace", "a" * 30, "user_42"):
            with self.subTest(username=username):
                User(username=username).clean_fields(exclude=["password"])
        # An empty username passes: addressed accounts have none; ithibati's forms require one.
        for username in ("Ada", "ada lovelace", "a" * 31, "ada.l", "ädä"):
            with self.subTest(username=username), self.assertRaises(ValidationError):
                User(username=username).clean_fields(exclude=["password"])

    def test_an_account_needs_the_identifier_the_mode_names(self):
        # The admin's forms run clean(); an account without one stops the next migrate (E002).
        with self.assertRaises(ValidationError):
            User(username=None, email="ada@example.org").full_clean(exclude=["password"])
        with addressed(), self.assertRaises(ValidationError):
            User(username="ada").full_clean(exclude=["password"])

    def test_saving_normalises_the_username(self):
        # Accounts also come from the admin, the shell and management commands.
        self.assertEqual(User.objects.create(username=" Ada ").username, "ada")

    def test_the_database_refuses_upper_case(self):
        user = baker.make(User, username="ada")
        with self.assertRaises(IntegrityError):
            User.objects.filter(pk=user.pk).update(username="Ada")
