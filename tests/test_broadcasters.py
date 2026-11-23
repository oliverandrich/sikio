# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import SimpleTestCase

from sikio.feeds import broadcasters
from tests.feed_fixtures import MAUS_SERIES, MEDIATHEK_FEED_URL


class SiteTest(SimpleTestCase):
    def test_a_series_names_its_broadcasters_site_by_its_first_channel(self):
        self.assertEqual(broadcasters.site(MAUS_SERIES), "https://www.daserste.de")
        self.assertEqual(broadcasters.site(MEDIATHEK_FEED_URL), "https://www.daserste.de")
        zdf = "https://mediathekviewweb.de/feed?query=%21ZDF+%21ard+%23x"
        self.assertEqual(broadcasters.site(zdf), "https://www.zdf.de")

    def test_an_unknown_channel_or_a_search_without_one_names_none(self):
        for url in (
            "https://mediathekviewweb.de/feed?query=%21arte+%23x",
            "https://mediathekviewweb.de/feed?query=%23Tatort",
            "https://mediathekviewweb.de/feed",
        ):
            with self.subTest(url=url):
                self.assertIsNone(broadcasters.site(url))
