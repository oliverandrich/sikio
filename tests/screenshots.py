# SPDX-License-Identifier: AGPL-3.0-or-later
"""Takes the pictures of the product site from a demo library. Run with `mise run screenshots`.

The test runner does not collect this module, since its name does not start with `test`.
Every source and cover is invented here, so the site shows no publisher's artwork.
Each view is taken in light and dark, as docs/assets/shots/<name>-<scheme>.webp.
"""

import base64
import json
import os
import shutil
import subprocess
import tempfile
import wave
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from string import Template
from unittest import mock, skipUnless

from django.conf import settings
from django.templatetags.static import static
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from playwright.sync_api import Page, Route, ViewportSize, expect, sync_playwright

from sikio import pictures, sources
from sikio.feeds.discovery import SearchResult
from sikio.models import Entry, Feed, FeedKind, PlaybackState, Subscription, Tag, User
from tests.browser import BrowserTestCase
from tests.test_browser_player import RangeHandler
from tests.utils import give_states

# The extension's build for Chrome, from a checkout beside this one.
EXTENSION = Path(
    os.environ.get("SIKIO_EXTENSION")
    or Path(__file__).resolve().parents[2] / "sikio-extension" / "dist" / "chrome-mv3"
)
SHOTS = Path(__file__).resolve().parents[1] / "docs" / "assets" / "shots"
MEDIA = tempfile.mkdtemp(prefix="sikio-shots-media-")
CACHE = Path(tempfile.mkdtemp(prefix="sikio-shots-pictures-"))
WIDE = ViewportSize(width=1440, height=900)
PHONE = ViewportSize(width=390, height=844)
EPISODE = 52 * 60 + 8

# Hidden pictures and those below the fold load lazily and stay incomplete.
PICTURES_LOADED = """[...document.images].every(
    image => image.complete || !image.checkVisibility()
        || image.getBoundingClientRect().top > innerHeight
)"""

TRAIN_NOTES = """<p>The last sleeper between two coasts leaves at 22:14, with eleven carriages,
one cook and a dog that belongs to nobody. Marta rides along with a recorder and a thermos.</p>
<p>Recorded on board in October, between the harbour and the border.</p>"""
SKY_NOTES = """<p>A second-hand telescope, a kitchen chair and one clear night in the back garden.
Saturn turns up as a very small dot with ears.</p>
<p>All sketches from this evening are free to use.</p>"""


def night_train(w: int, h: int, n: int) -> str:
    moon = w * (0.72 - 0.12 * n)
    rails = "".join(
        f'<path d="M{w / 2 + x * w * 0.03} {h * 0.62}L{w / 2 + x * w * 0.4} {h}" '
        'stroke="#f4b740" stroke-width="5"/>'
        for x in (-2, -1, 1, 2)
    )
    return f"""<rect width="{w}" height="{h}" fill="#14213d"/>
      <circle cx="{moon}" cy="{h * 0.3}" r="{h * 0.15}" fill="#f4b740"/>
      <path d="M0 {h * 0.62}L{w * 0.25} {h * 0.45}L{w * 0.5} {h * 0.6}L{w * 0.8} {h * 0.4}
        L{w} {h * 0.58}V{h}H0Z" fill="#26395f"/>{rails}"""


def paper_boats(w: int, h: int, n: int) -> str:
    x, y = w * (0.5 - 0.1 * n), h * 0.62
    s = h * 0.3
    return f"""<rect width="{w}" height="{h}" fill="#0f766e"/>
      <path d="M{x} {y - s}L{x + s * 0.55} {y}H{x - s * 0.55}Z" fill="#fdf6e3"/>
      <path d="M{x - s} {y - s * 0.12}H{x + s}L{x + s * 0.6} {y + s * 0.45}
        H{x - s * 0.6}Z" fill="#fff"/>
      <path d="M0 {h * 0.76}Q{w * 0.25} {h * 0.7} {w * 0.5} {h * 0.76}T{w} {h * 0.76}V{h}H0Z"
        fill="#115e59"/>"""


