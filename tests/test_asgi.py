# SPDX-License-Identifier: AGPL-3.0-or-later
from django.conf import settings
from django.core.management import get_commands
from django.test import AsyncClient, SimpleTestCase, TestCase, override_settings

from tests.utils import PACKAGE


@override_settings(ROOT_URLCONF="tests.urls")
class AsgiTest(TestCase):
    async def test_a_page_renders_through_the_asgi_handler(self):
        # AsyncClient sends the request through Django's ASGIHandler and the full middleware stack.
        response = await AsyncClient().get("/login/")
        self.assertEqual(response.status_code, 200)


class DevServerTest(SimpleTestCase):
    def test_runserver_serves_the_asgi_application_through_daphne(self):
        # Django's own runserver is WSGI, where a server-sent event stream cannot run.
        self.assertEqual(get_commands()["runserver"], "daphne")
        self.assertEqual(settings.ASGI_APPLICATION, f"{PACKAGE}.asgi.application")
