# SPDX-License-Identifier: AGPL-3.0-or-later
import json
from pathlib import Path
from unittest import mock

from django.test import TestCase
from model_bakery import baker

from sikio import transfer
from sikio.feeds import parser, store
from sikio.models import (
    Entry,
    Feed,
    PlaybackState,
    PlaybackStatus,
    StartView,
    Subscription,
    Tag,
    User,
)
from tests.feed_fixtures import (
    MEDIATHEK_FEED_URL,
    MEDIATHEK_PAGE,
    PEERTUBE_FEED_URL,
    PEERTUBE_ORIGIN,
    PEERTUBE_WATCH,
    YOUTUBE_FEED_URL,
    mediathek,
    mediathek_programme,
    peertube,
    podcast,
    youtube,
)
from tests.test_feeds_discovery import instance, serve, video
from tests.utils import give_states

FEED = "https://example.org/feed.xml"
OTHER = "https://example.org/other.xml"


def entry_record(**fields) -> dict:
    return {
        "feed_url": FEED,
        "external_id": "episode-1",
        "page_url": "https://example.org/episodes/1",
        "title": "One & two",
        "status": "in_progress",
        "position": 120.0,
        "duration": 3723.0,
        "completed_at": None,
        "queue": None,
        "favourite": False,
        "saved": False,
    } | fields


def document(subscriptions=(), entries=(), **preferences) -> bytes:
    return json.dumps(
        {
            "format": "sikio-account",
            "version": 1,
            "preferences": {
                "play_on": True,
                "start_view": "queue",
                "start_tag": None,
                "locale": "",
            }
            | preferences,
            "subscriptions": list(subscriptions),
            "entries": list(entries),
        }
    ).encode()


def subscription_record(**fields) -> dict:
    return {
        "url": FEED,
        "kind": "podcast",
        "title": "Small Hours",
        "name": "",
        "paused": False,
        "delivery": "inbox",
        "shorts": False,
        "tags": [],
    } | fields


class ExportTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User, start_view=StartView.INBOX, locale="de")
        self.feed = baker.make(Feed, url=FEED, title="Small Hours")
        subscription = baker.make(
            Subscription, user=self.alice, feed=self.feed, name="Mine", delivery="queue"
        )
        subscription.tags.add(baker.make(Tag, user=self.alice, name="Talk"))
        self.playing, self.queued, self.archived, self.starred = (
            baker.make(Entry, feed=self.feed, external_id=f"e{n}") for n in range(4)
        )
        give_states()
        states = PlaybackState.objects.filter(user=self.alice)
        states.filter(entry=self.playing).update(status="in_progress", position=60, queue_rank=5)
        states.filter(entry=self.queued).update(queue_rank=2)
        states.filter(entry__in=[self.archived, self.starred]).update(status="archived")
        self.alice.favourites.add(self.starred)
        baker.make(Subscription, feed=baker.make(Feed, url="https://example.org/theirs.xml"))

    def test_the_export_holds_the_accounts_preferences_subscriptions_and_entries(self):
        exported = transfer.export(self.alice)
        self.assertEqual((exported["format"], exported["version"]), ("sikio-account", 1))
        self.assertEqual(exported["preferences"]["start_view"], "inbox")
        self.assertEqual(exported["preferences"]["locale"], "de")

        [subscription] = exported["subscriptions"]
        self.assertEqual(
            (
                subscription["url"],
                subscription["name"],
                subscription["delivery"],
                subscription["tags"],
            ),
            (FEED, "Mine", "queue", ["Talk"]),
        )

        by_id = {entry["external_id"]: entry for entry in exported["entries"]}
        # An archived entry leaves unless starred; the queue counts from 1 in its order.
        self.assertEqual(sorted(by_id), ["e0", "e1", "e3"])
        self.assertEqual((by_id["e1"]["queue"], by_id["e0"]["queue"]), (1, 2))
        self.assertEqual((by_id["e0"]["status"], by_id["e0"]["position"]), ("in_progress", 60))
        self.assertTrue(by_id["e3"]["favourite"])

    def test_an_export_reads_back(self):
        data = json.dumps(transfer.export(self.alice)).encode()
        parsed = transfer.parse(data)
        self.assertEqual(len(parsed.entries), 3)
        self.assertEqual(parsed.subscriptions[0].url, FEED)