def slow_kitchen(w: int, h: int, n: int) -> str:
    steam = "".join(
        f'<path d="M{w / 2 + x * h * 0.12} {h * 0.42}q{h * 0.07} -{h * 0.07} 0 -{h * 0.13}'
        f't0 -{h * 0.13}" stroke="#fde8d7" stroke-width="{h * 0.025}" fill="none"'
        ' stroke-linecap="round"/>'
        for x in (-1, 0, 1)
    )
    return f"""<rect width="{w}" height="{h}" fill="{["#c2410c", "#b45309"][n % 2]}"/>{steam}
      <path d="M{w / 2 - h * 0.28} {h * 0.5}H{w / 2 + h * 0.28}V{h * 0.68}
        a{h * 0.1} {h * 0.1} 0 0 1 -{h * 0.1} {h * 0.1}H{w / 2 - h * 0.18}
        a{h * 0.1} {h * 0.1} 0 0 1 -{h * 0.1} -{h * 0.1}Z" fill="#431407"/>
      <rect x="{w / 2 - h * 0.36}" y="{h * 0.5}" width="{h * 0.72}" height="{h * 0.05}"
        rx="{h * 0.025}" fill="#fde8d7"/>"""


def shed_radio(w: int, h: int, n: int) -> str:
    rings = "".join(
        f'<circle cx="{w * 0.5}" cy="{h * 0.92}" r="{h * r}" fill="none" stroke="{c}"'
        f' stroke-width="{h * 0.07}"/>'
        for r, c in ((0.2, "#fef08a"), (0.36, "#bbf7d0"), (0.52, "#4ade80"), (0.68, "#22c55e"))
    )
    return f'<rect width="{w}" height="{h}" fill="#14532d"/>{rings}'


def open_kiln(w: int, h: int, n: int) -> str:
    x = w / 2
    glaze = ["#e0b1cb", "#9ad1d4", "#f2c57c"][n % 3]
    return f"""<rect width="{w}" height="{h}" fill="#3b1f3f"/>
      <circle cx="{x}" cy="{h * 0.52}" r="{h * 0.4}" fill="#e4572e"/>
      <path d="M{x - h * 0.07} {h * 0.2}H{x + h * 0.07}V{h * 0.32}
        C{x + h * 0.3} {h * 0.42} {x + h * 0.24} {h * 0.7} {x + h * 0.1} {h * 0.82}
        H{x - h * 0.1}C{x - h * 0.24} {h * 0.7} {x - h * 0.3} {h * 0.42} {x - h * 0.07}
        {h * 0.32}Z" fill="{glaze}"/>
      <path d="M{x - h * 0.2} {h * 0.5}Q{x} {h * 0.58} {x + h * 0.2} {h * 0.5}" fill="none"
        stroke="#3b1f3f" stroke-width="{h * 0.025}"/>"""


def observatory(w: int, h: int, n: int) -> str:
    stars = "".join(
        f'<circle cx="{(i * 97 + n * 53) % w}" cy="{(i * 61 + n * 31) % int(h * 0.7)}"'
        f' r="{1.5 + i % 3 * 1.2}" fill="#fff" opacity="{0.4 + i % 4 * 0.2}"/>'
        for i in range(70)
    )
    x, y, r = w * (0.62 - 0.1 * n), h * 0.4, h * 0.21
    return f"""<defs><linearGradient id="g" x2="0" y2="1"><stop stop-color="#0b1026"/>
      <stop offset="1" stop-color="#4c2a85"/></linearGradient></defs>
      <rect width="{w}" height="{h}" fill="url(#g)"/>{stars}
      <circle cx="{x}" cy="{y}" r="{r}" fill="#f0abfc"/>
      <ellipse cx="{x}" cy="{y}" rx="{r * 1.75}" ry="{r * 0.42}" fill="none" stroke="#fde68a"
        stroke-width="{h * 0.022}" transform="rotate(-18 {x} {y})"/>
      <path d="M{x - r} {y}A{r} {r} 0 0 1 {x + r} {y}Z" fill="#f0abfc"
        transform="rotate(-18 {x} {y})"/>
      <path d="M0 {h}V{h * 0.86}L{w * 0.2} {h * 0.8}L{w * 0.28} {h * 0.84}V{h * 0.76}
        a{h * 0.07} {h * 0.07} 0 0 1 {h * 0.14} 0V{h * 0.84}L{w} {h * 0.8}V{h}Z" fill="#080b1a"/>"""


