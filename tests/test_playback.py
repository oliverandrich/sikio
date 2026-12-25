# SPDX-License-Identifier: AGPL-3.0-or-later
import math
import uuid

from model_bakery import baker

from sikio import playback
from sikio.library import Filters
from sikio.models import Entry, Feed, PlaybackState, PlaybackStatus, User
from tests.test_library import START, LibraryTestCase


class PlaybackTestCase(LibraryTestCase):
    def setUp(self):
        super().setUp()
        self.subscribe(self.alice)
        self.one, self.two, self.three = (self.episode(f"Episode {n}", n) for n in (1, 2, 3))

    def stored(self, entry: Entry, user: User | None = None) -> PlaybackState:
        return PlaybackState.objects.get(user=user or self.alice, entry=entry)

    def elsewhere(self, **fields) -> Entry:
        """An entry of a feed the account does not follow."""

        feed = baker.make(Feed, url=f"https://example.org/{uuid.uuid4()}.xml")
        return baker.make(Entry, feed=feed, **fields)

    def ranked(self, *entries: Entry) -> None:
        for rank, entry in enumerate(entries, 1):
            self.state(self.alice, entry, queue_rank=float(rank))


class MarkTest(PlaybackTestCase):
    def test_heard_keeps_the_position_and_leaves_the_queue(self):
        self.state(
            self.alice,
            self.one,
            position=40,
            queue_rank=1,
            session_id=uuid.uuid4(),
            sequence=7,
            status=PlaybackStatus.IN_PROGRESS,
        )

        state = playback.mark(self.alice, self.one.pk, PlaybackStatus.HEARD)

        self.assertEqual(state, self.stored(self.one))
        self.assertEqual(
            (state.status, state.position, state.queue_rank, state.session_id, state.sequence),
            (PlaybackStatus.HEARD, 40, None, None, 0),
        )
        self.assertIsNotNone(state.completed_at)

    def test_archived_sets_the_entry_aside(self):
        state = playback.mark(self.alice, self.one.pk, PlaybackStatus.ARCHIVED)
        self.assertEqual(state.status, PlaybackStatus.ARCHIVED)
        self.assertIsNotNone(state.completed_at)

    def test_new_returns_the_entry_to_the_start(self):
        self.state(
            self.alice, self.one, status=PlaybackStatus.HEARD, position=40, completed_at=START
        )
        state = playback.mark(self.alice, self.one.pk, PlaybackStatus.NEW)

        self.assertEqual(
            (state.status, state.position, state.completed_at), (PlaybackStatus.NEW, 0, None)
        )

    def test_an_entry_the_account_cannot_reach_is_refused(self):
        foreign = self.elsewhere()
        # Another account's subscription reaches nothing for this one.
        self.subscribe(self.bob, foreign.feed)

        for pk in (foreign.pk, 2**62):
            with self.subTest(pk), self.assertRaises(Entry.DoesNotExist):
                playback.mark(self.alice, pk, PlaybackStatus.HEARD)

        self.assertFalse(PlaybackState.objects.exists())

    def test_a_chosen_entry_or_a_hidden_short_is_reached(self):
        saved, starred = self.elsewhere(), self.elsewhere()
        self.alice.saved.add(saved)
        self.alice.favourites.add(starred)
        short = self.episode("Short", 4, short=True)

        for entry in (saved, starred, short):
            with self.subTest(entry.title):
                playback.mark(self.alice, entry.pk, PlaybackStatus.HEARD)
                self.assertEqual(self.stored(entry).status, PlaybackStatus.HEARD)


