# SPDX-License-Identifier: AGPL-3.0-or-later
import re
import tempfile
from collections.abc import Iterable
from typing import cast
import time
import wave

import httpx2
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles.handlers import ASGIStaticFilesHandler
from django.http import FileResponse, HttpRequest, HttpResponse, StreamingHttpResponse
from django.templatetags.static import static
from django.test import override_settings
from model_bakery import baker
from playwright.sync_api import FloatRect, ViewportSize, expect

from sikio import library, playback
from sikio.models import Entry, Feed, FeedKind, PlaybackState, Subscription
from tests.test_browser_library import LibraryBrowserTestCase
from tests.utils import feed_server, give_states

WIDE = ViewportSize(width=1280, height=800)
PHONE = ViewportSize(width=390, height=844)
SECONDS = 4
MEDIA = tempfile.mkdtemp(prefix="sikio-media-")
VIDEO = Path(__file__).parent / "fixtures" / "video"


def write_silence(path: Path) -> None:
    """A short silent WAV file, which Chromium plays without a codec of its own."""

    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(1)
        sound.setframerate(8000)
        sound.writeframes(b"\x80" * 8000 * SECONDS)


write_silence(Path(MEDIA) / "silence.wav")


def byte_range(content: bytes, asked: str) -> tuple[int, dict[str, str], bytes]:
    """The status, headers and body of an answer to a Range header, or to none."""

    start, end = 0, len(content) - 1
    partial = asked.startswith("bytes=")
    if partial:
        first, _, last = asked.removeprefix("bytes=").partition("-")
        start, end = int(first or 0), min(int(last or end), end)

    headers = {"Accept-Ranges": "bytes"}
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{len(content)}"

    return (206 if partial else 200), headers, content[start : end + 1]


class RangeHandler(ASGIStaticFilesHandler):
    """Answers byte ranges for media files, which Chromium needs to seek.

    Django's static file view sends the whole file; podcast hosts answer ranges.
    """

    def serve(self, request: HttpRequest) -> HttpResponse | FileResponse:
        response = super().serve(request)
        if not request.path.endswith(".wav") or not isinstance(response, StreamingHttpResponse):
            return response

        content = b"".join(cast(Iterable[bytes], response.streaming_content))
        status, headers, body = byte_range(content, request.headers.get("Range", ""))
        ranged = HttpResponse(body, status=status, content_type="audio/wav")
        for name, value in headers.items():
            ranged[name] = value

        return ranged


@override_settings(STATICFILES_DIRS=[*settings.STATICFILES_DIRS, MEDIA])
class PlayerBrowserTestCase(LibraryBrowserTestCase):
    """Two queued episodes of a silent WAV file, on a wide screen."""

    static_handler = RangeHandler

    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(WIDE)
        media = f"{self.live_server_url}{static('silence.wav')}"
        self.one, self.two = (
            baker.make(Entry, feed=self.feed, title=title, media_url=media)
            for title in ("Episode one", "Episode two")
        )

        give_states()
        for rank, entry in enumerate((self.one, self.two), 1):
            PlaybackState.objects.filter(user=self.user, entry=entry).update(queue_rank=rank)

    def stored(self, entry: Entry) -> PlaybackState:
        return PlaybackState.objects.get(user=self.user, entry=entry)

    def played_past(self, seconds: float, media: str = "audio") -> None:
        """Waits for the media's position, which a fixed wait under load may not reach."""

        self.page.wait_for_function(
            f"() => document.querySelector('#player {media}').currentTime > {seconds}"
        )

    def play(self, entry: Entry) -> None:
        self.page.goto(self.url(f"/queue/{entry.pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

    def box(self, selector: str) -> FloatRect:
        box = self.page.locator(selector).bounding_box()
        assert box is not None, f"{selector} has no box"
        return box

    def pause(self) -> None:
        # Waits for the paused entry's player alone. The pause can move the dock on to the next
        # entry, which plays before a slow poll and would hold the wait until it ends.
        player = self.page.locator("#player")
        entry = player.get_attribute("data-entry")
        player.locator("[data-player-toggle]:visible").first.click()
        expect(
            self.page.locator(f"#player[data-entry='{entry}'][data-playing]")
        ).not_to_be_attached()


class PlayerBrowserTest(PlayerBrowserTestCase):
    def test_a_click_plays_the_entry_and_a_pause_saves_its_position(self):
        self.play(self.one)
        expect(self.page.locator("#player")).to_contain_text("Episode one")

        dock = self.page.locator("#player-dock")
        self.assertEqual(dock.evaluate("dock => getComputedStyle(dock).position"), "fixed")

        self.played_past(0.3)
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > 0.3)
        self.assertIsNotNone(self.stored(self.one).session_id)

    def assert_link_keeps_the_audio_playing(self, link: str, path: str) -> None:
        self.play(self.one)
        self.page.evaluate("document.querySelector('#player audio').dataset.mark = 'kept'")
        self.page.locator(link).first.click()
        expect(self.page).to_have_url(self.url(path))
        audio = self.page.locator("#player audio[data-mark=kept]")
        expect(audio).to_be_attached()
        self.assertFalse(audio.evaluate("audio => audio.paused"))

    def test_navigation_keeps_the_audio_playing(self):
        self.assert_link_keeps_the_audio_playing("#page-content a[href='/inbox/']", "/inbox/")

    def test_the_add_button_keeps_the_audio_playing(self):
        self.assert_link_keeps_the_audio_playing("#sidebar-add", "/add/")

    def test_a_reload_brings_the_dock_back_paused_at_its_position(self):
        self.play(self.one)
        self.played_past(0.8)
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > 0.8)
        session = str(self.stored(self.one).session_id)
        self.page.reload()
        player = self.page.locator("#player[data-paused]")
        expect(player).to_have_attribute("data-session", session)

        audio = player.locator("audio")
        self.assertTrue(audio.evaluate("audio => audio.paused"))
        self.assertGreater(audio.evaluate("audio => audio.currentTime"), 0.8)

    def test_leaving_the_page_saves_the_position_reached(self):
        self.play(self.one)
        self.page.wait_for_function(
            "() => document.querySelector('#player audio').currentTime > 1.2"
        )
        self.page.goto(self.url("/inbox/"))
        self.eventually(lambda: self.stored(self.one).position > 1)

    def test_a_rejoined_player_saves_on_without_a_conflict(self):
        self.play(self.one)
        self.page.wait_for_timeout(300)
        self.pause()
        self.eventually(lambda: self.stored(self.one).sequence > 0)
        self.page.reload()
        expect(self.page.locator("#player[data-paused]")).to_be_attached()

        self.page.locator("#player [data-player-toggle]:visible").first.click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        before = self.stored(self.one).position
        self.played_past(before)
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > before)
        expect(self.page.locator("[data-player-notice]")).to_be_empty()

    def test_the_end_saves_the_entry_as_heard_and_plays_the_next(self):
        self.play(self.one)

        # Playing can start before the metadata arrive; the duration is NaN until then.
        self.page.wait_for_function(
            "Number.isFinite(document.querySelector('#player audio')?.duration)"
        )
        self.page.evaluate(
            "const audio = document.querySelector('#player audio');"
            "audio.currentTime = audio.duration - 0.3"
        )

        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertEqual(self.stored(self.one).status, "heard")
        self.assertIsNone(self.stored(self.one).session_id)

    def test_closing_ends_the_session_and_a_reload_keeps_the_dock_empty(self):
        self.play(self.one)
        self.page.locator("[data-player-close]").click()
        expect(self.page.locator("#player")).not_to_be_attached()

        self.eventually(lambda: self.stored(self.one).session_id is None)
        self.page.reload()
        self.page.wait_for_timeout(500)
        expect(self.page.locator("#player")).not_to_be_attached()

    def test_another_player_taking_over_stops_this_one_with_a_notice(self):
        self.play(self.one)
        playback.start(self.user, self.one.pk)
        self.pause()
        expect(self.page.locator("[data-player-notice]")).to_contain_text("another player")

        # The pinned player hides its heading with the close button; the compact window shows it.
        self.page.locator(f"#play-{self.two.pk}").click()
        self.page.locator("[data-player-close]").click()
        expect(self.page.locator("#player")).not_to_be_attached()
        # The other player keeps its session.
        self.assertIsNotNone(self.stored(self.one).session_id)

    def test_the_play_button_of_the_entry_in_the_dock_resumes_it(self):
        self.play(self.one)
        self.pause()
        session = self.page.locator("#player").get_attribute("data-session")

        # A pinned player hides the button; a click before the placement runs still resumes.
        self.page.locator("#start-playback").dispatch_event("click")

        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertEqual(self.page.locator("#player").get_attribute("data-session"), session)

    def test_starting_another_entry_ends_the_first_session(self):
        self.play(self.one)
        self.page.goto(self.url(f"/queue/{self.two.pk}/"))
        # A full load leaves the dock; the paused player comes back first.
        expect(self.page.locator("#player[data-paused]")).to_be_attached()

        self.page.locator("#start-playback").click()
        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        self.eventually(lambda: self.stored(self.one).session_id is None)


