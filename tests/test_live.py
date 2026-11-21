# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from datetime import UTC, datetime

from django.test import SimpleTestCase
from django.urls import reverse
from django_pg_sse.models import StreamEvent

from sikio import live, playback
from sikio.playback import Sample
from sikio.models import Entry
from tests.test_playback import PlaybackTestCase


class StampTest(SimpleTestCase):
    def test_a_stamp_counts_microseconds_since_the_epoch_exactly(self):
        self.assertEqual(live.stamp(datetime(1970, 1, 1, 0, 0, 1, 5, tzinfo=UTC)), 1_000_005)


class PlaybackEventTest(PlaybackTestCase):
    def events(self) -> list[dict]:
        events = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}", event="playback")
        self.assertTrue(all(event.latest.startswith("playback:") for event in events))
        return [json.loads(event.data) for event in events.order_by("id")]

    def test_a_start_tells_the_accounts_docks_of_its_session(self):
        with self.captureOnCommitCallbacks(execute=True):
            state = playback.start(self.alice, self.one.pk)
        self.assertEqual(
            self.events(),
            [
                {
                    "entry": self.one.pk,
                    "session": str(state.session_id),
                    "status": "new",
                    "updated": live.stamp(state.updated_at),
                }
            ],
        )

    def test_a_mark_tells_them_that_the_session_ended(self):
        playback.start(self.alice, self.one.pk)
        with self.captureOnCommitCallbacks(execute=True):
            state = playback.mark(self.alice, self.one.pk, "heard")
        [event] = self.events()
        self.assertEqual(
            (event["session"], event["status"], event["updated"]),
            (None, "heard", live.stamp(state.updated_at)),
        )

    def test_a_mark_without_a_session_tells_nothing(self):
        with self.captureOnCommitCallbacks(execute=True):
            playback.mark(self.alice, self.one.pk, "heard")
        self.assertEqual(self.events(), [])

    def test_an_entry_out_of_reach_tells_nothing(self):
        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(Entry.DoesNotExist):
            playback.start(self.alice, self.elsewhere().pk)
        self.assertEqual(self.events(), [])


class StreamTest(PlaybackTestCase):
    def test_a_member_page_reads_the_accounts_topic_beside_the_dock(self):
        self.client.force_login(self.alice)
        page = self.client.get("/inbox/")
        url = f"{reverse('pg_sse:stream')}?topic={live.topic(self.alice.pk)}"
        self.assertContains(page, f'hx-sse:connect="{url}"')

    def test_a_page_without_an_account_opens_no_stream(self):
        self.assertNotContains(self.client.get(reverse("ithibati:login")), "hx-sse:connect")

    def test_the_dock_names_when_its_state_changed(self):
        self.client.force_login(self.alice)
        page = self.client.post("/player/start/", {"entry": self.one.pk})
        updated = live.stamp(self.stored(self.one).updated_at)
        self.assertContains(page, f'data-updated="{updated}"')


class ProgressEventTest(PlaybackTestCase):
    def setUp(self):
        super().setUp()
        self.session = playback.start(self.alice, self.one.pk).session_id

    def save(self, sequence: int, position: float) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            playback.save(self.alice, self.one.pk, self.session, Sample(sequence, position, 3600))

    def sent(self, latest: str) -> list[str]:
        events = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}", latest=latest)
        return list(events.order_by("id").values_list("data", flat=True))

    def test_a_save_sends_the_rows_bar_and_time_left_out_of_band(self):
        self.save(1, 600)
        [html] = self.sent(f"progress:{self.one.pk}")
        self.assertRegex(html, rf'id="progress-{self.one.pk}"[^>]*hx-swap-oob="true"')
        self.assertIn('aria-valuenow="17"', html)
        self.assertRegex(html, rf'id="left-{self.one.pk}"[^>]*hx-swap-oob="true"')
        self.assertIn("50 min left", html)

    def test_a_save_the_row_shows_no_differently_sends_nothing(self):
        self.save(1, 600)
        self.save(2, 605)
        self.assertEqual(len(self.sent(f"progress:{self.one.pk}")), 1)

    def test_only_a_save_that_changes_the_status_counts_again(self):
        self.save(1, 600)
        self.assertEqual(len(self.sent("counts")), 1)
        self.save(2, 700)
        self.assertEqual(len(self.sent("counts")), 1)
        self.assertEqual(len(self.sent(f"progress:{self.one.pk}")), 2)


class CountsEventTest(PlaybackTestCase):
    def counts(self) -> str:
        [html] = StreamEvent.objects.filter(
            topic=f"user:{self.alice.pk}", latest="counts"
        ).values_list("data", flat=True)
        return html

    def test_a_mark_sends_every_count_and_hides_those_at_zero(self):
        for entry in (self.two, self.three):
            playback.mark(self.alice, entry.pk, "heard")
        with self.captureOnCommitCallbacks(execute=True):
            playback.mark(self.alice, self.one.pk, "heard")
        html = self.counts()
        for place in ("view-inbox", "view-queue", f"source-{self.one.feed_id}"):
            with self.subTest(place):
                self.assertRegex(html, rf'id="{place}-count"[^>]*hx-swap-oob="true"[^>]*hidden')

    def test_a_queue_change_sends_the_new_counts(self):
        with self.captureOnCommitCallbacks(execute=True):
            playback.enqueue(self.alice, self.one.pk, "last")
        self.assertRegex(self.counts(), r'id="view-queue-count"[^>]*>1<')