class ParseTest(TestCase):
    def test_every_invalid_document_is_refused_whole(self):
        for content, reason in (
            (b"x" * (transfer.MAX_BYTES + 1), "too_large"),
            (b"not json", "invalid"),
            # JSON allows UTF-16, which the task's text could not carry.
            (document().decode().encode("utf-16"), "invalid"),
            (json.dumps({"format": "other", "version": 1}).encode(), "invalid"),
            (document().replace(b'"version": 1', b'"version": 2'), "version"),
            (document(entries=[entry_record(status="paused")]), "invalid"),
            (document(entries=[entry_record(position="far")]), "invalid"),
            # The database refuses a duration of 0, which would fail the whole import later.
            (document(entries=[entry_record(duration=0)]), "invalid"),
            (document(subscriptions=[subscription_record(delivery="anywhere")]), "invalid"),
            (document(locale=False), "invalid"),
        ):
            with self.subTest(reason=reason, start=content[:40]):
                with self.assertRaises(transfer.TransferError) as raised:
                    transfer.parse(content)
                self.assertEqual(raised.exception.reason, reason)

    def test_null_locale_and_position_of_the_elixir_export_pass(self):
        # Sikio's Elixir version writes null for no locale and for an entry never played.
        parsed = transfer.parse(document(entries=[entry_record(position=None)], locale=None))
        self.assertEqual(parsed.preferences.locale, "")
        self.assertEqual(parsed.entries[0].position, 0.0)

    def test_too_many_subscriptions_or_entries_are_refused(self):
        with mock.patch.object(transfer, "MAX_ENTRIES", 1):
            with self.assertRaises(transfer.TransferError) as raised:
                transfer.parse(document(entries=[entry_record(), entry_record()]))
        self.assertEqual(raised.exception.reason, "too_many")