class LiveDockBrowserTest(PlayerBrowserTestCase):
    """The dock follows changes made elsewhere through the account's stream, without a save."""

    def play(self, entry: Entry) -> None:
        super().play(entry)
        self.wait_for_stream(self.user.pk)
        self.pause()
        self.eventually(lambda: self.stored(entry).sequence > 0)

        # A late save would learn of the change through its 409; only the stream may tell it.
        self.page.route("**/player/progress/", lambda route: route.abort())

    def test_a_late_extension_script_still_opens_the_stream(self):
        self.page.route("**/hx-sse.min.js", lambda route: (time.sleep(0.5), route.continue_()))
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        self.wait_for_stream(self.user.pk)

    def test_another_player_taking_over_interrupts_this_one_at_once(self):
        self.play(self.one)
        playback.start(self.user, self.one.pk)
        expect(self.page.locator("[data-player-notice]")).to_contain_text("another player")

    def test_a_mark_by_hand_elsewhere_plays_the_next_entry(self):
        self.play(self.one)
        playback.mark(self.user, self.one.pk, "heard")
        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        self.assertIsNotNone(self.stored(self.two).session_id)

    def test_without_the_stream_a_save_after_a_mark_plays_the_next_entry(self):
        self.page.route("**/events/**", lambda route: route.abort())
        PlayerBrowserTestCase.play(self, self.one)
        playback.mark(self.user, self.one.pk, "heard")
        self.pause()

        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        expect(self.page.locator("[data-player-notice]")).to_be_empty()

    def test_unsubscribing_elsewhere_stops_the_dock_with_a_notice(self):
        self.play(self.one)
        library.unsubscribe(self.user, Subscription.objects.get(user=self.user).pk)
        expect(self.page.locator("#player-notice")).to_contain_text("no longer in your library")
        expect(self.page.locator("#player")).not_to_be_attached()

    def test_a_saved_entry_plays_on_after_unsubscribing(self):
        self.user.saved.add(self.one)
        self.play(self.one)

        # The check after the change answers without content.
        with self.page.expect_response("**/player/check/**") as answer:
            library.unsubscribe(self.user, Subscription.objects.get(user=self.user).pk)

        self.assertEqual(answer.value.status, 204)
        expect(self.page.locator("#player")).to_be_attached()
        expect(self.page.locator("#player-notice")).not_to_be_attached()

    def test_marking_the_entry_new_elsewhere_closes_the_dock(self):
        self.play(self.one)
        playback.mark(self.user, self.one.pk, "new")
        expect(self.page.locator("#player")).not_to_be_attached()


