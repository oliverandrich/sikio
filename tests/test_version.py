# SPDX-License-Identifier: AGPL-3.0-or-later
from importlib import metadata

from django.test import SimpleTestCase

import sikio


class VersionTest(SimpleTestCase):
    def test_the_package_reports_the_installed_version(self):
        # hatch-vcs writes the version from the git tag into the package metadata.
        self.assertEqual(sikio.__version__, metadata.version("sikio"))