class QueueTest(PlaybackTestCase):
    def test_enqueue_puts_an_entry_first_or_last(self):
        self.ranked(self.one)
        playback.enqueue(self.alice, self.two.pk, "last")
        playback.enqueue(self.alice, self.three.pk, "first")
        self.assertEqual(playback.queue(self.alice), [self.three.pk, self.one.pk, self.two.pk])

    def test_entries_of_one_rank_play_in_the_order_of_their_ids(self):
        self.state(self.alice, self.three, queue_rank=1)
        self.state(self.alice, self.one, queue_rank=1)
        self.assertEqual(playback.queue(self.alice), [self.one.pk, self.three.pk])

    def test_move_to_the_head_ranks_before_the_first_entry(self):
        self.state(self.alice, self.one, queue_rank=-3)
        self.state(self.alice, self.two, queue_rank=-2)
        playback.move(self.alice, self.two.pk, 0)
        self.assertEqual(playback.queue(self.alice), [self.two.pk, self.one.pk])

    def test_enqueue_first_ranks_before_a_rank_of_zero(self):
        self.state(self.alice, self.one, queue_rank=0.0)
        playback.enqueue(self.alice, self.two.pk, "first")
        self.assertEqual(playback.queue(self.alice), [self.two.pk, self.one.pk])

    def test_enqueue_into_an_empty_queue(self):
        playback.enqueue(self.alice, self.two.pk, "first")
        self.assertEqual(playback.queue(self.alice), [self.two.pk])

    def test_enqueue_ranks_after_every_queued_entry_even_a_hidden_one(self):
        short = self.episode("Short", 4, short=True)
        self.ranked(self.one, short)
        playback.enqueue(self.alice, self.two.pk, "last")
        self.assertEqual(playback.queue(self.alice), [self.one.pk, self.two.pk])
        self.assertEqual(self.stored(self.two).queue_rank, 3)

    def test_dequeue_keeps_the_rest_of_the_state(self):
        self.state(self.alice, self.one, queue_rank=1, position=30)
        state = playback.dequeue(self.alice, self.one.pk)
        self.assertEqual((state.queue_rank, state.position), (None, 30))
        self.assertEqual(playback.queue(self.alice), [])

    def test_move_places_an_entry_between_its_new_neighbours(self):
        self.ranked(self.one, self.two, self.three)
        playback.move(self.alice, self.three.pk, 0)
        self.assertEqual(playback.queue(self.alice), [self.three.pk, self.one.pk, self.two.pk])

        playback.move(self.alice, self.three.pk, 1)
        self.assertEqual(playback.queue(self.alice), [self.one.pk, self.three.pk, self.two.pk])

        playback.move(self.alice, self.one.pk, 99)
        self.assertEqual(playback.queue(self.alice), [self.three.pk, self.two.pk, self.one.pk])

        ranks = PlaybackState.objects.filter(entry__in=[self.two, self.three])
        # Only the moved entries changed rank.
        self.assertEqual(sorted(ranks.values_list("queue_rank", flat=True)), [1.5, 2])

    def test_move_renumbers_when_no_rank_fits_between_the_neighbours(self):
        short = self.episode("Short", 4, short=True)
        # Stored first, so only the id puts the Short behind the first entry.
        self.state(self.alice, short, queue_rank=1.0)
        self.state(self.alice, self.one, queue_rank=1.0)
        self.state(self.alice, self.two, queue_rank=math.nextafter(1.0, 2.0))
        self.state(self.alice, self.three, queue_rank=5.0)

        playback.move(self.alice, self.three.pk, 1)

        self.assertEqual(playback.queue(self.alice), [self.one.pk, self.three.pk, self.two.pk])
        # The renumbering kept the hidden Short behind the first entry.
        self.assertEqual(self.stored(short).queue_rank, 2)

    def test_move_refuses_a_negative_index(self):
        self.ranked(self.one, self.two)
        with self.assertRaises(ValueError):
            playback.move(self.alice, self.two.pk, -1)
        self.assertEqual(playback.queue(self.alice), [self.one.pk, self.two.pk])

    def test_move_refuses_an_entry_outside_the_queue(self):
        self.ranked(self.one)
        with self.assertRaises(playback.NotQueuedError):
            playback.move(self.alice, self.two.pk, 0)

    def test_the_queue_leaves_out_other_accounts_and_hidden_entries(self):
        short = self.episode("Short", 4, short=True)
        self.ranked(self.one, short)
        self.subscribe(self.bob)
        self.state(self.bob, self.two, queue_rank=0.5)
        self.assertEqual(playback.queue(self.alice), [self.one.pk])


class FavouriteTest(PlaybackTestCase):
    def test_star_and_unstar(self):
        playback.favourite(self.alice, self.one.pk, starred=True)
        playback.favourite(self.alice, self.one.pk, starred=True)
        self.assertEqual(list(self.alice.favourites.all()), [self.one])
        playback.favourite(self.alice, self.one.pk, starred=False)
        self.assertFalse(self.alice.favourites.exists())

    def test_an_entry_the_account_cannot_reach_gets_no_star(self):
        foreign = self.elsewhere()
        with self.assertRaises(Entry.DoesNotExist):
            playback.favourite(self.alice, foreign.pk, starred=True)
        self.assertFalse(self.alice.favourites.exists())

    def test_remove_takes_a_saved_entry_and_its_star_out_and_keeps_the_state(self):
        entry = self.elsewhere()
        # Another account's subscription keeps nobody's star.
        self.subscribe(self.bob, entry.feed)
        self.alice.saved.add(entry)
        self.alice.favourites.add(entry, self.one)
        self.state(self.alice, entry, position=20)

        playback.remove_entry(self.alice, entry.pk)

        self.assertFalse(self.alice.saved.exists())
        self.assertEqual(list(self.alice.favourites.all()), [self.one])
        self.assertEqual(self.stored(entry).position, 20)

    def test_remove_keeps_the_star_of_a_followed_feed(self):
        self.alice.saved.add(self.one)
        self.alice.favourites.add(self.one)
        playback.remove_entry(self.alice, self.one.pk)
        self.assertFalse(self.alice.saved.exists())
        self.assertEqual(list(self.alice.favourites.all()), [self.one])

    def test_remove_refuses_an_entry_neither_saved_nor_starred(self):
        self.alice.favourites.add(self.one)

        with self.assertRaises(Entry.DoesNotExist):
            playback.remove_entry(self.alice, self.two.pk)

        with self.assertRaises(Entry.DoesNotExist):
            playback.remove_entry(self.alice, self.one.pk)
        self.assertEqual(list(self.alice.favourites.all()), [self.one])


