# SPDX-License-Identifier: AGPL-3.0-or-later
from test_plus.test import TestCase


class SmokeTest(TestCase):
    def test_login_renders(self):
        self.get_check_200("ithibati:login")
