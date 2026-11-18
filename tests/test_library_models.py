# SPDX-License-Identifier: AGPL-3.0-or-later
import uuid

from django.db import IntegrityError, transaction
from django.test import TestCase
from model_bakery import baker

from sikio.models import Delivery, Entry, PlaybackState, PlaybackStatus, Subscription, Tag, User


class SubscriptionTest(TestCase):
    def test_an_account_subscribes_to_a_feed_once(self):
        subscription = baker.make(Subscription)
        with self.assertRaises(IntegrityError):
            baker.make(Subscription, user=subscription.user, feed=subscription.feed)

    def test_new_entries_go_to_the_inbox_by_default(self):
        self.assertEqual(baker.make(Subscription).delivery, Delivery.INBOX)

    def test_delivery_is_inbox_queue_or_skip(self):
        subscription = baker.make(Subscription)
        with self.assertRaises(IntegrityError):
            Subscription.objects.filter(pk=subscription.pk).update(delivery="later")

    def test_carries_the_account_s_tags(self):
        subscription = baker.make(Subscription)
        tag = baker.make(Tag, user=subscription.user, name="News")
        subscription.tags.add(tag)
        self.assertEqual(list(subscription.tags.all()), [tag])


class TagTest(TestCase):
    def test_a_name_is_unique_per_account_regardless_of_case(self):
        user = baker.make(User)
        baker.make(Tag, user=user, name="News")
        baker.make(Tag, name="news")  # another account may use the same name
        with self.assertRaises(IntegrityError):
            baker.make(Tag, user=user, name="NEWS")


class PlaybackStateTest(TestCase):
    def test_one_state_per_account_and_entry(self):
        state = baker.make(PlaybackState)
        with self.assertRaises(IntegrityError):
            baker.make(PlaybackState, user=state.user, entry=state.entry)

    def test_starts_new_at_the_beginning(self):
        state = baker.make(PlaybackState)
        self.assertEqual((state.status, state.position, state.sequence), (PlaybackStatus.NEW, 0, 0))

    def test_status_is_one_of_four(self):
        state = baker.make(PlaybackState)
        with self.assertRaises(IntegrityError):
            PlaybackState.objects.filter(pk=state.pk).update(status="skipped")

    def test_position_lies_within_a_year(self):
        state = baker.make(PlaybackState)
        for position in (-1, 31_536_001):
            with (
                self.subTest(position=position),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                PlaybackState.objects.filter(pk=state.pk).update(position=position)

    def test_duration_is_positive_and_within_a_year_when_known(self):
        state = baker.make(PlaybackState, duration=None)
        for duration in (0, 31_536_001):
            with (
                self.subTest(duration=duration),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                PlaybackState.objects.filter(pk=state.pk).update(duration=duration)

    def test_states_go_with_their_entry(self):
        state = baker.make(PlaybackState, session_id=uuid.uuid4())
        Entry.objects.filter(pk=state.entry.pk).delete()
        self.assertFalse(PlaybackState.objects.filter(pk=state.pk).exists())
