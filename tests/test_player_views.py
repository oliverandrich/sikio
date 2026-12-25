# SPDX-License-Identifier: AGPL-3.0-or-later
import html
import re
import uuid
from urllib.parse import parse_qs, urlsplit

import httpx2
from django.conf import settings
from django.test import Client
from model_bakery import baker

from sikio import library, playback
from sikio.models import (
    Entry,
    Feed,
    FeedKind,
    PlaybackState,
    PlaybackStatus,
    Subscription,
    User,
)
from tests.test_playback import PlaybackTestCase
from tests.utils import feed_server

MEDIA = "https://example.org/one.mp3"


class PlayerViewTestCase(PlaybackTestCase):
    def setUp(self):
        super().setUp()
        Entry.objects.filter(pk=self.one.pk).update(media_url=MEDIA)
        self.client.force_login(self.alice)

    def start(self, entry: Entry | None = None, **fields):
        return self.client.post("/player/start/", {"entry": (entry or self.one).pk, **fields})

    def session(self, entry: Entry | None = None) -> str:
        return str(PlaybackState.objects.get(user=self.alice, entry=entry or self.one).session_id)

    def progress(self, **fields):
        sample = {"entry": self.one.pk, "session": self.session(), "sequence": 1, "position": 30}
        return self.client.post("/player/progress/", sample | fields)


class StartViewTest(PlayerViewTestCase):
    def test_a_start_answers_with_the_dock_of_the_new_session(self):
        page = self.start(position="45")

        self.assertEqual(page.status_code, 200)
        self.assertTemplateUsed(page, "_player.html")
        self.assertContains(page, f'data-session="{self.session()}"')
        self.assertContains(page, 'data-position="45.0"')
        self.assertContains(page, f'src="{MEDIA}"')
        self.assertContains(page, "Episode 1")

    def test_an_invalid_position_starts_at_the_saved_one(self):
        self.state(self.alice, self.one, position=12)
        self.start(position="soon")
        self.assertEqual(self.stored(self.one).position, 12)

    def test_an_entry_out_of_reach_answers_with_a_notice_and_no_state(self):
        other = self.elsewhere()
        page = self.start(other)
        self.assertContains(page, "no longer in your library")
        self.assertFalse(PlaybackState.objects.filter(entry=other).exists())
        self.assertContains(self.client.post("/player/start/", {"entry": "x"}), "no longer")


class DockContentTest(PlayerViewTestCase):
    def test_the_title_links_to_the_queue_while_the_entry_is_queued(self):
        self.assertContains(self.start(), f'href="/queue/{self.one.pk}-episode-1/"')

    def test_the_title_links_to_the_feed_once_the_entry_left_the_queue(self):
        state = playback.start(self.alice, self.one.pk)
        playback.dequeue(self.alice, self.one.pk)
        page = self.client.get("/player/", {"entry": self.one.pk, "session": str(state.session_id)})

        self.assertContains(
            page, f'href="/feeds/{self.feed.pk}-small-hours/{self.one.pk}-episode-1/"'
        )

    def test_the_face_shows_the_position_and_the_time_left(self):
        Entry.objects.filter(pk=self.one.pk).update(duration=3700)
        self.state(self.alice, self.one, position=65.4)
        page = self.start()

        self.assertContains(page, 'max="3700"')
        self.assertContains(page, 'value="65"')
        self.assertContains(page, "1:05")
        self.assertContains(page, "−1:00:35")

    def test_the_measured_duration_wins_over_the_feeds(self):
        Entry.objects.filter(pk=self.one.pk).update(duration=3700)
        self.state(self.alice, self.one, duration=3600.5)
        self.assertContains(self.start(), 'max="3600"')

    def test_without_a_duration_the_time_left_stays_empty(self):
        page = self.start()
        self.assertContains(page, "<span data-audio-left></span>", html=True)
        # The bar ends at the position until the media names its length.
        self.assertContains(page, 'max="0"')

    def test_the_dock_names_its_artwork_for_the_media_session(self):
        Entry.objects.filter(pk=self.one.pk).update(image_url="https://example.org/one.jpg")
        self.assertContains(self.start(), 'data-artwork="/pictures/')


