# SPDX-License-Identifier: AGPL-3.0-or-later
"""The German catalogues hold every text of the code, each translated and none fuzzy."""

import contextlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase

CATALOGUE = Path("locale/de/LC_MESSAGES/django.po")


class CatalogueTest(SimpleTestCase):
    def test_every_text_of_the_code_is_translated(self):
        catalogues = sorted(Path(settings.BASE_DIR).glob(f"*/{CATALOGUE}"))
        self.assertTrue(catalogues, "no German catalogue")
        for stored in catalogues:
            app = stored.parents[len(CATALOGUE.parents) - 1]
            # makemessages runs in a copy, since it rewrites the catalogue's header every time.
            with self.subTest(app=app.name), tempfile.TemporaryDirectory() as scratch:
                copy = Path(scratch) / app.name
                shutil.copytree(app, copy)
                with contextlib.chdir(copy):
                    call_command("makemessages", locale=["de"], no_obsolete=True, verbosity=0)
                # msgcmp counts a text missing from the stored catalogue, an empty translation
                # and a fuzzy one as failures.
                result = subprocess.run(
                    ["msgcmp", stored, copy / CATALOGUE],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, f"run `mise run messages`:\n{result.stderr}")
