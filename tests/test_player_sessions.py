# SPDX-License-Identifier: AGPL-3.0-or-later
import uuid
from typing import Any, cast

from django.test import SimpleTestCase

from sikio import playback
from sikio.models import Entry, PlaybackState, PlaybackStatus
from sikio.playback import Sample, StaleSessionError
from tests.test_library import START
from tests.test_playback import PlaybackTestCase


def sample(sequence: int, position: float, duration: float | None = 3600, *, ended=False):
    return Sample(sequence=sequence, position=position, duration=duration, ended=ended)


class SampleTest(SimpleTestCase):
    def test_a_sample_outside_the_bounds_is_refused(self):
        nan = float("nan")
        for fields in (
            {"sequence": 0},
            {"position": -1},
            {"position": nan},
            {"position": 31_536_001},
            {"duration": 0},
            {"duration": nan},
            {"duration": 31_536_001},
        ):
            with self.subTest(fields), self.assertRaises(ValueError):
                Sample(**cast(Any, {"sequence": 1, "position": 10, "duration": 60} | fields))

    def test_a_sample_may_lack_its_duration(self):
        self.assertIsNone(sample(1, 10, None).duration)


class StartTest(PlaybackTestCase):
    def test_a_start_opens_a_session_at_the_saved_position(self):
        old = uuid.uuid4()
        self.state(self.alice, self.one, position=120, session_id=old, sequence=9)
        state = playback.start(self.alice, self.one.pk)
        self.assertNotIn(state.session_id, (None, old))
        self.assertEqual((state.sequence, state.position), (0, 120))

    def test_each_start_replaces_the_session(self):
        first = playback.start(self.alice, self.one.pk).session_id
        second = playback.start(self.alice, self.one.pk).session_id
        self.assertNotEqual(first, second)
        self.assertEqual(self.stored(self.one).session_id, second)

    def test_a_heard_entry_starts_again_at_the_beginning_and_stays_heard(self):
        self.state(self.alice, self.one, status=PlaybackStatus.HEARD, position=3000)
        state = playback.start(self.alice, self.one.pk)
        self.assertEqual((state.position, state.status), (0, PlaybackStatus.HEARD))

    def test_a_start_takes_a_valid_position_and_ignores_an_invalid_one(self):
        self.assertEqual(playback.start(self.alice, self.one.pk, at=90).position, 90)
        for invalid in (-1, 31_536_001, float("nan")):
            with self.subTest(invalid):
                self.assertEqual(playback.start(self.alice, self.two.pk, at=invalid).position, 0)

    def test_a_started_entry_goes_to_the_head_of_the_queue_unless_queued(self):
        self.ranked(self.two, self.three)
        self.assertEqual(playback.start(self.alice, self.one.pk).queue_rank, 0)
        self.assertEqual(playback.start(self.alice, self.three.pk).queue_rank, 2)

    def test_an_entry_out_of_reach_does_not_start(self):
        with self.assertRaises(Entry.DoesNotExist):
            playback.start(self.alice, self.elsewhere().pk)


class SaveTestCase(PlaybackTestCase):
    def setUp(self):
        super().setUp()
        self.start_again()

    def start_again(self):
        self.session = playback.start(self.alice, self.one.pk).session_id

    def save(self, first: Sample, *more: Sample, entry: Entry | None = None) -> PlaybackState:
        """Saves each sample in turn and returns the last state."""

        pk = (entry or self.one).pk
        state = playback.save(self.alice, pk, self.session, first)
        for each in more:
            state = playback.save(self.alice, pk, self.session, each)
        return state


class SaveTest(SaveTestCase):
    def test_a_sample_saves_the_position_and_its_sequence(self):
        state = self.save(sample(1, 300, 3600))
        self.assertEqual((state.position, state.duration, state.sequence), (300, 3600, 1))
        self.assertEqual(state.status, PlaybackStatus.IN_PROGRESS)

    def test_a_late_or_repeated_sample_is_stale(self):
        self.save(sample(2, 300))
        for late in (sample(2, 400), sample(1, 100)):
            with self.subTest(late.sequence), self.assertRaises(StaleSessionError):
                self.save(late)
        self.assertEqual(self.stored(self.one).position, 300)

    def test_another_session_is_stale(self):
        playback.start(self.alice, self.one.pk)
        with self.assertRaises(StaleSessionError):
            self.save(sample(1, 300))

    def test_a_missing_duration_keeps_the_known_one(self):
        self.save(sample(1, 300, 3600), sample(2, 400, None))
        self.assertEqual(self.stored(self.one).duration, 3600)

    def test_an_entry_out_of_reach_is_not_saved(self):
        with self.assertRaises(Entry.DoesNotExist):
            self.save(sample(1, 300), entry=self.elsewhere())