class CueTest(PlayerViewTestCase):
    def seek(self) -> str:
        page = self.client.get(f"/queue/{self.one.pk}/").content.decode()
        found = re.search(r"<input[^>]*data-audio-seek[^>]*>", page)
        assert found is not None, "the detail renders no cue"
        return found[0]

    def test_a_cue_without_a_length_cannot_seek(self):
        self.assertIn("disabled", self.seek())

    def test_a_cue_with_a_length_seeks_and_starts_where_playback_resumes(self):
        Entry.objects.filter(pk=self.one.pk).update(duration=600)
        self.state(self.alice, self.one, position=125, status=PlaybackStatus.IN_PROGRESS)
        seek = self.seek()
        self.assertNotIn("disabled", seek)
        self.assertIn('value="125"', seek)

    def test_each_chapter_plays_from_its_start(self):
        chapters = [{"at": 0, "title": "Opening"}, {"at": 60, "title": "News"}]
        Entry.objects.filter(pk=self.one.pk).update(chapters=chapters)
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertRegex(page.content.decode(), rf'id="item-chapters"\s+data-entry="{self.one.pk}"')
        self.assertContains(page, 'data-chapter-at="60"')

    def test_a_heard_entry_cues_from_the_start(self):
        Entry.objects.filter(pk=self.one.pk).update(duration=600)
        self.state(self.alice, self.one, position=590, status=PlaybackStatus.HEARD)
        self.assertIn('value="0"', self.seek())


class VideoDockTest(PlayerViewTestCase):
    def setUp(self):
        super().setUp()
        Entry.objects.filter(pk=self.one.pk).update(video_id="abc_DEF-123", media_url="")
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)

    def test_a_video_plays_in_youtubes_privacy_embed_at_its_position(self):
        self.state(self.alice, self.one, position=95.7)
        page = self.start()
        embed = re.search(r'<iframe[^>]*src="([^"]+)"', page.content.decode())
        assert embed is not None, "the dock renders no embed"
        url = urlsplit(html.unescape(embed[1]))
        self.assertEqual(
            (url.scheme, url.netloc, url.path),
            ("https", "www.youtube-nocookie.com", "/embed/abc_DEF-123"),
        )

        query = parse_qs(url.query)
        self.assertEqual(query["start"], ["95"])
        self.assertEqual(query["enablejsapi"], ["1"])
        self.assertEqual(query["origin"], [settings.SITE_URL])
        self.assertEqual(query["playsinline"], ["1"])

    def test_a_rejoined_embed_waits_for_a_click(self):
        state = playback.start(self.alice, self.one.pk)
        page = self.client.get("/player/", {"entry": self.one.pk, "session": str(state.session_id)})
        self.assertContains(page, "autoplay=0")
        self.assertContains(self.start(), "autoplay=1")

    def test_the_embed_sends_its_origin_as_referrer(self):
        self.assertContains(self.start(), 'referrerpolicy="strict-origin-when-cross-origin"')

    def test_a_video_has_neither_audio_nor_sikios_controls(self):
        page = self.start()
        self.assertNotContains(page, "<audio")
        self.assertNotContains(page, "data-audio-face")
        self.assertContains(page, "<iframe")

    def test_the_detail_offers_a_video_to_play(self):
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertContains(page, 'id="start-playback"')