def northern_light(w: int, h: int, n: int) -> str:
    bands = "".join(
        f'<path d="M0 {h * y}C{w * 0.3} {h * (y - 0.25)} {w * 0.6} {h * (y + 0.2)} {w} '
        f"{h * (y - 0.12)}V{h * (y + 0.12)}C{w * 0.6} {h * (y + 0.4)} {w * 0.3} {h * y} 0 "
        f'{h * (y + 0.2)}Z" fill="{c}" opacity=".75"/>'
        for y, c in ((0.24, "#34d399"), (0.38, "#22d3ee"), (0.52, "#818cf8"))
    )
    return f"""<rect width="{w}" height="{h}" fill="#0c1b33"/>{bands}
      <path d="M0 {h * 0.84}H{w}V{h}H0Z" fill="#07101f"/>
      <path d="M{w * 0.62} {h * 0.84}v-{h * 0.13}l{h * 0.09} -{h * 0.09}l{h * 0.09} {h * 0.09}
        v{h * 0.13}Z" fill="#fef3c7"/>"""


Art = Callable[[int, int, int], str]


@dataclass(frozen=True)
class Source:
    key: str
    title: str
    kind: FeedKind
    art: Art
    # Title, age in days and length in minutes, newest first.
    items: tuple[tuple[str, float, int], ...]