class RestoreTest(TestCase):
    def setUp(self):
        self.bob = baker.make(User)

    def restore(self, content: bytes, routes: dict):
        with serve(routes):
            return transfer.restore(self.bob, transfer.parse(content))

    def state(self, external_id: str = "episode-1") -> PlaybackState:
        return PlaybackState.objects.get(user=self.bob, entry__external_id=external_id)

    def test_a_new_subscription_takes_its_settings_and_its_entries_their_state(self):
        mine = baker.make(Feed, url=OTHER)
        queued = baker.make(Entry, feed=mine)
        baker.make(Subscription, user=self.bob, feed=mine)
        give_states()
        PlaybackState.objects.filter(user=self.bob, entry=queued).update(queue_rank=1)

        content = document(
            [subscription_record(name="Mine", delivery="queue", tags=["Talk"])],
            [entry_record(queue=1)],
        )

        summary = self.restore(content, {FEED: podcast()})
        subscription = Subscription.objects.get(user=self.bob, feed__url=FEED)
        self.assertEqual((subscription.name, subscription.delivery), ("Mine", "queue"))
        self.assertEqual([tag.name for tag in subscription.tags.all()], ["Talk"])

        state = self.state()
        self.assertEqual((state.status, state.position, state.duration), ("in_progress", 120, 3723))
        # The imported queue joins the end of the account's queue.
        self.assertGreater(state.queue_rank or 0, 1)
        self.assertEqual(summary["entries"], {"restored": 1, "kept": 0, "missing": 0})
        self.assertEqual(summary["subscriptions"]["imported"], 1)

    def test_an_id_the_elixir_version_hashed_finds_its_entry(self):
        # The Elixir version writes the digest in upper case.
        guid = "b" * 2001
        hashed = parser.external_id(guid)
        content = document(
            [subscription_record()],
            [entry_record(external_id="sha256:" + hashed.removeprefix("sha256:").upper())],
        )

        summary = self.restore(content, {FEED: podcast().replace("episode-1", guid)})

        self.assertEqual(summary["entries"], {"restored": 1, "kept": 0, "missing": 0})

    def test_an_entry_id_too_long_to_index_finds_its_entry(self):
        # Sikio's Elixir version stores Mediathek ids of page and title unhashed.
        page = "https://www.ardmediathek.de/video/" + "x" * 1900
        title = "Lang " * 40
        programme = mediathek_programme(title, "https://ard.example.org/lang.mp4", page=page)
        long_id = f"{page} {title.strip()}"
        content = document(
            [subscription_record(url=MEDIATHEK_FEED_URL, kind="mediathek", title="Maus")],
            [entry_record(feed_url=MEDIATHEK_FEED_URL, external_id=long_id, page_url=page)],
        )

        summary = self.restore(content, {MEDIATHEK_FEED_URL: mediathek(programme)})

        self.assertEqual(summary["entries"], {"restored": 1, "kept": 0, "missing": 0})

    def test_a_peertube_channel_moves_with_its_videos(self):
        # A video the channel feed no longer lists comes back through the instance's API.
        older = f"{PEERTUBE_ORIGIN}/w/older1234567890abcdefg"
        routes = {
            **instance(),
            older: "<html></html>",
            f"{PEERTUBE_ORIGIN}/api/v1/videos/older1234567890abcdefg": video(
                shortUUID="older1234567890abcdefg", name="An older talk"
            ),
        }

        content = document(
            [subscription_record(url=PEERTUBE_FEED_URL, kind="peertube", title="Talks")],
            [
                entry_record(
                    feed_url=PEERTUBE_FEED_URL, external_id=PEERTUBE_WATCH, page_url=PEERTUBE_WATCH
                ),
                entry_record(
                    feed_url=PEERTUBE_FEED_URL, external_id=older, page_url=older, queue=1
                ),
            ],
        )

        summary = self.restore(content, routes)

        self.assertTrue(
            Subscription.objects.filter(user=self.bob, feed__url=PEERTUBE_FEED_URL).exists()
        )
        self.assertEqual(self.state(PEERTUBE_WATCH).status, "in_progress")
        self.assertIsNotNone(self.state(older).queue_rank)
        self.assertEqual(summary["entries"], {"restored": 2, "kept": 0, "missing": 0})

    def test_an_elixir_export_moves_every_kind(self):
        # The shapes of a real export, with invented sources.
        content = (Path(__file__).parent / "fixtures/elixir-library.json").read_bytes()
        # The Elixir version orders the Mediathek query unlike MEDIATHEK_FEED_URL.
        mediathek_url = json.loads(content)["subscriptions"][3]["url"]
        routes = {
            FEED: podcast(),
            YOUTUBE_FEED_URL: youtube(),
            PEERTUBE_FEED_URL: peertube(),
            mediathek_url: mediathek(),
        }

        summary = self.restore(content, routes)
        self.assertEqual(
            dict(Subscription.objects.filter(user=self.bob).values_list("feed__kind", "feed__url")),
            {
                "podcast": FEED,
                "youtube": YOUTUBE_FEED_URL,
                "peertube": PEERTUBE_FEED_URL,
                "mediathek": mediathek_url,
            },
        )
        # The saved video of a feed without subscription and route stays missing.
        self.assertEqual(summary["entries"], {"restored": 4, "kept": 0, "missing": 1})
        self.assertFalse(PlaybackState.objects.filter(entry__external_id="yt:video:gonegonegon"))
        self.assertEqual(self.state().status, "heard")

        talk = self.state(PEERTUBE_WATCH)
        self.assertEqual((talk.status, talk.position), ("heard", 1126.1165656063015))
        self.assertIsNotNone(talk.completed_at)

        programme = self.state(f"{MEDIATHEK_PAGE} Sachgeschichte: Immer geradeaus")
        self.assertEqual(programme.status, "heard")

        video = self.state("yt:video:abcdefghijk")
        self.assertEqual((video.status, video.position), ("new", 0))
        self.assertIsNotNone(video.queue_rank)

    def test_an_existing_subscription_keeps_its_settings_and_a_state_in_use(self):
        stored = store.store(transfer_feed())
        subscription = baker.make(Subscription, user=self.bob, feed=stored.feed, paused=True)
        give_states()
        PlaybackState.objects.filter(user=self.bob).update(status="heard", position=3000)
        content = document([subscription_record(tags=["Talk"])], [entry_record()])
        summary = self.restore(content, {FEED: podcast()})
        subscription.refresh_from_db()

        self.assertTrue(subscription.paused)
        self.assertEqual([tag.name for tag in subscription.tags.all()], ["Talk"])
        self.assertEqual(self.state().status, PlaybackStatus.HEARD)
        self.assertEqual(summary["entries"], {"restored": 0, "kept": 1, "missing": 0})

    def test_an_unused_state_of_an_existing_subscription_takes_the_documents(self):
        stored = store.store(transfer_feed())
        baker.make(Subscription, user=self.bob, feed=stored.feed)
        give_states()
        summary = self.restore(document([subscription_record()], [entry_record()]), {})

        self.assertEqual((self.state().status, self.state().position), ("in_progress", 120))
        self.assertEqual(summary["entries"]["restored"], 1)

    def test_a_starred_entry_of_a_source_nobody_follows_is_stored_and_starred(self):
        content = document([], [entry_record(favourite=True, status="heard")])
        summary = self.restore(content, {FEED: podcast()})

        self.assertEqual(
            list(self.bob.favourites.values_list("external_id", flat=True)), ["episode-1"]
        )
        self.assertFalse(Subscription.objects.filter(user=self.bob).exists())
        self.assertEqual(self.state().status, PlaybackStatus.HEARD)
        self.assertEqual(summary["entries"]["restored"], 1)

    def test_an_entry_its_feed_no_longer_holds_counts_as_missing(self):
        content = document([subscription_record()], [entry_record(external_id="gone")])
        summary = self.restore(content, {FEED: podcast()})
        self.assertEqual(summary["entries"], {"restored": 0, "kept": 0, "missing": 1})

    def test_a_wanted_entry_its_feed_no_longer_lists_comes_back_through_its_page(self):
        from tests.test_feeds_discovery import CHANNEL_FEED
        from tests.test_item import OTHER_VIDEO, WATCH, youtube_routes

        watch = f"https://www.youtube.com/watch?v={OTHER_VIDEO}"
        older = {
            "feed_url": CHANNEL_FEED,
            "external_id": f"yt:video:{OTHER_VIDEO}",
            "page_url": watch,
        }
        content = document(
            [],
            [
                entry_record(**older, queue=1, status="in_progress", position=30.0, duration=600.0),
                entry_record(
                    **older
                    | {
                        "external_id": "yt:video:gonegonegon",
                        "page_url": "https://www.youtube.com/watch?v=gonegonegon",
                    },
                    status="archived",
                ),
            ],
        )

        summary = self.restore(content, youtube_routes(**{WATCH: "<html></html>"}))
        self.assertEqual(summary["entries"], {"restored": 1, "kept": 0, "missing": 1})

        state = self.state(f"yt:video:{OTHER_VIDEO}")
        self.assertEqual((state.status, state.position), ("in_progress", 30))
        self.assertIsNotNone(state.queue_rank)
        # Outside any subscription it stays in the library through its save.
        self.assertTrue(self.bob.saved.filter(pk=state.entry_id).exists())

    def test_a_djangotv_entry_its_feed_no_longer_lists_comes_back_as_its_youtube_video(self):
        from tests.feed_fixtures import DJANGOTV_FEED_URL, djangotv
        from tests.test_item import DJANGOTV_VIDEO, djangotv_page, youtube_routes

        record = entry_record(
            feed_url=DJANGOTV_FEED_URL,
            external_id=DJANGOTV_VIDEO,
            page_url=DJANGOTV_VIDEO,
            queue=1,
            status="in_progress",
            position=30.0,
            duration=600.0,
        )

        routes = youtube_routes(**{DJANGOTV_VIDEO: djangotv_page("abcdefghijk")})
        content = document([subscription_record(feed_url=DJANGOTV_FEED_URL)], [record])
        summary = self.restore(content, routes | {DJANGOTV_FEED_URL: djangotv()})

        self.assertEqual(summary["entries"], {"restored": 1, "kept": 0, "missing": 0})
        self.assertEqual(self.state("yt:video:abcdefghijk").position, 30)

    def test_two_wanted_entries_of_one_page_each_find_their_own(self):
        from tests.test_feeds_discovery import CHANNEL_FEED
        from tests.test_item import OTHER_VIDEO, WATCH, youtube_routes

        watch = f"https://www.youtube.com/watch?v={OTHER_VIDEO}"
        shared = {"feed_url": CHANNEL_FEED, "page_url": watch, "queue": None}
        content = document(
            [],
            [
                entry_record(**shared, external_id="yt:video:elsewhere00", favourite=True),
                entry_record(**shared, external_id=f"yt:video:{OTHER_VIDEO}", saved=True),
            ],
        )
        summary = self.restore(content, youtube_routes(**{WATCH: "<html></html>"}))

        self.assertEqual(summary["entries"]["missing"], 1)
        self.assertTrue(self.bob.saved.filter(external_id=f"yt:video:{OTHER_VIDEO}").exists())

    def test_preferences_apply_only_to_an_account_with_its_defaults(self):
        self.restore(document(start_view="inbox", locale="de", play_on=False), {})
        self.bob.refresh_from_db()
        self.assertEqual(
            (self.bob.start_view, self.bob.locale, self.bob.play_on), ("inbox", "de", False)
        )

        User.objects.filter(pk=self.bob.pk).update(locale="en")
        self.restore(document(start_view="queue", locale="de"), {})
        self.bob.refresh_from_db()
        self.assertEqual((self.bob.start_view, self.bob.locale), ("inbox", "en"))