class NativeVideoTestCase(PlayerViewTestCase):
    """PeerTube and Mediathek entries play their video in a <video> with Sikio's controls."""

    AUDIO = "https://video.example.org/audio-0.m4a"
    EMBED = "https://video.example.org/videos/embed/abc"
    API = "https://video.example.org/api/v1/videos/abc"
    PLAYLIST = "https://video.example.org/static/streaming-playlists/hls/abc/master.m3u8"
    FILM = "https://media.example.org/film.mp4"

    def kind(self, kind: FeedKind, **fields) -> None:
        Feed.objects.filter(pk=self.feed.pk).update(kind=kind)
        Entry.objects.filter(pk=self.one.pk).update(**{"media_url": "", **fields})

    INSTANCE_AUDIO = "https://video.example.org/static/web-videos/abc-0.mp4"

    def instance(self, answer: httpx2.Response | None = None):
        playlists = [{"playlistUrl": self.PLAYLIST}]
        files = [{"resolution": {"id": 0}, "fileUrl": self.INSTANCE_AUDIO}]
        body = {"streamingPlaylists": playlists, "files": files}
        found = answer or httpx2.Response(200, json=body)
        return feed_server(
            lambda request: found if str(request.url) == self.API else httpx2.Response(404)
        )


class MediathekVideoTest(NativeVideoTestCase):
    def setUp(self):
        super().setUp()
        self.kind(FeedKind.MEDIATHEK, media_url=self.FILM)

    def test_the_dock_plays_the_film_in_a_video_with_sikios_controls(self):
        page = self.start()

        self.assertContains(page, f'data-src="{self.FILM}"')
        self.assertContains(page, "<video")
        self.assertContains(page, "playsinline")
        self.assertContains(page, "data-audio-face")
        self.assertContains(page, "data-audio-fullscreen")
        self.assertNotContains(page, "<audio")
        self.assertNotContains(page, "<iframe")

    def test_a_film_without_an_audio_file_offers_no_sound_only_and_no_views(self):
        page = self.start()
        self.assertNotContains(page, "data-audio-only")
        self.assertNotContains(page, "data-audio-src")
        self.assertNotContains(page, "data-views")

    def test_the_dock_names_hls_js_and_the_failure_text(self):
        page = self.start()
        self.assertContains(page, "data-hls=")
        self.assertContains(page, "vendor/hls.js/hls.min.mjs")
        self.assertContains(page, "This video could not be loaded.")

    def test_the_detail_cue_shows_the_picture_above_sikios_controls(self):
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertContains(page, 'class="video-cue"')
        self.assertContains(page, 'id="audio-cue"')
        self.assertContains(page, 'id="start-playback"')

    def test_an_entry_without_a_film_offers_nothing_to_play(self):
        Entry.objects.filter(pk=self.one.pk).update(media_url="")
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertNotContains(page, 'id="start-playback"')