class ControlsBrowserTest(PlayerBrowserTestCase):
    def audio(self, script: str):
        return self.page.locator("#player audio").evaluate(script)

    def test_the_seek_bar_moves_the_audio_and_saves_the_position(self):
        self.play(self.one)
        self.pause()
        self.page.locator("#player [data-audio-seek]").evaluate(
            "seek => { seek.value = '2'; seek.dispatchEvent(new Event('change')) }"
        )

        self.assertAlmostEqual(self.audio("audio => audio.currentTime"), 2, delta=0.1)
        expect(self.page.locator("#player [data-audio-elapsed]")).to_have_text("0:02")
        expect(self.page.locator("#player [data-audio-left]")).to_have_text("−0:02")
        self.eventually(lambda: abs(self.stored(self.one).position - 2) < 0.1)

    def test_a_skip_back_stops_at_the_start(self):
        self.play(self.one)
        self.pause()
        self.audio("audio => { audio.currentTime = 3 }")
        self.page.locator("#player [data-audio-skip='-15']").click()
        self.assertEqual(self.audio("audio => audio.currentTime"), 0)

    def test_the_speed_steps_and_carries_over_to_the_next_player(self):
        self.play(self.one)
        speed = self.page.locator("#player [data-audio-speed]")
        expect(speed).to_have_text("1×")

        speed.click()
        expect(speed).to_have_text("1.25×")
        self.assertEqual(self.audio("audio => audio.playbackRate"), 1.25)

        self.page.goto(self.url(f"/queue/{self.two.pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        expect(self.page.locator("#player [data-audio-speed]")).to_have_text("1.25×")
        self.assertEqual(self.audio("audio => audio.playbackRate"), 1.25)

    def test_the_system_knows_what_plays(self):
        self.play(self.one)
        info = self.page.evaluate(
            "() => { const m = navigator.mediaSession.metadata;"
            " return [m.title, m.artist, m.artwork[0].src] }"
        )
        self.assertEqual(info[:2], ["Episode one", "Small Hours"])
        self.assertIn("/pictures/", info[2])

        self.page.locator("[data-player-close]").click()
        expect(self.page.locator("#player")).not_to_be_attached()
        self.assertIsNone(self.page.evaluate("() => navigator.mediaSession.metadata"))


class PhoneDockBrowserTest(PlayerBrowserTestCase):
    def setUp(self):
        super().setUp()
        self.page.set_viewport_size(PHONE)

    def play(self, entry: Entry) -> None:
        """Plays the entry, then goes back to the list, where the player is the capsule."""

        super().play(entry)
        self.page.locator("#item-back").click()
        expect(self.page.locator("#player[data-place=floating]")).to_be_attached()

    def test_the_capsule_spans_the_bottom_with_its_controls_hidden(self):
        self.play(self.one)
        dock, add = self.box("#player"), self.box("#add-button")

        self.assertAlmostEqual(dock["y"] + dock["height"], PHONE["height"] - 8, delta=1)
        # The add button floats above the capsule.
        self.assertLessEqual(add["y"] + add["height"], dock["y"])
        self.assertAlmostEqual(dock["x"], 8, delta=1)
        self.assertAlmostEqual(dock["width"], 390 - 16, delta=1)
        expect(self.page.locator("#player .audio-face")).to_be_hidden()
        expect(self.page.locator("#capsule-play")).to_be_visible()

    def test_the_page_makes_room_for_the_capsule_and_the_add_button(self):
        self.play(self.one)
        add = self.box("#add-button")
        padding = self.page.locator("#page-content").evaluate(
            "page => parseFloat(getComputedStyle(page).paddingBottom)"
        )

        # The page's end scrolls above the capsule and the add button.
        self.assertGreaterEqual(padding, PHONE["height"] - add["y"])


# A stand-in for the IFrame API: window.__yt is the player, which a test moves by hand.
FAKE_API = """
window.YT = {
  Player: class {
    constructor(element, { events }) {
      window.__yt = this;
      this.events = events;
      this.time = 0;
      this.state = -1;
      setTimeout(() => events.onReady({ target: this }), 0);
    }
    getCurrentTime() { return this.time; }
    getDuration() { return 600; }
    getPlayerState() { return this.state; }
    getPlaybackRate() { return 1; }
    isMuted() { return Boolean(this.muted); }
    mute() { this.muted = true; }
    unMute() { this.muted = false; }
    setPlaybackRate() {}
    playVideo() { this.set(1); }
    pauseVideo() { this.set(2); }
    seekTo(seconds) { this.time = seconds; }
    set(state) { this.state = state; this.events.onStateChange({ data: state }); }
    fail(code) { this.events.onError({ data: code }); }
  },
};
window.onYouTubeIframeAPIReady();
"""


class YouTubeBrowserTest(PlayerBrowserTestCase):
    def setUp(self):
        super().setUp()
        Feed.objects.filter(pk=self.feed.pk).update(kind=FeedKind.YOUTUBE)
        Entry.objects.filter(pk=self.one.pk).update(video_id="abc_DEF-123", media_url="")
        self.embeds = 0

        def embed(route):
            self.embeds += 1
            route.fulfill(content_type="text/html", body="<!doctype html><title>video</title>")

        self.page.route(
            "https://www.youtube.com/iframe_api",
            lambda route: route.fulfill(content_type="text/javascript", body=FAKE_API),
        )
        self.page.route("https://www.youtube-nocookie.com/**", embed)

        # The picture view asks YouTube for the thumbnail; the stub has none.
        pictures = feed_server(lambda request: httpx2.Response(404))
        pictures.start()
        self.addCleanup(pictures.stop)

    def start(self) -> None:
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player iframe")).to_be_attached()
        self.page.wait_for_function("() => window.__yt && window.__yt.getCurrentTime")

    def youtube(self, script: str) -> None:
        self.page.evaluate(f"() => window.__yt.{script}")

    def test_a_pause_in_the_embed_saves_its_position(self):
        self.start()
        self.youtube("set(1)")
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        self.page.evaluate("() => { window.__yt.time = 42 }")
        self.youtube("set(2)")
        self.eventually(lambda: self.stored(self.one).position == 42)
        self.assertEqual(self.stored(self.one).duration, 600)

    def test_on_a_phone_the_capsule_shows_the_video_and_plays_it(self):
        self.page.set_viewport_size(PHONE)
        self.start()
        self.page.locator("#item-back").click()
        expect(self.page.locator("#player[data-place=floating] iframe")).to_be_visible()

        self.page.locator("#capsule-play").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        self.page.locator("#capsule-play").click()
        expect(self.page.locator("#player[data-playing]")).not_to_be_attached()

    def test_the_end_of_a_video_plays_the_next_entry(self):
        self.start()
        self.youtube("set(1)")
        self.page.evaluate("() => { window.__yt.time = 600 }")
        self.youtube("set(0)")

        expect(self.page.locator(f"#player[data-entry='{self.two.pk}']")).to_be_attached()
        self.assertEqual(self.stored(self.one).status, "heard")

    def test_navigation_keeps_the_embed_without_loading_it_again(self):
        self.start()
        self.page.locator("#page-content a[href='/inbox/']").first.click()
        expect(self.page).to_have_url(self.url("/inbox/"))
        expect(self.page.locator("#player iframe")).to_be_attached()
        self.assertEqual(self.embeds, 1)

    def test_the_detail_shows_the_videos_picture_until_it_plays_in_its_place(self):
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        cue = self.box(".video-cue")
        self.assertAlmostEqual(cue["height"], cue["width"] * 9 / 16, delta=1)

        self.page.locator(".video-cue").click()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        video = self.box("#player .player-video")
        for side in ("x", "y", "width", "height"):
            self.assertAlmostEqual(video[side], cue[side], delta=1, msg=side)

    def test_a_stuck_video_shrinks_while_its_slot_keeps_the_notes_in_place(self):
        Entry.objects.filter(pk=self.one.pk).update(description="<p>Notes.</p>" * 400)
        self.page.set_viewport_size(ViewportSize(width=1280, height=500))
        self.start()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        full = self.box("#player-slot")["height"]
        self.page.locator("#item-detail").evaluate("detail => { detail.scrollTop = 3000 }")
        expect(self.page.locator("#player[data-stuck]")).to_be_attached()

        self.page.wait_for_timeout(200)
        player, video = self.box("#player"), self.box("#player .player-video")
        self.assertLess(player["height"], full - 20)
        # Centred on black, as in Sikio's Elixir version.
        self.assertAlmostEqual(
            video["x"] + video["width"] / 2, player["x"] + player["width"] / 2, delta=1
        )

        background = self.page.locator("#player").evaluate(
            "p => getComputedStyle(p).backgroundColor"
        )
        self.assertEqual(background, "rgb(0, 0, 0)")

        slot = self.page.locator("#player-slot").evaluate("slot => slot.offsetHeight")
        self.assertAlmostEqual(slot, full, delta=1)

    def test_changing_places_keeps_the_embed_without_loading_it_again(self):
        self.start()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        self.page.evaluate(
            "() => { document.querySelector('#player iframe').dataset.mark = 'kept' }"
        )
        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()

        self.page.locator(f"#play-{self.one.pk}").click()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()
        expect(self.page.locator("#player iframe[data-mark=kept]")).to_be_attached()
        self.assertEqual(self.embeds, 1)

    def test_x_fills_the_screen_and_u_turns_the_sound_off(self):
        self.start()
        self.page.locator("h2").first.click()
        self.page.keyboard.press("x")
        self.page.wait_for_function("() => document.fullscreenElement?.tagName === 'IFRAME'")
        self.page.keyboard.press("Escape")
        self.page.keyboard.press("u")

        self.assertTrue(self.page.evaluate("() => window.__yt.isMuted()"))

    def test_a_refused_video_shows_its_notice(self):
        self.start()
        self.youtube("fail(150)")
        expect(self.page.locator("[data-player-notice]")).to_contain_text("outside YouTube")

    def test_a_failed_player_load_shows_a_notice(self):
        self.page.unroute("https://www.youtube.com/iframe_api")
        self.page.route("https://www.youtube.com/iframe_api", lambda route: route.abort())
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator("[data-player-notice]")).to_contain_text("did not load")

    def start_silent(self):
        """Starts an embed whose API stays silent; returns the empty notice."""

        silent = FAKE_API.replace("setTimeout(() => events.onReady({ target: this }), 0);", "")
        self.page.unroute("https://www.youtube.com/iframe_api")
        self.page.route(
            "https://www.youtube.com/iframe_api",
            lambda route: route.fulfill(content_type="text/javascript", body=silent),
        )

        self.page.clock.install()
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        self.page.locator("#start-playback").click()
        self.page.wait_for_function("() => window.__yt")
        notice = self.page.locator("[data-player-notice]")
        expect(notice).to_be_empty()
        return notice

    def wait_in_vain(self, notice) -> None:
        self.page.clock.fast_forward(16_000)
        expect(notice).to_contain_text("SITE_URL")

    def test_an_embed_that_never_gets_ready_shows_a_notice(self):
        # As with an `origin` that does not match the page: the embed plays, the API stays silent.
        self.wait_in_vain(self.start_silent())

    def test_an_embed_that_gets_ready_late_takes_its_notice_back(self):
        notice = self.start_silent()
        self.wait_in_vain(notice)
        self.youtube("events.onReady({ target: window.__yt })")
        expect(notice).to_be_empty()

    def test_an_embed_that_gets_ready_late_keeps_another_notice(self):
        notice = self.start_silent()
        self.wait_in_vain(notice)
        self.youtube("fail(150)")
        self.youtube("events.onReady({ target: window.__yt })")
        expect(notice).to_contain_text("outside YouTube")

    def test_a_slow_embed_keeps_the_notice_of_a_takeover(self):
        notice = self.start_silent()
        stale = self.page.locator("#player").get_attribute("data-stale")
        assert stale

        # What interrupt() shows when another player took the session over.
        notice.evaluate("(element, text) => { element.textContent = text; }", stale)
        self.page.clock.fast_forward(16_000)
        expect(notice).to_have_text(stale)

        self.youtube("events.onReady({ target: window.__yt })")
        expect(notice).to_have_text(stale)


class NativeVideoBrowserTest(PlayerBrowserTestCase):
    """Video of the kinds in NATIVE_VIDEO_KINDS, from VP9 files in tests/fixtures/video.

    Playwright's Chromium has no H.264 decoder. The routes answer the publishers' HTTPS hosts.
    """

    EMBED = "https://video.example.org/videos/embed/abc"
    API = "https://video.example.org/api/v1/videos/abc"
    PLAYLIST = "https://video.example.org/hls/media.m3u8"
    FILM = "https://media.example.org/film.mp4"
    SOUND = "https://video.example.org/static/web-videos/abc-0.wav"

    def setUp(self):
        super().setUp()
        self.page.route("https://video.example.org/hls/**", self.fixture)
        self.page.route(self.FILM, self.fixture)
        self.page.route(self.SOUND, self.sound)
        self.views: list[dict] = []
        self.page.route(f"{self.API}/views", self.count_view)

    def sound(self, route) -> None:
        """The silent WAV file in byte ranges, which Chromium needs to seek."""

        content = (Path(MEDIA) / "silence.wav").read_bytes()
        status, headers, body = byte_range(content, route.request.headers.get("range", ""))
        route.fulfill(status=status, headers={**headers, "Content-Type": "audio/wav"}, body=body)

    def count_view(self, route) -> None:
        request = route.request
        self.views.append(
            {"body": request.post_data_json, "credentials": "cookie" in request.headers}
        )
        route.fulfill(status=204)

    def fixture(self, route) -> None:
        name = route.request.url.split(".org/", 1)[1]
        route.fulfill(path=VIDEO / name)

    def as_kind(self, kind: FeedKind, **fields) -> None:
        Feed.objects.filter(pk=self.feed.pk).update(kind=kind)
        Entry.objects.filter(pk=self.one.pk).update(**{"media_url": "", **fields})

    def instance(self):
        playlists = [{"playlistUrl": self.PLAYLIST}]
        files = [{"resolution": {"id": 0}, "fileUrl": self.SOUND}]
        answer = httpx2.Response(200, json={"streamingPlaylists": playlists, "files": files})
        return feed_server(
            lambda request: answer if str(request.url) == self.API else httpx2.Response(404)
        )

    def video(self, script: str):
        return self.page.locator("#player video").evaluate(script)

    def test_a_mediathek_film_plays_in_the_video_and_saves_its_position(self):
        self.plays_film(FeedKind.MEDIATHEK)

    def test_a_talk_of_media_ccc_de_plays_in_the_video_and_saves_its_position(self):
        self.plays_film(FeedKind.CCC)

    def plays_film(self, kind: FeedKind) -> None:
        self.as_kind(kind, media_url=self.FILM)
        # A talk's start asks the API for its files; without an answer the stored one plays.
        with feed_server(lambda request: httpx2.Response(404)):
            self.play(self.one)

        self.assertEqual(self.video("video => video.currentSrc"), self.FILM)
        self.eventually(lambda: self.video("video => video.videoWidth") == 64)
        self.played_past(0.3, "video")
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > 0.3)

    def test_a_peertube_stream_plays_through_hls_js_from_the_saved_position(self):
        self.as_kind(FeedKind.PEERTUBE, embed_url=self.EMBED)
        PlaybackState.objects.filter(user=self.user, entry=self.one).update(position=2.5)
        with self.instance():
            self.play(self.one)

        # The player shows as playing before hls.js, loaded on first use, sets the source.
        self.eventually(lambda: self.video("video => video.currentSrc").startswith("blob:"))
        self.eventually(lambda: self.video("video => video.videoWidth") == 64)
        # From the start it would take 2.4 s of playback to get there.
        self.eventually(lambda: self.video("video => video.currentTime") > 2.4, seconds=1.5)

    def test_sound_only_plays_on_at_the_same_place_and_speed_and_back(self):
        self.as_kind(FeedKind.PEERTUBE, embed_url=self.EMBED)
        with self.instance():
            self.play(self.one)

        self.eventually(lambda: self.video("video => video.currentTime") > 2)
        self.page.locator("#player [data-audio-speed]").click()
        rate = self.video("video => video.playbackRate")
        self.assertNotEqual(rate, 1)

        sound_only = self.page.locator("#player [data-audio-only]")
        at = self.video("video => video.currentTime")
        sound_only.click()
        expect(sound_only).to_have_attribute("aria-pressed", "true")
        expect(self.page.locator("#player [data-audio-fullscreen]")).to_be_disabled()

        audio = self.page.locator("#player audio")
        self.eventually(lambda: audio.evaluate("audio => audio.currentSrc") == self.SOUND)
        self.eventually(lambda: audio.evaluate("audio => !audio.paused"))
        # The audio starts where the video was, not at its own start.
        self.assertGreater(audio.evaluate("audio => audio.currentTime"), at - 0.2)
        self.assertEqual(audio.evaluate("audio => audio.playbackRate"), rate)
        self.assertTrue(self.video("video => video.paused"))
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        sound_only.click()
        expect(audio).not_to_be_attached()
        expect(sound_only).to_have_attribute("aria-pressed", "false")
        self.eventually(lambda: self.video("video => !video.paused"))

    def test_another_start_saves_the_place_of_the_sound(self):
        self.as_kind(FeedKind.PEERTUBE, embed_url=self.EMBED)
        with self.instance():
            self.play(self.one)

        self.eventually(lambda: self.video("video => video.currentTime") > 0.5)
        self.page.locator("#player [data-audio-only]").click()
        audio = self.page.locator("#player audio")
        self.eventually(lambda: audio.evaluate("audio => !audio.paused"))
        audio.evaluate("audio => { audio.currentTime = 2.5 }")
        self.pause()
        self.eventually(lambda: self.stored(self.one).position >= 2.4)

        Entry.objects.filter(pk=self.two.pk).update(embed_url=self.EMBED)
        self.page.locator(f"#play-{self.two.pk}").click()
        with self.instance():
            self.page.locator("#start-playback").click()
            expect(self.page.locator("#player")).to_contain_text("Episode two")

        # The close sample of the replaced dock must not carry the video's place of the switch.
        self.eventually(lambda: self.stored(self.one).session_id is None)
        self.assertGreaterEqual(self.stored(self.one).position, 2.4)

    def test_a_playing_peertube_video_reports_views_without_credentials(self):
        self.as_kind(FeedKind.PEERTUBE, embed_url=self.EMBED)
        with self.instance():
            self.play(self.one)

        self.eventually(lambda: bool(self.views))
        view = self.views[0]
        self.assertFalse(view["credentials"])
        self.assertEqual(set(view["body"]), {"currentTime", "sessionId"})

    def test_the_dock_shows_the_video_above_sikios_controls(self):
        self.as_kind(FeedKind.MEDIATHEK, media_url=self.FILM)
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        cue = self.box("#player-slot .video-cue")
        self.assertLess(cue["y"], self.box("#audio-cue")["y"])

        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        video, face = self.box("#player video"), self.box("#player [data-audio-face]")
        self.assertAlmostEqual(video["width"] / video["height"], 16 / 9, delta=0.05)
        self.assertGreaterEqual(face["y"], video["y"] + video["height"] - 1)
        self.assertFalse(self.video("video => video.controls"))

    def test_the_compact_window_shows_the_video_above_play_seek_and_full_screen(self):
        self.as_kind(FeedKind.MEDIATHEK, media_url=self.FILM)
        self.play(self.one)
        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()

        video = self.box("#player video")
        self.assertAlmostEqual(video["width"] / video["height"], 16 / 9, delta=0.05)

        play, button = (
            self.box("#player .audio-play"),
            self.box("#player [data-audio-fullscreen]"),
        )
        self.assertGreater(play["y"], video["y"] + video["height"])
        self.assertAlmostEqual(
            play["y"] + play["height"] / 2, button["y"] + button["height"] / 2, delta=2
        )
        self.assertGreater(button["x"], play["x"])

    def test_on_a_phone_the_capsule_shows_the_video(self):
        self.as_kind(FeedKind.MEDIATHEK, media_url=self.FILM)
        self.page.set_viewport_size(PHONE)
        self.play(self.one)
        self.page.locator("#item-back").click()
        expect(self.page.locator("#player[data-place=floating] video")).to_be_visible()

        video = self.box("#player video")
        self.assertEqual((round(video["width"]), round(video["height"])), (96, 54))
        expect(self.page.locator("#player [data-audio-face]")).to_be_hidden()

    def full_screen(self) -> str | None:
        # The policy admits no eval, so wait_for_function cannot take an expression.
        return self.page.evaluate("() => document.fullscreenElement?.tagName ?? null")

    def test_x_shows_the_video_full_screen_with_the_browsers_controls(self):
        self.as_kind(FeedKind.MEDIATHEK, media_url=self.FILM)
        self.play(self.one)
        self.page.keyboard.press("x")
        self.eventually(lambda: self.full_screen() == "VIDEO")
        # fullscreenchange, which turns the controls on, may follow fullscreenElement.
        self.eventually(lambda: self.video("video => video.controls"))
        self.page.evaluate("() => document.exitFullscreen()")
        self.eventually(lambda: not self.video("video => video.controls"))
        self.assertIsNone(self.full_screen())

        self.page.locator("#player [data-audio-fullscreen]").click()
        self.eventually(lambda: self.full_screen() == "VIDEO")

    def test_a_stream_that_fails_says_so(self):
        self.page.unroute("https://video.example.org/hls/**")
        self.page.route("https://video.example.org/hls/**", lambda route: route.fulfill(status=404))
        self.as_kind(FeedKind.PEERTUBE, embed_url=self.EMBED)
        with self.instance():
            self.page.goto(self.url(f"/queue/{self.one.pk}/"))
            self.page.locator("#start-playback").click()
            expect(self.page.locator("#player [data-player-notice]")).to_contain_text(
                "This video could not be loaded."
            )


