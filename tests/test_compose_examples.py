# SPDX-License-Identifier: AGPL-3.0-or-later
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)


class ComposeExamplesTest(SimpleTestCase):
    def test_every_example_runs_the_latest_released_version(self):
        changelog = (ROOT / "CHANGELOG.md").read_text()
        released = re.search(r"^## \[(\d+\.\d+)\.\d+\]", changelog, re.MULTILINE)
        assert released
        examples = sorted((ROOT / "docs").glob("compose*.yaml"))

        self.assertTrue(examples)
        for example in examples:
            with self.subTest(example.name):
                tags = re.findall(r"image: ghcr\.io/oliverandrich/sikio:(\S+)", example.read_text())
                self.assertEqual(tags, [released[1]])
