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

    def test_modules_import_hashed_names_in_every_copy(self):
        # storage.py rewrites import statements in *.mjs, which Django leaves alone.
        js = self.static_root / "js"
        app = next(js.glob("app.*.js")).read_text()
        self.assertRegex(app, r'from "\./behaviors\.[0-9a-f]{12}\.mjs"')
        player = next(js.glob("player.????????????.mjs"))
        self.assertRegex(player.read_text(), r'from "\./audio_cue\.[0-9a-f]{12}\.mjs"')
        # The compressed copies hold the rewritten module, not the source.
        compressed = gzip.decompress((js / f"{player.name}.gz").read_bytes()).decode()
        self.assertEqual(compressed, player.read_text())
        for module in self.static_root.rglob("*.mjs"):
            for name in re.findall(r'from "(\.{1,2}/[^"]+)"', module.read_text()):
                self.assertTrue((module.parent / name).is_file(), f"{module.name}: {name}")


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
