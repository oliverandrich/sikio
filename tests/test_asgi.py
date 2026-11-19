# SPDX-License-Identifier: AGPL-3.0-or-later
from django.test import AsyncClient, TestCase


class AsgiTest(TestCase):
    async def test_a_page_renders_through_the_asgi_handler(self):
        # AsyncClient sends the request through Django's ASGIHandler and the full middleware stack.
        response = await AsyncClient().get("/login/")
        self.assertEqual(response.status_code, 200)