class PeerTubeVideoTest(NativeVideoTestCase):
    def setUp(self):
        super().setUp()
        self.kind(FeedKind.PEERTUBE, audio_url=self.AUDIO, embed_url=self.EMBED)

    def test_the_dock_plays_the_stream_the_instance_names_now(self):
        with self.instance():
            page = self.start()
        self.assertContains(page, f'data-src="{self.PLAYLIST}"')
        self.assertNotContains(page, "<audio")

    def test_sound_only_plays_the_instances_audio_file_and_views_are_reported(self):
        with self.instance():
            page = self.start()

        self.assertContains(page, f'data-audio-src="{self.INSTANCE_AUDIO}"')
        self.assertContains(page, "data-audio-only")
        self.assertContains(page, 'aria-pressed="false"')
        self.assertContains(page, f'data-views="{self.API}/views"')

    def test_without_an_audio_file_at_the_instance_the_feeds_one_plays(self):
        answer = httpx2.Response(200, json={"streamingPlaylists": [{"playlistUrl": self.PLAYLIST}]})
        with self.instance(answer):
            page = self.start()
        self.assertContains(page, f'data-audio-src="{self.AUDIO}"')

    def test_the_cue_offers_sound_only_disabled(self):
        page = self.client.get(f"/queue/{self.one.pk}/").content.decode()
        button = re.search(r"<button[^>]*data-audio-only[^>]*>", page)
        assert button is not None, "the cue has no sound-only button"
        self.assertIn("disabled", button[0])

    def test_a_rejoined_dock_asks_the_instance_again(self):
        state = playback.start(self.alice, self.one.pk)
        with self.instance():
            page = self.client.get(
                "/player/", {"entry": self.one.pk, "session": str(state.session_id)}
            )

        self.assertContains(page, f'data-src="{self.PLAYLIST}"')

    def test_an_unreachable_instance_answers_with_a_notice_and_starts_nothing(self):
        with self.instance(httpx2.Response(503)):
            page = self.start()
        self.assertContains(page, "This video&#x27;s instance could not be reached.")
        self.assertNotContains(page, 'id="player"')

        # Another device's player of the entry keeps its session.
        started = PlaybackState.objects.filter(entry=self.one, session_id__isnull=False)
        self.assertFalse(started.exists())

    def test_a_malformed_stream_address_answers_with_the_notice(self):
        broken = httpx2.Response(200, json={"streamingPlaylists": [{"playlistUrl": "https://[x/"}]})
        with self.instance(broken):
            page = self.start()
        self.assertContains(page, "This video&#x27;s instance could not be reached.")

    def test_next_starts_nothing_when_the_following_instance_is_unreachable(self):
        Entry.objects.filter(pk=self.two.pk).update(embed_url=self.EMBED)
        self.ranked(self.one, self.two)
        with self.instance():
            self.start()

        fields = {"entry": self.one.pk, "session": self.session()}
        with self.instance(httpx2.Response(503)):
            page = self.client.post("/player/next/", fields)

        self.assertContains(page, "This video&#x27;s instance could not be reached.")
        self.assertIsNone(self.stored(self.one).session_id)
        self.assertIsNone(self.stored(self.two).session_id)

    def test_the_detail_offers_it_to_play_without_asking_the_instance(self):
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertContains(page, 'id="start-playback"')
        self.assertContains(page, 'class="video-cue"')

    def test_an_entry_without_an_embed_offers_nothing_to_play(self):
        Entry.objects.filter(pk=self.one.pk).update(embed_url="")
        page = self.client.get(f"/queue/{self.one.pk}/")
        self.assertNotContains(page, 'id="start-playback"')


class ProgressViewTest(PlayerViewTestCase):
    def setUp(self):
        super().setUp()
        self.start()

    def test_a_sample_is_saved_without_content(self):
        answer = self.progress(duration="3600", ended="false")
        self.assertEqual(answer.status_code, 204)
        state = self.stored(self.one)
        self.assertEqual((state.position, state.duration, state.sequence), (30, 3600, 1))

    def test_an_ended_sample_is_heard(self):
        self.assertEqual(self.progress(ended="true").status_code, 204)
        self.assertEqual(self.stored(self.one).status, PlaybackStatus.HEARD)

    def test_a_late_sample_or_another_session_conflicts(self):
        self.progress(sequence=2)
        self.assertEqual(self.progress(sequence=2).status_code, 409)
        self.assertEqual(self.progress(sequence=3, session=str(uuid.uuid4())).status_code, 409)

    def test_a_session_a_mark_ended_is_gone(self):
        session = self.session()
        playback.mark(self.alice, self.one.pk, PlaybackStatus.HEARD)
        self.assertEqual(self.progress(session=session).status_code, 410)

    def test_invalid_values_are_a_bad_request(self):
        for fields in (
            {"position": "-1"},
            {"position": "nan"},
            {"duration": "0"},
            {"sequence": "0"},
            {"session": "x"},
            {"entry": "x"},
        ):
            with self.subTest(fields):
                self.assertEqual(self.progress(**fields).status_code, 400)

    def test_an_entry_out_of_reach_is_not_found(self):
        other = self.elsewhere()
        self.assertEqual(self.progress(entry=other.pk).status_code, 404)
        self.assertFalse(PlaybackState.objects.filter(entry=other).exists())

    def test_a_beacon_carries_its_csrf_token_in_the_body(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.alice)
        client.get("/inbox/")
        token = client.cookies["csrftoken"].value
        sample = {"entry": self.one.pk, "session": self.session(), "sequence": 1, "position": 9}
        self.assertEqual(client.post("/player/progress/", sample).status_code, 403)

        answer = client.post("/player/progress/", sample | {"csrfmiddlewaretoken": token})
        self.assertEqual(answer.status_code, 204)