class PlacementBrowserTest(PlayerBrowserTestCase):
    def test_the_detail_of_the_playing_entry_pins_the_player_over_its_slot(self):
        self.play(self.one)
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        player, slot = self.box("#player"), self.box("#player-slot")
        for side in ("x", "y", "width"):
            self.assertAlmostEqual(player[side], slot[side], delta=1, msg=side)
        self.assertAlmostEqual(player["height"], slot["height"], delta=1)

        # The slot spans the card from edge to edge.
        card = self.box("#item-detail article")
        self.assertAlmostEqual(slot["x"], card["x"], delta=1)
        self.assertAlmostEqual(slot["width"], card["width"], delta=1)
        expect(self.page.locator("#start-playback")).to_be_hidden()
        expect(self.page.locator("[data-player-heading]")).to_be_hidden()

    def test_the_detail_menu_opens_over_the_pinned_player(self):
        self.play(self.one)
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        self.page.locator("#item-more summary").click()
        menu = self.page.locator("#item-more > div")
        expect(menu).to_be_visible()

        box, player = self.box("#item-more > div"), self.box("#player")
        # A point of the menu over the player.
        x = box["x"] + box["width"] / 2
        y = max(box["y"], player["y"]) + 4
        self.assertLess(y, box["y"] + box["height"], "the menu does not reach the player")

        on_top = menu.evaluate("(m, [x, y]) => m.contains(document.elementFromPoint(x, y))", [x, y])
        self.assertTrue(on_top)

    def test_the_capsule_controls_stay_in_the_capsule(self):
        self.play(self.one)
        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()

        self.page.wait_for_timeout(300)
        for part in ("#capsule-play", "#capsule-art", "[data-player-progress]"):
            display = self.page.locator(f"#player {part}").evaluate(
                "e => getComputedStyle(e).display"
            )
            self.assertEqual(display, "none", part)

    def test_another_detail_shows_a_compact_window_at_the_bottom_left(self):
        self.play(self.one)
        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()

        player = self.box("#player")
        self.assertAlmostEqual(player["x"], 12, delta=1)
        self.assertAlmostEqual(player["y"] + player["height"], WIDE["height"] - 16, delta=1)
        self.assertAlmostEqual(player["width"], 480, delta=1)
        # The window floats over sidebar and list; their scroll areas make room at their end.
        # The header's padding is 16px.
        for scroll, end in (("#list-scroll", 0), ("#sidebar", 16)):
            box = self.box(scroll)
            self.assertAlmostEqual(box["y"] + box["height"], WIDE["height"] - end, delta=1)
            padding = self.page.locator(scroll).evaluate("p => getComputedStyle(p).paddingBottom")
            self.assertAlmostEqual(float(padding[:-2]), player["height"] + 32, delta=1, msg=scroll)

        expect(self.page.locator("#player-slot[data-pinned]")).not_to_be_attached()

    def test_the_playing_entry_pins_the_player_again(self):
        self.play(self.one)
        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()

        self.page.locator(f"#play-{self.one.pk}").click()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        padding = self.page.locator("#list-scroll").evaluate(
            "p => getComputedStyle(p).paddingBottom"
        )
        self.assertEqual(padding, "0px")

    def test_the_pinned_player_sticks_to_the_column_while_the_notes_scroll(self):
        Entry.objects.filter(pk=self.one.pk).update(description="<p>Notes.</p>" * 400)
        self.play(self.one)
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()

        self.page.locator("#item-detail").evaluate("detail => { detail.scrollTop = 3000 }")
        expect(self.page.locator("#player[data-stuck]")).to_be_attached()
        self.assertAlmostEqual(self.box("#player")["y"], 0, delta=1)

        self.page.locator("#item-detail").evaluate("detail => { detail.scrollTop = 0 }")
        expect(self.page.locator("#player[data-stuck]")).not_to_be_attached()

    def test_a_stuck_player_leaving_its_slot_is_stuck_no_more(self):
        Entry.objects.filter(pk=self.one.pk).update(description="<p>Notes.</p>" * 400)
        self.play(self.one)
        self.page.locator("#item-detail").evaluate("detail => { detail.scrollTop = 3000 }")
        expect(self.page.locator("#player[data-stuck]")).to_be_attached()

        self.page.locator(f"#play-{self.two.pk}").click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()
        expect(self.page.locator("#player[data-stuck]")).not_to_be_attached()

        player = self.box("#player")
        padding = self.page.locator("#list-scroll").evaluate(
            "p => getComputedStyle(p).paddingBottom"
        )
        self.assertAlmostEqual(float(padding[:-2]), player["height"] + 32, delta=1)

    def test_on_a_phone_the_detail_pins_the_player_below_the_round_buttons(self):
        Entry.objects.filter(pk=self.one.pk).update(description="<p>Notes.</p>" * 400)
        self.page.set_viewport_size(PHONE)
        self.play(self.one)
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()
        expect(self.page.locator("#player [data-audio-seek]")).to_be_visible()

        self.page.evaluate("() => window.scrollTo(0, 3000)")
        expect(self.page.locator("#player[data-stuck]")).to_be_attached()
        # The row of round buttons stays at the top; its placeholder scrolled away.
        self.assertAlmostEqual(self.box("#player")["y"], self.box("#top-bar")["height"], delta=1)


