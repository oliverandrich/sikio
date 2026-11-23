# SPDX-License-Identifier: AGPL-3.0-or-later
import re
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from tests.utils import PACKAGE, evaluate_settings

STORAGE = f"{PACKAGE}.storage.HashedStaticFilesStorage"


class HashedStaticFilesStorageTest(SimpleTestCase):
    def test_settings_use_it(self):
        storages = evaluate_settings()["STORAGES"]
        self.assertEqual(storages["staticfiles"]["BACKEND"], STORAGE)

    def test_collectstatic_keeps_only_hashed_files(self):
        static_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        storages = {
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {"BACKEND": STORAGE},
        }
        with override_settings(STATIC_ROOT=static_root, STORAGES=storages):
            call_command("collectstatic", interactive=False, verbosity=0)
        htmx = sorted(path.name for path in (static_root / "vendor/htmx").glob("htmx.min*.js"))
        self.assertEqual(len(htmx), 1, htmx)
        self.assertRegex(htmx[0], r"^htmx\.min\.[0-9a-f]{12}\.js$")
        self.assertTrue((static_root / "staticfiles.json").is_file())

        # import in JavaScript modules names the hashed files.
        app = next((static_root / "js").glob("app.*.js")).read_text()
        self.assertRegex(app, r'from "\./behaviors\.[0-9a-f]{12}\.mjs"')

        # Modules import each other too, and the unhashed copies are gone.
        player = next((static_root / "js").glob("player.????????????.mjs")).read_text()
        self.assertRegex(player, r'from "\./audio_cue\.[0-9a-f]{12}\.mjs"')
        for module in static_root.rglob("*.mjs"):
            for name in re.findall(r'from "(\.{1,2}/[^"]+)"', module.read_text()):
                self.assertTrue((module.parent / name).is_file(), f"{module.name}: {name}")
