# SPDX-License-Identifier: AGPL-3.0-or-later
import gzip
import importlib
import json
import re
import tempfile
from importlib import import_module
from pathlib import Path

from asgiref.testing import ApplicationCommunicator
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from tests.utils import PACKAGE, evaluate_settings


def load_application():
    """The application of asgi.py under the current settings."""
    # reload: another test may have imported the module under other settings.
    return importlib.reload(import_module(f"{PACKAGE}.asgi")).application


async def request(application, path: str, headers=(), extensions=None) -> dict:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(name.encode(), value.encode()) for name, value in headers],
        "extensions": extensions or {},
    }
    communicator = ApplicationCommunicator(application, scope)
    await communicator.send_input({"type": "http.request", "body": b""})
    start = await communicator.receive_output()
    body = await communicator.receive_output()
    await communicator.wait()
    return {
        "status": start["status"],
        "headers": {name.decode(): value.decode() for name, value in start["headers"]},
        "body": body,
    }


class StaticFilesTest(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.static_root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        # The project's storage. The test runner replaces it with one that needs no manifest.
        storages = evaluate_settings()["STORAGES"]
        cls.enterClassContext(
            override_settings(DEBUG=False, STATIC_ROOT=cls.static_root, STORAGES=storages)
        )
        call_command("collectstatic", interactive=False, verbosity=0)
        manifest = json.loads((cls.static_root / "staticfiles.json").read_text())
        cls.htmx = "/static/" + manifest["paths"]["vendor/htmx/htmx.min.js"]
        cls.application = load_application()

    async def test_hashed_file_is_immutable(self):
        response = await request(self.application, self.htmx)
        self.assertEqual(response["status"], 200)
        self.assertIn("immutable", response["headers"]["cache-control"])

    async def test_browser_gets_brotli(self):
        response = await request(
            self.application, self.htmx, headers=[("accept-encoding", "gzip, deflate, br, zstd")]
        )
        self.assertEqual(response["headers"]["content-encoding"], "br")
        self.assertEqual(response["headers"]["vary"], "Accept-Encoding")

    async def test_server_sends_the_file_when_it_offers_pathsend(self):
        # granian offers pathsend, so no worker thread reads the file.
        response = await request(
            self.application, self.htmx, extensions={"http.response.pathsend": {}}
        )
        self.assertEqual(response["body"]["type"], "http.response.pathsend")

    def test_collectstatic_keeps_only_hashed_files_and_their_compressed_copies(self):
        names = sorted(path.name for path in (self.static_root / "vendor/htmx").glob("htmx.min*"))
        self.assertEqual(len(names), 4, names)
        self.assertRegex(names[0], r"^htmx\.min\.[0-9a-f]{12}\.js$")
        self.assertEqual(names[1:], [names[0] + suffix for suffix in (".br", ".gz", ".zstd")])

    def test_the_app_is_one_file_that_imports_no_module(self):
        # A page needs one request for its script instead of one per module.
        app = next((self.static_root / "js").glob("app.????????????.js"))
        script = app.read_text()
        self.assertNotRegex(script, r"""(from|import)\s*\(?\s*["']""")
        # The code of a module it imports, of one that module imports and of ithibati.
        for text in ("X-Playing-Entry", "topTitle", "publicKey"):
            self.assertIn(text, script)
        # Minifying drops the comments, and with them the license lines of the modules.
        self.assertTrue(script.startswith("// SPDX-License-Identifier: AGPL-3.0-or-later\n"))
        compressed = gzip.decompress(app.with_name(f"{app.name}.gz").read_bytes()).decode()
        self.assertEqual(compressed, script)

    def test_modules_import_hashed_names_in_every_copy(self):
        # The storage rewrites import statements in *.mjs, which Django leaves alone.
        # The admin's sign-in loads ithibati's modules one by one.
        module = next((self.static_root / "ithibati").glob("ithibati.????????????.mjs"))
        self.assertRegex(module.read_text(), r'from "\./codes\.[0-9a-f]{12}\.mjs"')
        # The compressed copies hold the rewritten module, not the source.
        compressed = gzip.decompress(module.with_name(f"{module.name}.gz").read_bytes()).decode()
        self.assertEqual(compressed, module.read_text())
        for module in self.static_root.rglob("*.mjs"):
            for name in re.findall(r'from "(\.{1,2}/[^"]+)"', module.read_text()):
                self.assertTrue((module.parent / name).is_file(), f"{module.name}: {name}")


class MediaTest(SimpleTestCase):
    async def test_media_is_served_and_runs_no_script(self):
        media_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        static_root = self.enterContext(tempfile.TemporaryDirectory())
        (media_root / "photo.svg").write_bytes(b"<svg/>")
        with override_settings(DEBUG=False, MEDIA_ROOT=media_root, STATIC_ROOT=static_root):
            response = await request(load_application(), "/media/photo.svg")
        self.assertEqual(response["status"], 200)
        # Media skips Django's middleware, so its CSP does not apply; an SVG could carry script.
        self.assertEqual(
            response["headers"]["content-security-policy"], "default-src 'none'; sandbox"
        )
        self.assertEqual(response["headers"]["x-content-type-options"], "nosniff")
        # Other sites could otherwise read media through a signed-in user's browser.
        self.assertNotIn("access-control-allow-origin", response["headers"])
