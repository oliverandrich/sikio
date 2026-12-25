# SPDX-License-Identifier: AGPL-3.0-or-later
import html
import json
import re
from unittest import mock
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from asgiref.sync import async_to_sync
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django_pg_sse import stream_position
from django_pg_sse.messages import EventIds, Owner
from django_pg_sse.models import StreamEvent

from model_bakery import baker

from sikio import library, live, playback
from sikio.feeds import store
from sikio.playback import Sample
from sikio.models import Entry, PlaybackState, Subscription, Tag, User
from tests.test_feeds_store import entry as parsed_entry
from tests.test_feeds_store import feed as parsed_feed
from tests.test_playback import PlaybackTestCase
from tests.utils import query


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
    """The stream needs an ASGI server, so these pages are requested over ASGI."""

    def stream_url(self) -> str:
        """The URL of the `#live` stream on Alice's inbox."""

        self.async_client.force_login(self.alice)
        page = async_to_sync(self.async_client.get)("/inbox/", headers={"accept": "text/html"})
        match = re.search(r'<div id="live"[^>]* hx-sse:connect="([^"]+)"', page.content.decode())
        assert match is not None, "the page has no #live stream"
        return html.unescape(match[1])

    def test_a_member_page_reads_the_accounts_topic_beside_the_dock(self):
        url = urlsplit(self.stream_url())
        self.assertEqual(url.path, reverse("pg_sse:stream"))
        self.assertEqual(parse_qs(url.query)["topic"], [live.topic(self.alice.pk)])

    def test_the_stream_replays_from_the_position_before_the_views_queries(self):
        with self.captureOnCommitCallbacks(execute=True):
            playback.start(self.alice, self.one.pk)

        before = stream_position()
        tally = library.tally

        def tally_while_an_event_commits(user: User) -> library.Tally:
            # The view has read some state; an event after this point must reach the page.
            baker.make(StreamEvent, topic=live.topic(self.alice.pk))
            return tally(user)

        with mock.patch.object(library, "tally", tally_while_an_event_commits):
            since = query(self.stream_url())["since"]

        owner = Owner.of(user=str(self.alice.pk), session=self.async_client.session.session_key)
        ids = EventIds(owner, [live.topic(self.alice.pk)])
        self.assertEqual(ids.unsign_position(since), before)

    def test_a_page_loads_the_script_that_retries_a_failed_first_connect(self):
        self.async_client.force_login(self.alice)
        page = async_to_sync(self.async_client.get)("/inbox/", headers={"accept": "text/html"})
        self.assertContains(page, "django_pg_sse/stream.js")

    def test_a_page_without_an_account_opens_no_stream(self):
        page = async_to_sync(self.async_client.get)(reverse("ithibati:login"))
        self.assertNotContains(page, "hx-sse:connect")

    def test_a_boosted_page_renders_no_stream_since_its_swap_leaves_live_alone(self):
        self.async_client.force_login(self.alice)
        headers = {"accept": "text/html", "hx-request": "true", "hx-boosted": "true"}
        page = async_to_sync(self.async_client.get)("/inbox/", headers=headers)
        self.assertNotContains(page, "hx-sse:connect")

    def test_a_page_served_over_wsgi_opens_no_stream(self):
        # The stream view refuses WSGI, and htmx would swap its error page into the page.
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get("/inbox/"), "hx-sse:connect")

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