class NextViewTest(PlayerViewTestCase):
    def setUp(self):
        super().setUp()
        self.ranked(self.one, self.two)
        self.start()

    def next(self, session: str | None = None, **sample):
        fields = {"entry": self.one.pk, "session": session or self.session()}
        return self.client.post("/player/next/", fields | sample)

    def test_the_last_sample_ends_the_entry_before_the_next_starts(self):
        page = self.next(sequence="1", position="3600", duration="3600", ended="true")
        self.assertEqual(self.stored(self.one).status, PlaybackStatus.HEARD)
        self.assertContains(page, "Episode 2")

    def test_an_invalid_last_sample_still_ends_the_session(self):
        self.next(sequence="1", position="-5")
        self.assertIsNone(self.stored(self.one).session_id)
        self.assertEqual(self.stored(self.one).position, 0)

    def test_the_next_queued_entry_starts_when_play_on_is_set(self):
        session = self.session()
        page = self.next()

        self.assertContains(page, "Episode 2")
        self.assertIsNone(self.stored(self.one).session_id)
        self.assertNotEqual(self.session(self.two), session)
        self.assertContains(page, f'data-session="{self.session(self.two)}"')

    def test_without_play_on_the_dock_empties(self):
        User.objects.filter(pk=self.alice.pk).update(play_on=False)
        page = self.next()
        self.assertNotContains(page, "data-session")
        self.assertIsNone(self.stored(self.one).session_id)
        self.assertIsNone(self.stored(self.two).session_id)

    def test_the_last_entry_empties_the_dock(self):
        playback.dequeue(self.alice, self.two.pk)
        self.assertNotContains(self.next(), "data-session")

    def test_a_stale_session_shows_the_interruption_and_starts_nothing(self):
        stale = self.session()
        playback.start(self.alice, self.one.pk)
        page = self.next(stale)
        self.assertContains(page, "changed in another player")
        self.assertIsNone(self.stored(self.two).session_id)

    def test_after_a_mark_as_new_ended_the_session_the_dock_empties(self):
        ended = self.session()
        playback.mark(self.alice, self.one.pk, PlaybackStatus.NEW)
        page = self.next(ended)

        self.assertNotContains(page, "data-session")
        self.assertNotContains(page, 'id="player-notice"')
        self.assertIsNone(self.stored(self.two).session_id)

    def test_after_a_mark_by_hand_ended_the_session_the_next_entry_starts(self):
        ended = self.session()
        playback.mark(self.alice, self.one.pk, PlaybackStatus.HEARD)
        page = self.next(ended)
        self.assertContains(page, "Episode 2")
        self.assertNotContains(page, 'id="player-notice"')


class CloseViewTest(PlayerViewTestCase):
    def close(self, session: str):
        return self.client.post("/player/close/", {"entry": self.one.pk, "session": session})

    def test_a_close_ends_the_session_and_empties_the_dock(self):
        self.start()
        page = self.close(self.session())
        self.assertNotContains(page, "data-session")
        self.assertIsNone(self.stored(self.one).session_id)

    def test_a_close_saves_its_last_sample(self):
        self.start()
        fields = {"entry": self.one.pk, "session": self.session(), "sequence": 1, "position": 77}
        self.client.post("/player/close/", fields)
        self.assertEqual(self.stored(self.one).position, 77)
        self.assertIsNone(self.stored(self.one).session_id)

    def test_a_stale_close_keeps_the_other_session(self):
        self.start()
        stale = self.session()
        self.start()
        page = self.close(stale)

        self.assertEqual(page.status_code, 200)
        self.assertNotEqual(self.session(), stale)
        self.assertIsNotNone(self.stored(self.one).session_id)


