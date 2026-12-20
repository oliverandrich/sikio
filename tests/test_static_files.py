# SPDX-License-Identifier: AGPL-3.0-or-later
from collections.abc import AsyncIterable

from django.http import StreamingHttpResponse
from django.test import AsyncClient, TestCase, override_settings


class DebugStaticFilesTest(TestCase):
    @override_settings(DEBUG=True)
    async def test_debug_serves_app_static_files_without_collectstatic(self):
        # Outside DEBUG, file_serving.py serves STATIC_ROOT. In DEBUG, Django serves the app
        # directories.
        response = await AsyncClient().get("/static/vendor/htmx/htmx.min.js")
        assert isinstance(response, StreamingHttpResponse)
        content = response.streaming_content
        # Django's ASGI handler warns about every response that streams a synchronous iterator.
        assert isinstance(content, AsyncIterable)
        body = b"".join([chunk async for chunk in content])
        self.assertIn(b"htmx", body)

    @override_settings(DEBUG=True)
    async def test_debug_static_files_revalidate(self):
        # Last-Modified alone lets a browser reuse an old tailwind.css after a rebuild.
        response = await AsyncClient().get("/static/vendor/htmx/htmx.min.js")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")

    def test_outside_debug_django_serves_no_static_files(self):
        self.assertEqual(self.client.get("/static/vendor/htmx/htmx.min.js").status_code, 404)
