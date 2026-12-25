# SPDX-License-Identifier: AGPL-3.0-or-later
from django.urls import reverse
from django_pg_sse.messages import Owner
from django_pg_sse.models import StreamEvent
from model_bakery import baker

from django.test import TestCase
from sikio.models import User


class SignOutEverywhereTest(TestCase):
    def test_the_account_s_open_streams_close_on_every_device(self):
        alice = baker.make(User)
        self.client.force_login(alice)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("ithibati:end_sessions"))

        closing = Owner.of(user=str(alice.pk), session=None).close_topics
        self.assertTrue(StreamEvent.objects.filter(topic__in=closing).exists())

    def test_connected_extensions_are_disconnected(self):
        from sikio import extensions
        from tests.utils import FIREFOX, VERIFIER, challenge

        alice = baker.make(User)
        code = extensions.authorize(alice, FIREFOX, challenge(), None)
        token = extensions.exchange(code, VERIFIER, FIREFOX)
        assert token
        self.client.force_login(alice)
        self.client.post(reverse("ithibati:end_sessions"))

        self.assertIsNone(extensions.authenticate(token))
