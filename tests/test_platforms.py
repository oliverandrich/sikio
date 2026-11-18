# SPDX-License-Identifier: AGPL-3.0-or-later
from django.db import IntegrityError
from django.test import TestCase

from sikio.models import Platforms


class PlatformsTest(TestCase):
    def test_every_platform_is_on_until_an_administrator_switches_it_off(self):
        platforms = Platforms.load()
        self.assertEqual(
            (platforms.podcast, platforms.youtube, platforms.peertube, platforms.mediathek),
            (True, True, True, True),
        )

    def test_load_returns_the_one_row(self):
        first = Platforms.load()
        first.peertube = False
        first.save()
        self.assertEqual(Platforms.load().pk, first.pk)
        self.assertFalse(Platforms.load().peertube)
        self.assertEqual(Platforms.objects.count(), 1)

    def test_a_second_row_is_refused(self):
        Platforms.load()
        with self.assertRaises(IntegrityError):
            Platforms.objects.create(pk=2)