SOURCES = [
    Source(
        "night-train",
        "Night Train",
        FeedKind.PODCAST,
        night_train,
        (("The 22:14 to the coast", 0.2, 52), ("Eleven carriages", 7, 47), ("Dog days", 14, 39)),
    ),
    Source(
        "observatory",
        "Backyard Observatory",
        FeedKind.YOUTUBE,
        observatory,
        (
            ("Saturn through a €90 telescope", 0.4, 24),
            ("How dark is your garden?", 6, 18),
            ("A winter sky tour", 13, 31),
        ),
    ),
    Source(
        "slow-kitchen",
        "The Slow Kitchen",
        FeedKind.PODCAST,
        slow_kitchen,
        (("Soup, mostly", 1.1, 34), ("What the freezer remembers", 8, 41)),
    ),
    Source(
        "open-kiln",
        "Open Kiln",
        FeedKind.PEERTUBE,
        open_kiln,
        (("Throwing a vase in one take", 1.4, 16), ("Glazes from ash", 5, 22)),
    ),
    Source(
        "paper-boats",
        "Paper Boats",
        FeedKind.PODCAST,
        paper_boats,
        (("Letters that arrived late", 2.2, 58), ("The harbour master", 9, 44)),
    ),
    Source(
        "nordlicht",
        "Nordlicht",
        FeedKind.MEDIATHEK,
        northern_light,
        (("Winter auf der Hallig", 3.2, 44), ("Die Leuchtturmwärterin", 10, 43)),
    ),
    Source(
        "shed-radio",
        "Shed Radio",
        FeedKind.PODCAST,
        shed_radio,
        (("Building a crystal set", 4.1, 63), ("Valves and patience", 11, 71)),
    ),
]
# The queue in its order: source, item and minutes already played.
QUEUE = [
    ("observatory", 0, 0),
    ("night-train", 0, 18),
    ("slow-kitchen", 0, 0),
    ("nordlicht", 0, 31),
    ("open-kiln", 0, 0),
    ("paper-boats", 0, 0),
    ("shed-radio", 0, 12),
]
CHAPTERS = {
    "observatory": [
        (0, "What you need, and what you don't"),
        (172, "Finding Saturn without an app"),
        (415, "First look"),
        (688, "Why the image dances"),
        (930, "Drawing what you see"),
        (1210, "Next clear night"),
    ],
    "night-train": [
        (0, "Platform nine"),
        (384, "The cook"),
        (975, "Through the tunnel"),
        (1710, "Nobody's dog"),
        (2480, "First light"),
    ],
}
CARD = Template("""<style>
  @font-face {
    font-family: "IBM Plex Sans"; font-weight: 100 700;
    src: url(/static/fonts/ibm-plex-sans/ibm-plex-sans-latin-wght-normal.woff2);
  }
  body { position: relative; height: 630px; margin: 0; overflow: hidden; background: #fafafa;
    color: #0a0a0a; font: 28px/1.4 "IBM Plex Sans"; }
  .claim { position: absolute; top: 76px; left: 72px; }
  h1 { margin: 0 0 32px; font-size: 118px; line-height: 1; letter-spacing: -0.045em; }
  h1 i { display: inline-block; width: 33px; height: 33px; margin-left: 21px; border-radius: 50%;
    background: #f59e0b; box-shadow: 0 0 0 12px #f59e0b40; }
  p { margin: 0; color: #525252; }
  .app { position: absolute; top: 40px; left: 490px; width: 1400px; border-radius: 16px;
    box-shadow: 0 0 0 1px #e5e5e5; }
  .fade { position: absolute; inset: 0;
    background: linear-gradient(90deg, #fafafa 60%, #fafafa00 76%); }
  .player { position: absolute; bottom: 44px; left: 72px; display: flex; gap: 22px;
    align-items: center; box-sizing: border-box; width: 760px; padding: 18px 30px 18px 18px;
    border: 1px solid #e5e5e5; border-radius: 22px; background: #fff;
    box-shadow: 0 16px 50px -14px #0006; }
  .play { display: grid; flex: none; place-items: center; width: 68px; height: 68px;
    border-radius: 50%; background: #0a0a0a; }
  .bar { flex: 1; }
  .track { position: relative; height: 8px; margin: 12px 0 14px; border-radius: 4px;
    background: linear-gradient(90deg, #f59e0b 35%, #d4d4d4 35%); }
  .track i { position: absolute; top: 0; width: 8px; height: 8px; border-radius: 50%;
    background: #0a0a0a; }
  .track b { position: absolute; top: -8px; left: calc(35% - 12px); box-sizing: border-box;
    width: 24px; height: 24px; border: 5px solid #f59e0b; border-radius: 50%; background: #fff; }
  .times { display: flex; justify-content: space-between; font-size: 18px; color: #525252; }
</style>
<img class="app" src="data:image/png;base64,$app"><div class="fade"></div>
<div class="claim"><h1>Your time.<br>Your queue<i></i></h1>
<p>Sikio, a self-hosted library for podcasts and video</p></div>
<div class="player">
  <div class="play"><svg width="36" height="36" viewBox="0 0 24 24" fill="#fff">
    <path d="M7 5h3.6v14H7zM13.4 5H17v14h-3.6z"/></svg></div>
  <div class="bar"><div class="track">$marks<b></b></div>
    <div class="times"><span>18:02</span><span>Through the tunnel</span><span>−34:05</span></div>
  </div>
</div>""")


def card(app: bytes) -> str:
    """The claim and an enlarged player in front of `app`, a picture of the queue."""

    marks = "".join(
        f'<i style="left: {at / EPISODE:.1%}"></i>' for at, _name in CHAPTERS["night-train"][1:]
    )

    return CARD.substitute(app=base64.b64encode(app).decode(), marks=marks)


ICONS = "https://pictures.example/hit"


def hit(key: str, title: str, author: str = "") -> SearchResult:
    return SearchResult(f"https://{key}.example/feed.xml", title, author, f"{ICONS}-{key}.png")


HITS = [
    (hit("night-sky", "Night Sky Diaries", "Ada Lindqvist"), observatory),
    (replace(hit("beginners", "Night Sky for Beginners"), kind="channel"), northern_light),
    (
        replace(hit("photo", "Night sky photography, untracked", "Tom Okafor"), kind="video"),
        observatory,
    ),
    (replace(hit("shift", "Night Shift", "Nordlicht"), kind="mediathek-series"), night_train),
    (
        replace(hit("owls", "Night Owls Workshop", "tube.example"), kind="peertube-channel"),
        open_kiln,
    ),
    (hit("garden", "The Night Garden", "Paper Boats"), paper_boats),
    (replace(hit("data", "Night sky, open data", "Bitwinter 2026"), kind="ccc-talk"), shed_radio),
]