class MarkAllTest(PlaybackTestCase):
    def setUp(self):
        super().setUp()
        self.started = self.episode("Started", 4)
        self.state(
            self.alice,
            self.started,
            status=PlaybackStatus.IN_PROGRESS,
            queue_rank=1,
            session_id=uuid.uuid4(),
        )
        self.state(self.alice, self.two, status=PlaybackStatus.HEARD, completed_at=START)
        self.subscribe(self.bob)

        # Another account's state leaves this account's entry without one.
        self.state(self.bob, self.one, status=PlaybackStatus.IN_PROGRESS)
        self.everything = Filters(feed=self.feed.pk, status="open")

    def statuses(self, user: User | None = None) -> dict[str, str]:
        rows = PlaybackState.objects.filter(user=user or self.alice).select_related("entry")
        return {row.entry.title: row.status for row in rows}

    def test_mark_all_archives_the_unfinished_entries_of_a_list(self):
        self.assertEqual(playback.markable(self.alice, self.everything), 3)
        self.assertEqual(playback.mark_all(self.alice, self.everything), 3)

        archived = PlaybackStatus.ARCHIVED
        self.assertEqual(
            self.statuses(),
            {
                "Episode 1": archived,
                "Episode 2": PlaybackStatus.HEARD,
                "Episode 3": archived,
                "Started": archived,
            },
        )
        self.assertEqual(playback.queue(self.alice), [])
        self.assertIsNone(self.stored(self.started).session_id)
        self.assertEqual(self.statuses(self.bob), {"Episode 1": PlaybackStatus.IN_PROGRESS})
        self.assertEqual(playback.markable(self.alice, self.everything), 0)

    def test_mark_all_can_spare_entries_in_progress_and_one_kept_entry(self):
        options = {"in_progress": False, "keep": self.three.pk}

        self.assertEqual(playback.markable(self.alice, self.everything, **options), 1)
        self.assertEqual(playback.mark_all(self.alice, self.everything, **options), 1)
        self.assertEqual(
            self.statuses(),
            {
                "Episode 1": PlaybackStatus.ARCHIVED,
                "Episode 2": PlaybackStatus.HEARD,
                "Started": PlaybackStatus.IN_PROGRESS,
            },
        )

    def test_the_four_counts_match_what_mark_all_would_take(self):
        for keep in (None, self.three.pk, self.one.pk):
            with self.subTest(keep=keep):
                counts = playback.markable_counts(self.alice, self.everything, keep=keep)
                expected = {
                    "count": playback.markable(self.alice, self.everything, keep=keep),
                    "count_playing": playback.markable(self.alice, self.everything),
                    "unstarted": playback.markable(
                        self.alice, self.everything, in_progress=False, keep=keep
                    ),
                    "unstarted_playing": playback.markable(
                        self.alice, self.everything, in_progress=False
                    ),
                }

                self.assertEqual(counts, expected)

    def test_mark_all_leaves_heard_and_archived_entries(self):
        self.state(self.alice, self.one, status=PlaybackStatus.ARCHIVED, completed_at=START)
        every = Filters(feed=self.feed.pk)
        self.assertEqual(playback.markable(self.alice, every), 2)
        self.assertEqual(playback.mark_all(self.alice, every), 2)
        self.assertEqual(self.stored(self.one).completed_at, START)

    def test_mark_all_follows_the_list(self):
        inbox = Filters(status="inbox")
        self.assertEqual(playback.mark_all(self.alice, inbox), 2)
        self.assertEqual(self.statuses()["Started"], PlaybackStatus.IN_PROGRESS)
