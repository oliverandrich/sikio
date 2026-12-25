# SPDX-License-Identifier: AGPL-3.0-or-later
from asgiref.sync import sync_to_async
from django.db import connection
from django.http import StreamingHttpResponse
from django.test import AsyncClient, TransactionTestCase, override_settings
from model_bakery import baker

from sikio.models import User


@override_settings(DEBUG=True)
class ReloadStreamTest(TransactionTestCase):
    """The stream of django-browser-reload, which every page opens in DEBUG."""

    def setUp(self):
        self.user = baker.make(User)

    async def test_an_open_stream_holds_no_database_connection(self):
        # The middleware reads the account, and a stream ends only with its page. The pool would
        # run empty after ten open pages.
        client = AsyncClient()
        await client.aforce_login(self.user)
        response = await client.get("/__reload__/events/", headers={"accept": "text/event-stream"})
        assert isinstance(response, StreamingHttpResponse)

        self.assertEqual(response.headers["Content-Type"], "text/event-stream")
        self.assertIsNone(await sync_to_async(lambda: connection.connection)())