class LibraryChangedTest(PlaybackTestCase):
    """Every change of what a list holds tells the account's pages to load it again."""

    def told(self, user=None) -> int:
        return StreamEvent.objects.filter(
            topic=f"user:{(user or self.alice).pk}", event="library-changed", latest="library"
        ).count()

    def test_playback_changes_tell_and_a_save_within_the_status_does_not(self):
        session = playback.start(self.alice, self.one.pk).session_id
        with self.captureOnCommitCallbacks(execute=True):
            playback.save(self.alice, self.one.pk, session, Sample(1, 600, 3600))
        self.assertEqual(self.told(), 1)

        with self.captureOnCommitCallbacks(execute=True):
            playback.save(self.alice, self.one.pk, session, Sample(2, 700, 3600))
        self.assertEqual(self.told(), 1)

        for change in (
            lambda: playback.mark(self.alice, self.two.pk, "heard"),
            lambda: playback.enqueue(self.alice, self.three.pk, "last"),
            lambda: playback.move(self.alice, self.three.pk, 0),
            lambda: playback.dequeue(self.alice, self.three.pk),
            lambda: playback.favourite(self.alice, self.three.pk, starred=True),
        ):
            before = self.told()
            with self.captureOnCommitCallbacks(execute=True):
                change()
            self.assertEqual(self.told(), before + 1)

    def test_the_event_names_the_tab_whose_request_changed_the_list(self):
        self.client.force_login(self.alice)
        url = f"/inbox/{self.one.pk}/"
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url, {"action": "mark", "status": "heard"}, headers={"X-Tab": "t1"})

        with self.captureOnCommitCallbacks(execute=True):
            playback.mark(self.alice, self.two.pk, "heard")

        events = StreamEvent.objects.filter(event="library-changed").order_by("id")
        self.assertEqual(
            [json.loads(data) for data in events.values_list("data", flat=True)],
            [{"tab": "t1"}, {"tab": None}],
        )

    def test_clearing_who_saved_an_entry_tells_those_accounts(self):
        self.alice.saved.add(self.elsewhere())
        entry = self.alice.saved.get()
        with self.captureOnCommitCallbacks(execute=True):
            entry.saved_by.clear()
        self.assertEqual(self.told(), 1)

    def test_one_transaction_tells_each_account_once(self):
        subscription = Subscription.objects.get(user=self.alice, feed=self.feed)
        with self.captureOnCommitCallbacks(execute=True):
            library.configure(
                self.alice,
                subscription.pk,
                name="Renamed",
                delivery="inbox",
                shorts=False,
                tags=["Talk", "News"],
            )
        self.assertEqual(self.told(), 1)

        counts = StreamEvent.objects.filter(topic=f"user:{self.alice.pk}", latest="counts")
        self.assertEqual(counts.count(), 1)

    def test_subscription_and_tag_changes_tell_the_account(self):
        subscription = Subscription.objects.get(user=self.alice, feed=self.feed)
        for change in (
            lambda: library.configure(
                self.alice,
                subscription.pk,
                name="Renamed",
                delivery="inbox",
                shorts=False,
                tags=["Talk"],
            ),
            lambda: Tag.objects.filter(user=self.alice).delete(),
            lambda: library.unsubscribe(self.alice, subscription.pk),
        ):
            before = self.told()
            with self.captureOnCommitCallbacks(execute=True):
                change()
            self.assertGreater(self.told(), before)

        self.assertEqual(self.told(self.bob), 0)


class FeedChangedTest(TestCase):
    def test_new_entries_tell_every_subscriber_and_a_poll_without_any_tells_none(self):
        stored = store.store(parsed_feed(parsed_entry("one")))
        alice, bob = baker.make(User, _quantity=2)
        for user in (alice, bob):
            baker.make(Subscription, user=user, feed=stored.feed)

        events = StreamEvent.objects.filter(event="library-changed")
        with self.captureOnCommitCallbacks(execute=True):
            store.store(parsed_feed(parsed_entry("one")))
        self.assertEqual(events.count(), 0)

        with self.captureOnCommitCallbacks(execute=True):
            store.store(parsed_feed(parsed_entry("one"), parsed_entry("two")))
        self.assertEqual(
            sorted(events.values_list("topic", flat=True)), [f"user:{alice.pk}", f"user:{bob.pk}"]
        )

    def test_removed_entries_tell_the_accounts_that_held_them(self):
        stored = store.store(parsed_feed(parsed_entry("one")))
        alice = baker.make(User)
        PlaybackState.objects.create(user=alice, entry=Entry.objects.get(feed=stored.feed))
        with self.captureOnCommitCallbacks(execute=True):
            store.remove_entries(Entry.objects.filter(feed=stored.feed))

        self.assertEqual(
            list(
                StreamEvent.objects.filter(event="library-changed").values_list("topic", flat=True)
            ),
            [f"user:{alice.pk}"],
        )