def transfer_feed():
    from sikio.feeds.parser import parse

    return parse(podcast(), FEED)


class PageTest(TestCase):
    PAGE = "/subscriptions/library/"

    def setUp(self):
        self.alice = baker.make(User)
        self.client.force_login(self.alice)

    def upload(self, content: bytes):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile("library.json", content, content_type="application/json")
        return self.client.post(self.PAGE, {"file": upload})

    def test_the_download_is_the_accounts_private_document(self):
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url=FEED))
        answer = self.client.get("/library.json")
        self.assertEqual(answer["Cache-Control"], "no-store")
        self.assertIn("attachment", answer["Content-Disposition"])
        self.assertEqual(json.loads(answer.content)["subscriptions"][0]["url"], FEED)

    def test_an_upload_imports_and_reports_the_result(self):
        with serve({FEED: podcast()}), self.captureOnCommitCallbacks(execute=True):
            page = self.upload(document([subscription_record()], [entry_record()]))
        self.assertContains(page, "1 subscription imported")
        self.assertContains(page, "1 item restored")
        self.assertTrue(Subscription.objects.filter(user=self.alice, feed__url=FEED).exists())

    def test_a_refused_file_says_why_and_imports_nothing(self):
        page = self.upload(b'{"format": "other"}')
        self.assertContains(page, "not a Sikio library")
        page = self.upload(document().replace(b'"version": 1', b'"version": 9'))
        self.assertContains(page, "newer version of Sikio")

    def test_a_second_import_waits_for_the_first(self):
        from sikio import tasks

        with (
            mock.patch.object(tasks, "importing", return_value=True),
            mock.patch.object(tasks, "import_library") as task,
        ):
            page = self.upload(document())

        self.assertContains(page, "already running")
        task.enqueue.assert_not_called()

    def test_the_task_sends_its_result_out_of_band(self):
        from django_pg_sse.models import StreamEvent

        from sikio import tasks

        with serve({}), self.captureOnCommitCallbacks(execute=True):
            tasks.import_library.call(self.alice.pk, document().decode(), "de")

        html = StreamEvent.objects.filter(
            topic=f"user:{self.alice.pk}", data__contains="transfer-result"
        ).values_list("data", flat=True)
        self.assertRegex(html[0], r'id="transfer-result"\s+hx-swap-oob="true"')

    def test_the_subscriptions_page_leads_here(self):
        self.assertContains(self.client.get("/subscriptions/"), f'href="{self.PAGE}"')

    def test_a_waiting_import_counts_for_its_account_alone(self):
        from django.test import override_settings

        from sikio import tasks

        backend = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}
        with override_settings(TASKS=backend):
            self.assertFalse(tasks.importing(self.alice.pk))
            tasks.import_library.enqueue(self.alice.pk, document().decode(), "en")
            self.assertTrue(tasks.importing(self.alice.pk))
            self.assertFalse(tasks.importing(self.alice.pk + 1))
