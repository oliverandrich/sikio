# SPDX-License-Identifier: AGPL-3.0-or-later
"""Conferences and talks of media.ccc.de."""

from datetime import UTC, datetime
from html import escape

import httpx2
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from model_bakery import baker

from sikio import library, pictures
from sikio.feeds import discovery, parser, refresh
from sikio.models import DescriptionFormat, Entry, Feed, FeedKind, PlaybackState, Platforms, User
from tests.feed_fixtures import (
    CCC_API,
    CCC_FEED_URL,
    CCC_NO_TALKS,
    ccc,
    ccc_event,
    ccc_guid,
    ccc_recording,
    ccc_talk,
)
from tests.test_feeds_discovery import serve

CONFERENCE = "https://media.ccc.de/c/40c3"
TALK = "https://media.ccc.de/v/40c3-opening"
FILE = "https://cdn.media.ccc.de/congress/2026/h264-hd/40c3-opening_hd.mp4"
CONFERENCE_API = f"{CCC_API}/conferences/40c3"
TALK_API = f"{CCC_API}/events/40c3-opening"
# A stored talk is known by its id.
SOUND_API = f"{CCC_API}/events/{ccc_guid('opening')}"


class ParserTest(SimpleTestCase):
    def test_reads_the_talks_of_a_conference(self):
        feed = parser.parse(ccc(), CCC_FEED_URL)
        self.assertEqual((feed.kind, feed.title), (FeedKind.CCC, "40C3: Model Citizens"))
        self.assertEqual(feed.page_url, CONFERENCE)

        [entry] = feed.entries
        self.assertEqual((entry.title, entry.page_url), ("Talk opening", TALK))
        self.assertEqual((entry.media_url, entry.duration), (FILE, 3696))
        self.assertEqual(entry.published_at, datetime(2026, 12, 27, 10, tzinfo=UTC))
        self.assertEqual(entry.description, "About opening\n\nLicensed to the public.")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)

    def test_a_talk_keeps_its_id_when_its_file_is_uploaded_again(self):
        ids = {
            parser.parse(ccc(ccc_talk("opening", uploaded=at)), CCC_FEED_URL).entries[0].external_id
            for at in (1, 2)
        }
        self.assertEqual(ids, {ccc_guid("opening")})

    def test_a_description_with_markup_is_html_and_keeps_its_line_breaks(self):
        # Some conferences write HTML, often beside plain line breaks.
        marked = 'See <a href="https://example.org/">this</a>.\n\nMore\n<p>One</p>\nabout: x'
        [entry] = parser.parse(self.describing(marked), CCC_FEED_URL).entries

        self.assertEqual(entry.description_format, DescriptionFormat.HTML)
        self.assertEqual(
            entry.description,
            'See <a href="https://example.org/">this</a>.<br>\n<br>\nMore<br>\n'
            "<p>One</p>\nabout: x",
        )
        self.assertEqual(entry.excerpt, "See this. More One about: x")

    def test_angle_brackets_that_are_no_markup_stay_text(self):
        for text in ("a < b > c", "vector<int>", "Mail <me@example.org>"):
            with self.subTest(text):
                [entry] = parser.parse(self.describing(text), CCC_FEED_URL).entries
                self.assertEqual(
                    (entry.description, entry.description_format), (text, DescriptionFormat.TEXT)
                )

    def describing(self, description: str) -> str:
        return ccc().replace("About opening\n\nLicensed to the public.", escape(description))

    def test_a_title_keeps_other_brackets(self):
        body = ccc().replace("Talk opening (40c3)", "Talk (en) (40c3)")
        [entry] = parser.parse(body, CCC_FEED_URL).entries
        self.assertEqual(entry.title, "Talk (en)")

    def test_an_item_without_an_https_video_or_an_id_is_left_out(self):
        changes = {
            "http": (FILE, FILE.replace("https:", "http:")),
            "audio": ("video/mp4", "audio/mpeg"),
            "no id": (ccc_guid("opening"), ""),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.assertEqual(parser.parse(ccc().replace(*change), CCC_FEED_URL).entries, [])

    def test_the_audio_feed_of_a_conference_stays_a_podcast(self):
        body = ccc().replace("video/mp4", "audio/mpeg")
        feed = parser.parse(body, "https://media.ccc.de/c/40c3/podcast/mp3.xml")
        self.assertEqual((feed.kind, len(feed.entries)), (FeedKind.PODCAST, 1))


class DiscoveryTest(TestCase):
    def test_every_link_of_a_conference_leads_to_its_mp4_feed(self):
        links = (
            CONFERENCE,
            f"{CONFERENCE}/",
            f"{CONFERENCE}?sort=name",
            f"{CONFERENCE}/ethics",
            f"{CONFERENCE}/podcast/webm-hq.xml",
            f"{CONFERENCE}/podcast/av1-lq.xml",
            CCC_FEED_URL,
        )
        for link in links:
            with self.subTest(link), serve({CCC_FEED_URL: ccc()}):
                [found] = discovery.discover(link)
                self.assertEqual((found.feed.url, found.feed.kind), (CCC_FEED_URL, FeedKind.CCC))
                self.assertEqual(found.episode, "")

    def test_a_conference_s_page_becomes_the_feed_s_alias(self):
        with serve({CCC_FEED_URL: ccc()}):
            [found] = discovery.discover(f"{CONFERENCE}?sort=name")
        self.assertEqual(found.aliases, (CONFERENCE,))

    def test_a_folder_s_page_leads_to_its_one_conference(self):
        folder = "https://media.ccc.de/b/congress/2026"
        sort = '<a href="/c/40c3?sort=name">Name</a><a href="/c/40c3?sort=date">Date</a>'
        webm = f"{CONFERENCE}/podcast/webm-hq.xml"
        feeds = f'<link rel="alternate" type="application/rss+xml" href="{webm}">'
        # A conference without talks links no feed.
        for page in (feeds + sort, sort):
            with self.subTest(page), serve({folder: page, webm: ccc(), CCC_FEED_URL: ccc()}):
                [found] = discovery.discover(folder)
                self.assertEqual(found.feed.url, CCC_FEED_URL)
                self.assertEqual(found.aliases, (CONFERENCE,))

    def test_a_folder_of_several_conferences_or_none_leads_to_no_feed(self):
        folder = "https://media.ccc.de/b/congress"
        several = '<a href="/c/39c3">39C3</a><a href="/c/40c3">40C3</a>'
        for routes in ({folder: several}, {folder: "<p>Empty</p>"}, {}):
            with self.subTest(routes), serve({CCC_FEED_URL: ccc()} | routes):
                self.assertRaises(discovery.DiscoveryError, discovery.discover, folder)

    def test_a_folder_the_site_cannot_serve_now_is_unavailable(self):
        folder = "https://media.ccc.de/b/congress/2025"
        with serve({folder: httpx2.Response(503)}):
            with self.assertRaises(discovery.DiscoveryError) as raised:
                discovery.discover(folder)
        self.assertEqual(raised.exception.reason, "unavailable")

    def test_an_audio_feed_stays_what_it_is(self):
        url = f"{CONFERENCE}/podcast/mp3.xml"
        with serve({url: ccc().replace("video/mp4", "audio/mpeg")}):
            [found] = discovery.discover(url)
        self.assertEqual((found.feed.url, found.feed.kind), (url, FeedKind.PODCAST))

    def test_a_talk_s_link_leads_to_the_talk_and_its_conference(self):
        routes = {
            TALK_API: ccc_event("opening"),
            CCC_FEED_URL: ccc(ccc_talk("closing"), ccc_talk("opening")),
        }
        with serve(routes):
            item = discovery.item(TALK)

        self.assertEqual(item.entry.title, "Talk opening")
        self.assertEqual(item.found.feed.url, CCC_FEED_URL)
        self.assertEqual(item.found.aliases, ())

    def test_a_talk_without_an_mp4_file_offers_its_conference_alone(self):
        routes = {TALK_API: ccc_event("opening"), CCC_FEED_URL: ccc(ccc_talk("closing"))}
        with serve(routes):
            [found] = discovery.discover(TALK)
            with self.assertRaisesMessage(discovery.DiscoveryError, "not_an_item"):
                discovery.item_in(TALK, [found])

    def test_an_unknown_talk_is_not_found(self):
        with serve({}), self.assertRaisesMessage(discovery.DiscoveryError, "not_found"):
            discovery.discover(TALK)

    def test_an_answer_without_a_conference_is_not_found(self):
        for answer in ({"x": 1}, {"guid": "x"}, {"guid": 1, "conference_url": 2}):
            with (
                self.subTest(answer),
                serve({TALK_API: answer}),
                self.assertRaisesMessage(discovery.DiscoveryError, "not_found"),
            ):
                discovery.discover(TALK)


class NoTalksTest(TestCase):
    """The feed answers the same for a conference without talks and for an unknown one."""

    def test_a_conference_without_talks_can_be_subscribed_to(self):
        api = {"acronym": "40c3", "title": "40C3: Model Citizens", "events": []}
        with serve({CCC_FEED_URL: CCC_NO_TALKS, CONFERENCE_API: api}):
            [found] = discovery.discover(CONFERENCE)

        feed = found.feed
        self.assertEqual((feed.title, feed.kind), ("40C3: Model Citizens", FeedKind.CCC))
        self.assertEqual((feed.page_url, feed.entries), (CONFERENCE, []))

    def test_its_first_talks_arrive_with_the_next_poll(self):
        alice = baker.make(User)
        api = {"title": "40C3: Model Citizens"}
        with serve({CCC_FEED_URL: CCC_NO_TALKS, CONFERENCE_API: api}):
            [found] = discovery.discover(CONFERENCE)
        subscription, _created = library.subscribe(alice, found)

        with serve({CCC_FEED_URL: ccc(ccc_talk("opening"), ccc_talk("keynote"))}):
            refresh.refresh(subscription.feed)

        titles = PlaybackState.objects.filter(user=alice).values_list("entry__title", flat=True)
        self.assertCountEqual(titles, ["Talk opening", "Talk keynote"])
        self.assertEqual(Feed.objects.get().title, "40C3: Model Citizens")

    def test_an_unknown_conference_is_not_found(self):
        with (
            serve({CCC_FEED_URL: CCC_NO_TALKS}),
            self.assertRaisesMessage(discovery.DiscoveryError, "gone"),
        ):
            discovery.discover(CONFERENCE)

    def test_an_unreachable_api_is_no_missing_conference(self):
        for answer in (httpx2.Response(503), "<html></html>", ["x"], {"title": None}):
            with self.subTest(answer), serve({CCC_FEED_URL: CCC_NO_TALKS, CONFERENCE_API: answer}):
                self.assertEqual(refresh.poll(CCC_FEED_URL).error, "unavailable")


class LibraryTest(TestCase):
    def setUp(self):
        self.alice = baker.make(User)

    def subscribe(self, *talks: str) -> Feed:
        with serve({CCC_FEED_URL: ccc(*talks)}):
            [found] = discovery.discover(CONFERENCE)
        subscription, _created = library.subscribe(self.alice, found, existing="all")
        return subscription.feed

    def test_a_talk_uploaded_again_stays_one_entry_with_the_new_file(self):
        feed = self.subscribe(ccc_talk("opening"))
        again = ccc(ccc_talk("opening", uploaded=2)).replace("_hd.mp4", "_v2_hd.mp4")
        with serve({CCC_FEED_URL: again}):
            refresh.refresh(feed)

        entry = Entry.objects.get(feed=feed)
        self.assertEqual(entry.media_url, FILE.replace("_hd.mp4", "_v2_hd.mp4"))

    def test_saving_a_talk_delivers_the_other_new_talks_to_subscribers(self):
        # Talks are released in any order, so a new one may be older than the newest stored.
        self.subscribe(ccc_talk("late", day=29))
        bob = baker.make(User)
        body = ccc(ccc_talk("late", day=29), ccc_talk("opening"), ccc_talk("early"))
        with serve({TALK_API: ccc_event("opening"), CCC_FEED_URL: body}):
            library.save(bob, discovery.item(TALK), "inbox")

        received = PlaybackState.objects.filter(user=self.alice)
        self.assertCountEqual(
            received.values_list("entry__title", flat=True),
            ["Talk late", "Talk opening", "Talk early"],
        )
        self.assertEqual(bob.saved.get().title, "Talk opening")

    def test_the_platform_switched_off_takes_no_subscription(self):
        Platforms.objects.update_or_create(pk=1, defaults={"ccc": False})
        with self.assertRaises(library.PlatformOffError):
            self.subscribe()

    def test_the_detail_offers_the_video_and_its_page(self):
        entry = Entry.objects.get(feed=self.subscribe())
        self.client.force_login(self.alice)

        detail = self.client.get(f"/inbox/{entry.pk}/")
        self.assertContains(detail, "video-cue")
        self.assertContains(detail, "Open on media.ccc.de")
        self.assertContains(detail, f'href="{TALK}"')

    def start(self, routes: dict):
        entry = Entry.objects.get(feed=self.subscribe())
        self.client.force_login(self.alice)
        with serve(routes):
            return self.client.post(reverse("player:start"), {"entry": entry.pk})

    def test_a_start_offers_the_sound_in_the_language_of_the_video(self):
        # A translation has a file of its own; the video's first language is the one it plays.
        mp3 = "audio/mpeg"
        event = ccc_event(
            "opening",
            ccc_recording("mp3-translated/eng.mp3", mp3, "eng"),
            ccc_recording("opus/deu.opus", "audio/opus", "deu"),
            ccc_recording("mp3/deu.mp3", mp3, "deu"),
            ccc_recording("h264-hd/40c3-opening_hd.mp4", language="deu-eng"),
        )
        dock = self.start({SOUND_API: event})

        self.assertContains(dock, FILE)
        self.assertContains(dock, "congress/2026/mp3/deu.mp3")
        self.assertNotContains(dock, "eng.mp3")

    def test_a_start_plays_the_original_when_the_feed_names_a_translation(self):
        mp3 = "audio/mpeg"
        event = ccc_event(
            "opening",
            ccc_recording("h264-hd/40c3-opening_hd.mp4", language="fra"),
            ccc_recording("slides-h264-hd/original_slides.mp4")
            | {"high_quality": True, "folder": "slides-h264-hd"},
            ccc_recording("h264-sd/original_sd.mp4", language="deu-eng"),
            ccc_recording("h264-hd/original_hd.mp4", language="deu-eng") | {"high_quality": True},
            ccc_recording("mp3/fra.mp3", mp3, "fra"),
            ccc_recording("mp3/deu.mp3", mp3, "deu"),
        )
        dock = self.start({SOUND_API: event})

        self.assertContains(dock, "h264-hd/original_hd.mp4")
        self.assertContains(dock, "mp3/deu.mp3")
        self.assertNotContains(dock, FILE)
        self.assertNotContains(dock, "fra.mp3")

    def test_a_talk_plays_without_its_sound_when_none_fits(self):
        mp3 = "audio/mpeg"
        video = ccc_recording("h264-hd/40c3-opening_hd.mp4")
        answers = {
            "unreachable": httpx2.Response(503),
            "translation alone": ccc_event(
                "opening", video, ccc_recording("mp3/eng.mp3", mp3, "eng")
            ),
            "another video": ccc_event("opening", ccc_recording("mp3/deu.mp3", mp3)),
            "http": ccc_event(
                "opening", video, video | {"mime_type": mp3, "recording_url": "http://x.org/a.mp3"}
            ),
            "broken address": ccc_event("opening", video | {"recording_url": "https://[x/a.mp4"}),
            "malformed": {"recordings": [1, {}, {"mime_type": mp3, "language": 3}]},
        }
        for name, answer in answers.items():
            with self.subTest(name):
                dock = self.start({SOUND_API: answer})
                self.assertContains(dock, FILE)
                self.assertNotContains(dock, ".mp3")

    def test_a_talk_shows_its_large_picture_before_the_small_one(self):
        entry = Entry.objects.get(feed=self.subscribe())
        picture = "https://static.media.ccc.de/media/congress/2026/opening"
        self.assertEqual(
            pictures.candidates(entry)[:2], [f"{picture}_preview.jpg", f"{picture}.jpg"]
        )

    def test_the_site_s_icon_stands_in_for_a_conference_s_missing_logo(self):
        # The feed names logo.png even where the conference has only an SVG.
        site = "icon https://media.ccc.de"
        feed = self.subscribe()
        self.assertEqual(pictures.source_icons(feed), [site])

        feed.icon_url = "https://static.media.ccc.de/media/congress/2026/logo.png"
        self.assertEqual(pictures.source_icons(feed), [feed.icon_url, site])

    def test_the_offer_of_a_conference_falls_back_to_the_site_s_icon_too(self):
        logo = "https://static.media.ccc.de/media/congress/2026/logo.png"
        body = ccc().replace("<item>", f"<image><url>{logo}</url></image><item>", 1)
        self.client.force_login(self.alice)
        with serve({CCC_FEED_URL: body}):
            page = self.client.get("/add/", {"url": CONFERENCE})

        self.assertContains(page, pictures.url([logo, "icon https://media.ccc.de"]))