class CueBrowserTest(PlayerBrowserTestCase):
    """The detail's audio face before playback, and the dock's player that replaces it."""

    def setUp(self):
        super().setUp()
        chapters = [{"at": 0, "title": "Opening"}, {"at": 2, "title": "Second half"}]
        Entry.objects.filter(pk=self.one.pk).update(duration=SECONDS, chapters=chapters)
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))

    def test_the_cue_shows_the_face_in_one_row_without_loading_audio(self):
        # From 34rem of card width the face takes one row, as in Sikio's Elixir version.
        self.page.set_viewport_size(ViewportSize(width=1600, height=900))
        cue = self.page.locator("#audio-cue")
        expect(cue).to_be_visible()
        self.assertEqual(self.page.locator("audio").count(), 0)

        play, bar = self.box("#audio-cue .audio-play"), self.box("#audio-cue .audio-bar")
        self.assertLess(play["x"] + play["width"], bar["x"])
        self.assertTrue(play["y"] < bar["y"] < play["y"] + play["height"])
        expect(cue.locator("[data-audio-left]")).to_have_text("\u22120:04")
        expect(cue.locator("[data-audio-chapter]")).to_have_text("Opening")

    def test_the_chapter_mark_sits_at_its_place_on_the_bar(self):
        bar = self.box("#audio-cue .audio-bar")
        mark = self.box("#audio-cue [data-audio-mark][data-at='2']")
        middle = mark["x"] + mark["width"] / 2
        self.assertAlmostEqual(middle, bar["x"] + 6 + 0.5 * (bar["width"] - 12), delta=1)
        expect(self.page.locator("#audio-cue [data-audio-mark][data-at='0']")).to_be_hidden()

    def test_starting_puts_the_player_exactly_over_the_cue(self):
        for size in (WIDE, ViewportSize(width=1600, height=900)):
            with self.subTest(width=size["width"]):
                self.page.set_viewport_size(size)
                self.page.goto(self.url(f"/queue/{self.one.pk}/"))
                self.assert_no_shift()
                self.page.locator("[data-player-close]").evaluate("button => button.click()")
                expect(self.page.locator("#player")).not_to_be_attached()

    def assert_no_shift(self) -> None:
        before = self.box("#audio-cue")
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-place=pinned]")).to_be_attached()
        after = self.box("#player .audio-face")
        for side in ("x", "y", "width", "height"):
            self.assertAlmostEqual(after[side], before[side], delta=1, msg=side)

    def test_the_marks_move_once_the_audio_names_its_length(self):
        # The feed claims twice the length; the chapter at 2s lies at 25 % until the audio loads.
        Entry.objects.filter(pk=self.one.pk).update(duration=2 * SECONDS)
        self.page.reload()
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        bar = self.box("#player .audio-bar")
        mark = self.box("#player [data-audio-mark][data-at='2']")
        middle = mark["x"] + mark["width"] / 2
        self.assertAlmostEqual(middle, bar["x"] + 6 + 0.5 * (bar["width"] - 12), delta=1)

    def test_a_seek_on_the_cue_starts_at_that_place(self):
        self.page.locator("#audio-cue [data-audio-seek]").evaluate(
            "seek => { seek.value = '2'; seek.dispatchEvent(new Event('change')) }"
        )

        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertGreaterEqual(
            self.page.locator("#player audio").evaluate("a => a.currentTime"), 2
        )

    def test_a_skip_on_the_cue_starts_from_the_place_shown(self):
        self.state(self.one, position=3)
        self.page.reload()
        self.page.locator("#audio-cue [data-audio-skip='-15']").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertLess(self.page.locator("#player audio").evaluate("a => a.currentTime"), 1)

    def test_a_chapter_starts_the_entry_at_its_start(self):
        self.page.locator("#item-chapters [data-chapter-at='2']").click()

        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertGreaterEqual(
            self.page.locator("#player audio").evaluate("a => a.currentTime"), 2
        )
        expect(self.page.locator("#item-chapters [data-chapter-at='2']")).to_have_attribute(
            "aria-current", "true"
        )

    def test_a_chapter_of_the_playing_entry_moves_its_player_there(self):
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        self.pause()
        session = self.page.locator("#player").get_attribute("data-session")
        self.page.locator("#item-chapters [data-chapter-at='2']").click()

        # A jump, not the playback running there: the file is paused near its start.
        self.page.wait_for_function(
            "() => document.querySelector('#player audio').currentTime >= 2", timeout=500
        )
        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.assertEqual(self.page.locator("#player").get_attribute("data-session"), session)

    def test_the_marked_chapter_follows_the_playback(self):
        self.page.locator("#start-playback").click()
        first = self.page.locator("#item-chapters [data-chapter-at='0']")
        expect(first).to_have_attribute("aria-current", "true")

        second = self.page.locator("#item-chapters [data-chapter-at='2']")
        expect(second).to_have_attribute("aria-current", "true", timeout=5000)
        expect(first).not_to_have_attribute("aria-current", "true")

    def test_the_label_and_the_marks_follow_the_playback(self):
        self.page.locator("#start-playback").click()
        chapter = self.page.locator("#player [data-audio-chapter]")

        expect(chapter).to_have_text("Opening")
        expect(chapter).to_have_text("Second half", timeout=5000)
        expect(
            self.page.locator("#player [data-audio-mark][data-at='2'][data-played]")
        ).to_be_attached()

    def state(self, entry: Entry, **fields) -> None:
        PlaybackState.objects.filter(user=self.user, entry=entry).update(**fields)


