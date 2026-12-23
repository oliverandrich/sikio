# SPDX-License-Identifier: AGPL-3.0-or-later
import gzip
import importlib
import json
import os
import re
import sys
import tempfile
import time
from importlib import import_module
from pathlib import Path
from unittest import mock

from asgiref.testing import ApplicationCommunicator
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, override_settings
from servestatic import ServeStaticASGI

from tests.utils import PACKAGE, evaluate_settings

file_serving = import_module(f"{PACKAGE}.file_serving")


class Django:
    """Stands in for Django: every request servestatic passes on gets a 418.

    A class, not a function: a function stored on a test class would become a bound method.
    """

    async def __call__(self, scope, receive, send):
        await send({"type": "http.response.start", "status": 418, "headers": []})
        await send({"type": "http.response.body", "body": b""})


django = Django()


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
        cls.application = file_serving.wrap(django)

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

    async def test_unknown_file_reaches_django(self):
        response = await request(self.application, "/static/missing.js")
        self.assertEqual(response["status"], 418)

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
        # storage.py rewrites import statements in *.mjs, which Django leaves alone.
        # The admin's sign-in loads ithibati's modules one by one.
        module = next((self.static_root / "ithibati").glob("ithibati.????????????.mjs"))
        self.assertRegex(module.read_text(), r'from "\./codes\.[0-9a-f]{12}\.mjs"')
        # The compressed copies hold the rewritten module, not the source.
        compressed = gzip.decompress(module.with_name(f"{module.name}.gz").read_bytes()).decode()
        self.assertEqual(compressed, module.read_text())
        for module in self.static_root.rglob("*.mjs"):
            for name in re.findall(r'from "(\.{1,2}/[^"]+)"', module.read_text()):
                self.assertTrue((module.parent / name).is_file(), f"{module.name}: {name}")


class BundleTest(SimpleTestCase):
    """The bundle of a small entry script with one module."""

    def setUp(self):
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.static_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.source / "js").mkdir()
        self.entry = self.source / "js/app.js"
        self.entry.write_text('import { part } from "./part.mjs";\npart();\n')
        self.write_part("first")
        self.enterContext(
            override_settings(
                DEBUG=False,
                STATIC_ROOT=self.static_root,
                STATICFILES_DIRS=[self.source, self.package],
                # Without the apps' files, which this test does not need.
                STATICFILES_FINDERS=["django.contrib.staticfiles.finders.FileSystemFinder"],
                STORAGES=evaluate_settings()["STORAGES"],
            )
        )

    def write_part(self, text: str) -> None:
        (self.source / "js/part.mjs").write_text(f'export const part = () => alert("{text}");\n')

    def collect(self, **options) -> str:
        """Collects the static files and returns the bundle the manifest names."""
        call_command("collectstatic", interactive=False, verbosity=0, **options)
        manifest = json.loads((self.static_root / "staticfiles.json").read_text())
        return (self.static_root / manifest["paths"]["js/app.js"]).read_text()

    def test_a_run_after_a_failed_one_bundles_the_current_modules(self):
        # Django copies a file again only if its source is newer than the collected copy.
        broken = self.source / "broken.css"
        broken.write_text("a { background: url(missing.png) }")
        with self.assertRaises(CommandError):
            self.collect()
        broken.unlink()
        (self.static_root / "broken.css").unlink()
        self.write_part("second")
        # Django compares whole seconds.
        later = time.time() + 10
        os.utime(self.source / "js/part.mjs", (later, later))
        self.assertIn("second", self.collect())

    def test_the_storage_loads_without_esbuild(self):
        # The production image holds the collected files, but not the binary.
        storage = import_module(f"{PACKAGE}.storage")
        with mock.patch.dict(sys.modules, {"esbuild_bin": None}):
            importlib.reload(storage)

    def test_linked_files_are_bundled_and_their_sources_stay(self):
        # A package's modules lie beside the entry in STATIC_ROOT only, as ithibati's do.
        (self.package / "package").mkdir()
        (self.package / "package/other.mjs").write_text('alert("other");\n')
        source = f'import "../package/other.mjs";\n{self.entry.read_text()}'
        self.entry.write_text(source)
        script = self.collect(link=True)
        self.assertIn("first", script)
        self.assertIn("other", script)
        self.assertEqual(self.entry.read_text(), source)


class MediaTest(SimpleTestCase):
    def setUp(self):
        self.media_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        static_root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            override_settings(DEBUG=False, MEDIA_ROOT=self.media_root, STATIC_ROOT=static_root)
        )
        (self.media_root / "photo.jpg").write_bytes(b"jpeg")

    async def test_upload_after_the_start_is_served(self):
        application = file_serving.wrap(django)
        (self.media_root / "upload.jpg").write_bytes(b"jpeg")
        response = await request(application, "/media/upload.jpg")
        self.assertEqual(response["status"], 200)
        self.assertIn("etag", response["headers"])
        # Media names carry no hash, so a browser revalidates instead of caching blindly.
        self.assertNotIn("cache-control", response["headers"])

    async def test_a_name_like_a_hashed_one_gets_no_long_cache(self):
        # A replaced upload keeps its name, so no media file is immutable.
        (self.media_root / "report.0123456789ab.pdf").write_bytes(b"pdf")
        response = await request(file_serving.wrap(django), "/media/report.0123456789ab.pdf")
        self.assertEqual(response["status"], 200)
        self.assertNotIn("cache-control", response["headers"])

    async def test_media_runs_no_script(self):
        # Media skips Django's middleware, so its CSP does not apply; an SVG could carry script.
        response = await request(file_serving.wrap(django), "/media/photo.jpg")
        self.assertEqual(response["headers"]["x-content-type-options"], "nosniff")
        self.assertEqual(
            response["headers"]["content-security-policy"], "default-src 'none'; sandbox"
        )

    async def test_matching_etag_gets_304(self):
        application = file_serving.wrap(django)
        etag = (await request(application, "/media/photo.jpg"))["headers"]["etag"]
        response = await request(application, "/media/photo.jpg", headers=[("if-none-match", etag)])
        self.assertEqual(response["status"], 304)

    async def test_other_sites_cannot_read_media(self):
        response = await request(file_serving.wrap(django), "/media/photo.jpg")
        self.assertNotIn("access-control-allow-origin", response["headers"])

    async def test_no_file_outside_media_root(self):
        secret = self.media_root.parent / f"{self.media_root.name}-secret.txt"
        secret.write_text("secret")
        self.addCleanup(secret.unlink)
        path = f"/media/../{secret.name}"
        response = await request(file_serving.wrap(django), path)
        self.assertEqual(response["status"], 418)

    async def test_media_on_another_host_is_not_served(self):
        with override_settings(MEDIA_URL="https://media.example.com/"):
            application = file_serving.wrap(django)
        response = await request(application, "/media/photo.jpg")
        self.assertEqual(response["status"], 418)


class WrapTest(SimpleTestCase):
    @override_settings(DEBUG=True)
    def test_debug_leaves_files_to_django(self):
        # In DEBUG, Django serves the app directories and MEDIA_ROOT through urls.py.
        self.assertIs(file_serving.wrap(django), django)

    def test_asgi_application_serves_files_outside_debug(self):
        static_root = self.enterContext(tempfile.TemporaryDirectory())
        with override_settings(DEBUG=False, STATIC_ROOT=static_root):
            # reload: another test may have imported the module under other settings.
            asgi = importlib.reload(import_module(f"{PACKAGE}.asgi"))
        self.assertIsInstance(asgi.application, ServeStaticASGI)
