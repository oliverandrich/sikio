# SPDX-License-Identifier: AGPL-3.0-or-later
import tempfile
import time
import wave
from pathlib import Path

from django.conf import settings
from django.templatetags.static import static
from django.test import override_settings
from model_bakery import baker
from playwright.sync_api import ViewportSize, expect

from sikio import playback
from sikio.models import Entry, PlaybackState
from tests.test_browser_library import LibraryBrowserTestCase
from tests.utils import give_states

WIDE = ViewportSize(width=1280, height=800)
SECONDS = 4
MEDIA = tempfile.mkdtemp(prefix="sikio-media-")


def write_silence(path: Path) -> None:
    """A short silent WAV file, which Chromium plays without a codec of its own."""
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(1)
        sound.setframerate(8000)
        sound.writeframes(b"\x80" * 8000 * SECONDS)


write_silence(Path(MEDIA) / "silence.wav")


@override_settings(STATICFILES_DIRS=[*settings.STATICFILES_DIRS, MEDIA])
class PlayerBrowserTest(LibraryBrowserTestCase):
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

    def eventually(self, check, seconds: float = 8) -> None:
        """Waits until `check()` holds, as the browser's requests reach the database."""
        deadline = time.monotonic() + seconds
        while not check():
            self.assertLess(time.monotonic(), deadline, "the condition never held")
            self.page.wait_for_timeout(100)

    def play(self, entry: Entry) -> None:
        self.page.goto(self.url(f"/queue/{entry.pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()

    def pause(self) -> None:
        self.page.locator("[data-player-toggle]").click()
        expect(self.page.locator("#player[data-playing]")).not_to_be_attached()

    def test_a_click_plays_the_entry_and_a_pause_saves_its_position(self):
        self.play(self.one)
        expect(self.page.locator("#player")).to_contain_text("Episode one")
        dock = self.page.locator("#player-dock")
        self.assertEqual(dock.evaluate("dock => getComputedStyle(dock).position"), "fixed")
        self.assertEqual(dock.evaluate("dock => dock.getBoundingClientRect().width"), 400)
        for button in ("#start-playback", "[data-player-toggle]"):
            size = self.page.locator(button).evaluate(
                "button => [button.offsetWidth, getComputedStyle(button).borderRadius]"
            )
            self.assertEqual(size[0], 44, button)
            self.assertTrue(size[1].endswith("px") and float(size[1][:-2]) > 22, button)
        self.page.wait_for_timeout(600)
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > 0.3)
        self.assertIsNotNone(self.stored(self.one).session_id)

    def test_navigation_keeps_the_audio_playing(self):
        self.play(self.one)
        self.page.evaluate("document.querySelector('#player audio').dataset.mark = 'kept'")
        self.page.locator("#page-content a[href='/inbox/']").first.click()
        expect(self.page).to_have_url(self.url("/inbox/"))
        audio = self.page.locator("#player audio[data-mark=kept]")
        expect(audio).to_be_attached()
        self.assertFalse(audio.evaluate("audio => audio.paused"))

    def test_a_reload_brings_the_dock_back_paused_at_its_position(self):
        self.play(self.one)
        self.page.wait_for_timeout(1200)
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
        self.page.wait_for_timeout(1500)
        self.page.goto(self.url("/inbox/"))
        self.eventually(lambda: self.stored(self.one).position > 1)

    def test_a_rejoined_player_saves_on_without_a_conflict(self):
        self.play(self.one)
        self.page.wait_for_timeout(300)
        self.pause()
        self.eventually(lambda: self.stored(self.one).sequence > 0)
        self.page.reload()
        expect(self.page.locator("#player[data-paused]")).to_be_attached()
        self.page.locator("[data-player-toggle]").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.page.wait_for_timeout(600)
        before = self.stored(self.one).position
        self.pause()
        self.eventually(lambda: self.stored(self.one).position > before)
        expect(self.page.locator("[data-player-notice]")).to_be_empty()

    def test_the_end_saves_the_entry_as_heard_and_plays_the_next(self):
        self.play(self.one)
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
        self.page.locator("[data-player-close]").click()
        expect(self.page.locator("#player")).not_to_be_attached()
        # The other player keeps its session.
        self.assertIsNotNone(self.stored(self.one).session_id)

    def test_the_play_button_of_the_entry_in_the_dock_resumes_it(self):
        self.play(self.one)
        self.pause()
        session = self.page.locator("#player").get_attribute("data-session")
        self.page.locator("#start-playback").click()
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