class CapsuleBrowserTest(PlayerBrowserTestCase):
    def test_the_capsule_shows_the_progress_along_its_bottom(self):
        self.page.set_viewport_size(PHONE)
        self.play(self.one)
        self.page.locator("#item-back").click()
        expect(self.page.locator("#player[data-place=floating]")).to_be_attached()

        # The line follows the position on timeupdate, so it can trail currentTime.
        self.page.wait_for_function(
            "() => document.querySelector('#player [data-player-progress]')"
            ".getBoundingClientRect().width"
            " > document.querySelector('#player').getBoundingClientRect().width * 0.2"
        )

        line = self.box("#player [data-player-progress]")
        capsule = self.box("#player")
        self.assertAlmostEqual(
            line["y"] + line["height"], capsule["y"] + capsule["height"], delta=1
        )

        # One row: artwork, title and play side by side, no taller than the artwork with padding.
        art, title, play = (
            self.box("#capsule-art"),
            self.box(".player-title"),
            self.box("#capsule-play"),
        )
        self.assertLess(art["x"] + art["width"], title["x"])
        self.assertLess(title["x"], play["x"])
        self.assertLessEqual(capsule["height"], art["height"] + 18)


class KeysBrowserTest(PlayerBrowserTestCase):
    def setUp(self):
        super().setUp()
        chapters = [{"at": 0, "title": "Opening"}, {"at": 2, "title": "Second half"}]
        Entry.objects.filter(pk=self.one.pk).update(duration=SECONDS, chapters=chapters)

    def audio(self, script: str):
        return self.page.locator("#player audio").evaluate(script)

    def playing_paused(self) -> None:
        self.play(self.one)
        self.pause()
        # The keys go to the page, not to the button that has the focus. The list's title is
        # no link, unlike the sidebar's headings.
        self.page.locator("#page-content h1").first.click()

    def test_p_plays_the_detail_without_a_player_and_then_pauses_and_plays(self):
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        self.page.keyboard.press("p")
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

        self.page.keyboard.press("p")
        expect(self.page.locator("#player[data-playing]")).not_to_be_attached()

        self.page.keyboard.press("p")
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

    def test_the_arrows_skip_back_and_ahead(self):
        self.playing_paused()
        self.audio("a => { a.currentTime = 2 }")
        self.page.keyboard.press("ArrowLeft")
        self.assertEqual(self.audio("a => a.currentTime"), 0)

        self.page.keyboard.press("ArrowRight")
        self.assertAlmostEqual(self.audio("a => a.currentTime"), SECONDS, delta=0.1)

    def test_shift_and_the_arrows_move_between_chapters(self):
        self.playing_paused()
        self.audio("a => { a.currentTime = 0.5 }")
        self.page.keyboard.press("Shift+ArrowRight")
        self.assertEqual(self.audio("a => a.currentTime"), 2)

        # Back goes to the current chapter's start, or within 3s of it to the previous one. The
        # file lasts 4s, so a chapter at 0.5s leaves more than 3s behind its start.
        self.page.locator("#player").evaluate("p => { p.dataset.chapters = '[0, 0.5]' }")
        self.audio("a => { a.currentTime = 3.9 }")
        self.page.keyboard.press("Shift+ArrowLeft")
        self.assertEqual(self.audio("a => a.currentTime"), 0.5)

        self.page.keyboard.press("Shift+ArrowLeft")
        self.assertEqual(self.audio("a => a.currentTime"), 0)

    def test_u_turns_the_sound_off_and_on(self):
        self.playing_paused()
        self.page.keyboard.press("u")
        self.assertTrue(self.audio("a => a.muted"))
        self.page.keyboard.press("u")
        self.assertFalse(self.audio("a => a.muted"))

    def test_the_keys_leave_a_field_alone(self):
        self.playing_paused()
        self.audio("a => { a.currentTime = 2 }")
        self.page.locator("#player [data-audio-seek]").focus()
        self.page.keyboard.press("p")
        self.assertTrue(self.audio("a => a.paused"))

        self.page.locator("#toggle-search").click()
        self.page.locator("#search-input").press("u")
        self.assertFalse(self.audio("a => a.muted"))

    def test_the_overview_lists_the_player_keys(self):
        self.page.goto(self.url("/queue/"))
        self.page.keyboard.press("?")
        overview = self.page.locator("#shortcuts")

        expect(overview).to_be_visible()
        expect(overview).to_contain_text("Previous or next chapter")
        expect(overview).to_contain_text("Sound off or on")