def draw(canvas: Page, art: Art, w: int, h: int, variant: int = 0) -> bytes:
    """Returns a cover as PNG."""

    canvas.set_viewport_size(ViewportSize(width=w, height=h))
    canvas.set_content(
        f'<body style="margin:0"><svg xmlns="http://www.w3.org/2000/svg" width="{w}" '
        f'height="{h}" style="display:block">{art(w, h, variant)}</svg>'
    )

    return canvas.screenshot()


def save_shot(png: bytes, name: str) -> None:
    target = SHOTS / f"{name}.webp"
    subprocess.run(["cwebp", "-quiet", "-q", "86", "-o", target, "--", "-"], input=png, check=True)


def write_silence(path: Path) -> None:
    """A silent episode in full length, so the player shows real times."""

    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(1)
        sound.setframerate(8000)
        sound.writeframes(b"\x80" * 8000 * EPISODE)


@override_settings(
    STATICFILES_DIRS=[*settings.STATICFILES_DIRS, MEDIA], PICTURE_CACHE_DIR=CACHE, WEBSUB=False
)
class Screenshots(BrowserTestCase):
    static_handler = RangeHandler
    context_options = {
        "locale": "en-GB",
        "timezone_id": "Europe/Berlin",
        "viewport": WIDE,
        "device_scale_factor": 2,
        "reduced_motion": "reduce",
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        write_silence(Path(MEDIA) / "silence.wav")
        SHOTS.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA)
        shutil.rmtree(CACHE)

    def setUp(self):
        super().setUp()
        self.page.set_default_timeout(20_000)
        self.canvas = self.browser.new_page()
        self.user = User.objects.create(username="robin")
        self.entries: dict[tuple[str, int], Entry] = {}
        for number, source in enumerate(SOURCES):
            self.add(source, number)

        give_states()
        self.fill_queue()
        self.fill_history()
        self.sign_in(self.user)

    def draw(self, art: Art, url: str, size: tuple[int, int], variant: int = 0) -> None:
        """Puts a cover into the picture cache under the URL the pages name."""

        pictures._write(
            CACHE / pictures._digest(url), draw(self.canvas, art, *size, variant=variant)
        )

    def add(self, source: Source, number: int) -> None:
        now = timezone.now()
        icon = f"https://pictures.example/{source.key}.png"
        self.draw(source.art, icon, (600, 600))
        feed = Feed.objects.create(
            url=f"https://{source.key}.example/feed.xml",
            title=source.title,
            kind=source.kind,
            icon_url=icon,
            page_url=f"https://{source.key}.example/",
            last_checked_at=now - timedelta(minutes=7 + number),
            next_check_at=now + timedelta(hours=1),
        )
        subscription = Subscription.objects.create(user=self.user, feed=feed)
        tag = "Making" if source.key in {"open-kiln", "shed-radio", "slow-kitchen"} else "Evenings"
        subscription.tags.add(Tag.objects.get_or_create(user=self.user, name=tag)[0])

        media = f"{self.live_server_url}{static('silence.wav')}"
        for n, (title, days, minutes) in enumerate(source.items):
            entry = Entry(
                feed=feed,
                external_id=f"{source.key}-{n}",
                title=title,
                published_at=now - timedelta(days=days),
                duration=minutes * 60 + 8,
                page_url=f"https://{source.key}.example/{n}",
                description=SKY_NOTES if source.key == "observatory" else TRAIN_NOTES,
                search_text=title.lower(),
            )
            picture = f"https://pictures.example/{source.key}-{n}.png"
            if source.kind == FeedKind.YOUTUBE:
                entry.video_id = f"demo{number}{n}"
                picture = f"https://i.ytimg.com/vi/{entry.video_id}/maxresdefault.jpg"
            elif source.kind == FeedKind.PEERTUBE:
                entry.embed_url = f"https://{source.key}.example/embed/{n}"
                entry.image_url = picture
            else:
                entry.media_url = media
                entry.image_url = picture

            if n == 0 and source.key in CHAPTERS:
                entry.chapters = [{"at": at, "title": name} for at, name in CHAPTERS[source.key]]

            size = (800, 800) if source.kind == FeedKind.PODCAST else (1280, 720)
            self.draw(source.art, picture, size, n)
            entry.save()
            self.entries[source.key, n] = entry

    def state(self, key: str, n: int):
        return PlaybackState.objects.filter(user=self.user, entry=self.entries[key, n])

    def fill_queue(self) -> None:
        for rank, (key, n, played) in enumerate(QUEUE, 1):
            self.state(key, n).update(
                queue_rank=rank,
                position=played * 60,
                duration=self.entries[key, n].duration,
                status="in_progress" if played else "new",
            )

    def fill_history(self) -> None:
        """Marks the older items heard over the past days; the newest of them stay in the inbox."""

        heard = [place for place in self.entries if place[1] > 0]
        for days, place in enumerate(heard[3:]):
            self.state(*place).update(
                status="heard", completed_at=timezone.now() - timedelta(days=days * 1.6, hours=3)
            )

        self.user.favourites.add(self.entries["night-train", 0], self.entries["observatory", 2])

    def shoot(self, name: str) -> None:
        for scheme in ("light", "dark"):
            self.page.emulate_media(color_scheme=scheme)
            # Not settle(): the request of the playing audio stays open.
            self.page.wait_for_timeout(300)
            self.page.evaluate("document.fonts.ready")
            self.eventually(lambda: self.page.evaluate(PICTURES_LOADED))
            save_shot(self.page.screenshot(), f"{name}-{scheme}")

        self.page.emulate_media(color_scheme="light")

    def play(self, key: str) -> None:
        self.page.goto(self.url(f"/queue/{self.entries[key, 0].pk}/"))
        self.page.locator("#start-playback").click()
        expect(self.page.locator("#player[data-playing]")).to_be_attached()
        self.page.wait_for_timeout(1500)

    def test_wide(self):
        self.play("night-train")
        self.shoot("podcast")

        row = f"a[href*='/{self.entries['observatory', 0].pk}-']"
        self.page.locator(f"#page-content {row}").first.click()
        expect(self.page.locator("#player[data-place=compact]")).to_be_attached()
        self.shoot("library")

    def test_search(self):
        found: dict[str, list[SearchResult]] = {}
        for result, art in HITS:
            self.draw(art, result.icon_url, (300, 300))
            found.setdefault(result.kind, []).append(result)

        def finds(name: str) -> Callable[[str], list[SearchResult]]:
            return lambda _term: found.get(name, [])

        kinds = {name: replace(kind, search=finds(name)) for name, kind in sources.KINDS.items()}
        with mock.patch.object(sources, "KINDS", kinds):
            self.page.goto(self.url("/add/"))
            field = self.page.locator(
                "#page-content input[type=text], #page-content input[type=search]"
            )
            field.first.fill("night sky")
            field.first.press("Enter")
            expect(self.page.locator("#page-content")).to_contain_text("Night Sky Diaries")
            self.shoot("search")

    def test_card(self):
        """The preview picture of a shared link."""

        self.page.goto(self.url(f"/queue/{self.entries['observatory', 0].pk}/"))
        self.page.evaluate("document.fonts.ready")
        self.eventually(lambda: self.page.evaluate(PICTURES_LOADED))
        app = self.page.screenshot()

        self.page.set_viewport_size(ViewportSize(width=1200, height=630))
        self.page.set_content(card(app))
        self.page.evaluate("document.fonts.load('700 150px \\'IBM Plex Sans\\'')")
        self.page.screenshot(path=SHOTS / "card.png", scale="css")

    def test_phone(self):
        self.page.set_viewport_size(PHONE)
        self.page.goto(self.url("/library/"))
        self.shoot("phone-home")

        self.play("night-train")
        self.shoot("phone-player")

        # The way back keeps the player playing, now as the capsule.
        self.page.locator("a[href='/queue/']:visible").first.click()
        expect(self.page.locator("#player[data-place=floating]")).to_be_attached()
        self.shoot("phone-queue")