class HeardTest(SaveTestCase):
    def status(self, position: float, duration: float | None, *, ended=False) -> str:
        return self.save(sample(1, position, duration, ended=ended)).status

    def test_the_last_minute_of_a_long_entry_is_heard(self):
        self.assertEqual(self.status(3539, 3600), PlaybackStatus.IN_PROGRESS)
        self.start_again()
        self.assertEqual(self.status(3540, 3600), PlaybackStatus.HEARD)

    def test_a_short_entry_is_heard_at_ninety_percent(self):
        # Under ten minutes, 90 % comes after the last minute begins: 425 of 480 is short of it.
        self.assertEqual(self.status(425, 480), PlaybackStatus.IN_PROGRESS)
        self.start_again()
        self.assertEqual(self.status(432, 480), PlaybackStatus.HEARD)

    def test_the_end_is_heard_without_a_duration(self):
        self.assertEqual(self.status(10, None, ended=True), PlaybackStatus.HEARD)

    def test_heard_leaves_the_queue_and_keeps_its_first_time(self):
        state = self.save(sample(1, 3590))
        self.assertEqual((state.status, state.queue_rank), (PlaybackStatus.HEARD, None))

        first = state.completed_at
        self.assertIsNotNone(first)

        # A replay saves earlier positions; they never lower heard.
        later = self.save(sample(2, 30))
        self.assertEqual((later.status, later.completed_at), (PlaybackStatus.HEARD, first))

    def test_an_archived_entry_that_plays_is_in_progress(self):
        self.state(self.alice, self.one, status=PlaybackStatus.ARCHIVED, completed_at=START)
        self.assertEqual(self.status(30, 3600), PlaybackStatus.IN_PROGRESS)
        self.assertIsNone(self.stored(self.one).completed_at)


class StopTest(SaveTestCase):
    def test_a_stop_ends_the_session_and_keeps_the_position(self):
        self.save(sample(1, 300))
        state = playback.stop(self.alice, self.one.pk, self.session)
        self.assertEqual((state.session_id, state.position), (None, 300))
        with self.assertRaises(StaleSessionError):
            self.save(sample(2, 400))

        # A stopped entry has no session, which a sample without one does not match either.
        self.session = None
        with self.assertRaises(StaleSessionError):
            self.save(sample(2, 400))

    def test_a_stop_saves_its_last_sample_first(self):
        self.save(sample(1, 300))
        state = playback.stop(self.alice, self.one.pk, self.session, sample(2, 3600, ended=True))
        self.assertEqual((state.position, state.status), (3600, PlaybackStatus.HEARD))
        self.assertIsNone(state.session_id)
        self.assertEqual(self.stored(self.one).status, PlaybackStatus.HEARD)

    def test_a_stop_ignores_a_sample_it_saved_already(self):
        self.save(sample(2, 300))
        state = playback.stop(self.alice, self.one.pk, self.session, sample(2, 400))
        self.assertEqual((state.position, state.session_id), (300, None))

    def test_a_stale_stop_changes_nothing(self):
        playback.start(self.alice, self.one.pk)
        with self.assertRaises(StaleSessionError):
            playback.stop(self.alice, self.one.pk, self.session)
        self.assertIsNotNone(self.stored(self.one).session_id)


class FollowingTest(PlaybackTestCase):
    def test_the_next_entry_is_the_one_after_it_in_the_queue(self):
        self.ranked(self.one, self.two, self.three)
        self.assertEqual(playback.following(self.alice, self.one.pk), self.two.pk)
        self.assertIsNone(playback.following(self.alice, self.three.pk))

    def test_an_entry_outside_the_queue_is_followed_by_its_head(self):
        self.ranked(self.two, self.three)
        self.assertEqual(playback.following(self.alice, self.one.pk), self.two.pk)

    def test_equal_ranks_follow_in_the_order_of_their_ids(self):
        for entry in (self.one, self.two, self.three):
            self.state(self.alice, entry, queue_rank=1.0)
        self.assertEqual(playback.following(self.alice, self.one.pk), self.two.pk)
        self.assertEqual(playback.queue(self.alice)[1], self.two.pk)

    def test_an_empty_queue_has_nothing_next(self):
        self.assertIsNone(playback.following(self.alice, self.one.pk))