class ArchiveAllBrowserTest(PlayerBrowserTestCase):
    def open_dialog(self) -> None:
        self.page.locator(f"#app-header a[href^='/feeds/{self.feed.pk}']").first.click()
        self.page.locator("#archive-all").click()
        expect(self.page.locator("#archive-all-dialog")).to_be_visible()

    def test_the_item_in_the_player_stays_unless_ticked(self):
        self.play(self.one)
        self.open_dialog()
        expect(self.page.locator("#archive-all-count")).to_contain_text("1 item")

        playing = self.page.locator("[name=with_playing]")
        playing.check()
        expect(self.page.locator("#archive-all-count")).to_be_hidden()
        expect(self.page.locator("#archive-all-count-playing")).to_be_visible()
        expect(self.page.locator("#archive-all-count-playing")).to_contain_text("2 items")

        playing.uncheck()
        self.page.locator("#confirm-archive-all").click()
        expect(self.page.locator("#archive-all-dialog")).not_to_be_attached()

        self.eventually(lambda: self.stored(self.two).status == "archived")
        self.assertNotEqual(self.stored(self.one).status, "archived")

    def test_without_a_player_nothing_is_offered(self):
        self.page.goto(self.url("/queue/"))
        self.open_dialog()
        expect(self.page.locator("#archive-all-count")).to_contain_text("2 items")
        expect(self.page.locator("[name=with_playing]")).not_to_be_attached()


class GermanBrowserTest(PlayerBrowserTestCase):
    """A browser asking for German gets the page and the player in German."""

    context_options = {"locale": "de-DE"}

    def test_the_page_and_the_player_speak_german(self):
        self.page.goto(self.url(f"/queue/{self.one.pk}/"))
        expect(self.page.locator("#audio-cue #start-playback")).to_have_attribute(
            "aria-label", "Abspielen"
        )

        # The feed's kind comes from baker: an episode is heard, a video watched.
        mark = self.page.locator("#mark-completed")
        expect(mark).to_contain_text(re.compile("Als (gehört|gesehen) markieren"))

        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player")).to_have_attribute("aria-label", "Läuft gerade")
        expect(self.page.locator("#player [data-player-close]")).to_have_attribute(
            "aria-label", "Player schließen"
        )

        self.page.locator("h2").first.click()
        self.page.keyboard.press("?")
        expect(self.page.locator("#shortcuts")).to_contain_text("Vorheriges oder nächstes Kapitel")