# The popup opens in a tab of its own here, right after the page it belongs to. Chrome names a
# page's address only with website access, which this browser cannot be asked for.
POPUP_PAGE = "https://night-train.example/the-22-14-to-the-coast"
BESIDE_ITS_PAGE = """
  const query = chrome.tabs?.query.bind(chrome.tabs);
  if (query) chrome.tabs.query = async () => [{...(await query({})).at(-2), url: "%s"}];
  if (chrome.permissions) chrome.permissions.contains = async () => true;
"""
SIKIO = "https://sikio.example.org"
LOOKUP = {
    "sources": [
        {
            "feed_url": "https://night-train.example/feed.xml",
            "kind": "podcast",
            "title": "Night Train",
            "picture_url": "/api/v1/pictures/night-train",
            "subscribed": False,
        }
    ],
    "item": {
        "title": "The 22:14 to the coast",
        "source": "Night Train",
        "picture_url": "/api/v1/pictures/night-train",
        "published": "2026-12-28T06:00:00+00:00",
        "duration": EPISODE,
        "place": None,
    },
}


@skipUnless(EXTENSION.is_dir(), f"no build of the extension at {EXTENSION}")
class ExtensionScreenshots(SimpleTestCase):
    """The real popup and options page, with an answer in the shape docs/api.md describes."""

    def answer(self, route: Route) -> None:
        url = route.request.url
        if url == POPUP_PAGE:
            page = """<link rel="alternate" type="application/rss+xml" href="/feed.xml">"""
            route.fulfill(content_type="text/html", body=page)
        elif url.endswith("/feed.xml"):
            feed = '<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"></rss>'
            route.fulfill(content_type="application/rss+xml", body=feed)
        elif url.endswith("/lookup"):
            route.fulfill(json=LOOKUP)
        elif "/pictures/" in url:
            route.fulfill(content_type="image/png", body=self.cover)
        elif url.startswith("chrome-extension:"):
            route.continue_()
        else:
            route.fulfill(json={"feed_urls": [], "channel_ids": []})

    def test_popup_and_options(self):
        with sync_playwright() as playwright, tempfile.TemporaryDirectory() as profile:
            # The browser with the extension takes the picture before the cover is painted.
            with playwright.chromium.launch() as browser:
                self.cover = draw(browser.new_page(), night_train, 600, 600)

            # The texts follow the system's language on macOS, so the copy has only English ones.
            english = Path(profile) / "extension"
            shutil.copytree(EXTENSION, english)
            shutil.rmtree(english / "_locales" / "de")

            context = playwright.chromium.launch_persistent_context(
                profile,
                channel="chromium",
                locale="en-GB",
                device_scale_factor=2,
                args=[f"--disable-extensions-except={english}", f"--load-extension={english}"],
            )
            worker = (context.service_workers or [context.wait_for_event("serviceworker")])[0]
            saved = {"instance": f"{SIKIO}/", "token": "demo", "client": "Firefox on mac"}
            worker.evaluate(f"chrome.storage.local.set({json.dumps(saved)})")
            context.route("**/*", self.answer)
            context.new_page().goto(POPUP_PAGE)

            root = worker.url.removesuffix("/background.js")
            for name, width, text in (
                ("popup", 448, "The 22:14 to the coast"),
                ("options", 760, "sikio.example.org"),
            ):
                page = context.new_page()
                page.add_init_script(BESIDE_ITS_PAGE % POPUP_PAGE)
                page.set_viewport_size(ViewportSize(width=width, height=300))
                page.goto(f"{root}/{name}.html")
                expect(page.locator("body")).to_contain_text(text)
                page.wait_for_timeout(500)
                for scheme in ("light", "dark"):
                    page.emulate_media(color_scheme=scheme)
                    save_shot(page.screenshot(full_page=True), f"extension-{name}-{scheme}")

            context.close()