class RejoinViewTest(PlayerViewTestCase):
    def rejoin(self, session: str, **kwargs):
        return self.client.get("/player/", {"entry": self.one.pk, "session": session}, **kwargs)

    def test_the_owning_session_returns_paused_at_its_position(self):
        self.start()
        self.state(self.alice, self.one, position=80)
        page = self.rejoin(self.session())

        self.assertContains(page, f'data-session="{self.session()}"')
        self.assertContains(page, 'data-position="80.0"')
        self.assertContains(page, 'data-sequence="0"')
        self.assertContains(page, "data-paused")

    def test_the_dock_carries_the_stored_sequence(self):
        self.start()
        self.progress(sequence=9)
        self.assertContains(self.rejoin(self.session()), 'data-sequence="9"')

    def test_a_german_page_keeps_a_decimal_point_in_the_position(self):
        self.start()
        self.state(self.alice, self.one, position=80.5)
        page = self.rejoin(self.session(), headers={"Accept-Language": "de"})
        self.assertContains(page, 'data-position="80.5"')

    def test_an_entry_out_of_reach_leaves_the_dock_empty(self):
        self.start()
        session = self.session()
        Subscription.objects.filter(user=self.alice).delete()
        page = self.rejoin(session)

        self.assertNotContains(page, "data-session")
        self.assertNotContains(page, "changed in another player")

    def test_another_session_shows_the_interruption(self):
        self.start()
        page = self.rejoin(str(uuid.uuid4()))
        self.assertContains(page, "changed in another player")
        self.assertNotContains(page, "data-session")

    def test_an_unknown_entry_leaves_the_dock_empty(self):
        page = self.client.get("/player/", {"entry": "x", "session": "y"})
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "data-session")
        self.assertNotContains(page, "changed in another player")


class AccessTest(PlayerViewTestCase):
    def test_the_player_needs_an_account(self):
        self.client.logout()
        self.assertEqual(self.client.get("/player/").status_code, 302)
        for path in ("/player/start/", "/player/progress/", "/player/next/", "/player/close/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path).status_code, 302)

    def test_changes_take_posts_only(self):
        for path in ("/player/start/", "/player/progress/", "/player/next/", "/player/close/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 405)
        self.assertEqual(self.client.post("/player/").status_code, 405)

    def test_another_account_cannot_save_into_a_session(self):
        self.start()
        bob = baker.make(User, username="bobby")
        self.client.force_login(bob)
        self.assertEqual(self.progress().status_code, 404)


class CheckViewTest(PlayerViewTestCase):
    def check(self, entry: Entry | None = None):
        return self.client.get("/player/check/", {"entry": (entry or self.one).pk})

    def test_an_entry_in_the_library_answers_without_content(self):
        self.assertEqual(self.check().status_code, 204)

    def test_an_entry_that_left_the_library_answers_with_the_notice(self):
        subscription = Subscription.objects.get(user=self.alice, feed=self.feed)
        library.unsubscribe(self.alice, subscription.pk)
        page = self.check()
        self.assertContains(page, "no longer in your library")
        self.assertNotContains(page, "data-session")

    def test_a_saved_entry_stays_after_unsubscribing(self):
        self.alice.saved.add(self.one)
        library.unsubscribe(self.alice, Subscription.objects.get(user=self.alice).pk)
        self.assertEqual(self.check().status_code, 204)

    def test_a_deleted_entry_answers_with_the_notice(self):
        pk = self.one.pk
        self.one.delete()
        self.assertContains(self.client.get("/player/check/", {"entry": pk}), "no longer")

    def test_an_invalid_entry_is_a_bad_request(self):
        self.assertEqual(self.client.get("/player/check/", {"entry": "x"}).status_code, 400)
