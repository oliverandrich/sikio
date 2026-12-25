# SPDX-License-Identifier: AGPL-3.0-or-later
import httpx2
from django.test import SimpleTestCase, TestCase

from sikio.feeds import discovery
from sikio.feeds.discovery import DiscoveryError
from sikio.models import DescriptionFormat
from tests.feed_fixtures import PODCAST_PAGE, PODCAST_SITE, described, podcast, youtube
from tests.test_feeds_discovery import (
    CHANNEL_FEED,
    CHANNEL_PAGE,
    OEMBED,
    alternate,
    channel_page,
    page,
    serve,
)

FEED = "https://example.org/feed.xml"
WATCH = "https://www.youtube.com/watch"
OTHER_VIDEO = "zyxwvutsrqp"


def youtube_routes(**extra) -> dict:
    oembed = {
        "author_url": CHANNEL_PAGE,
        "title": "An older video",
        "thumbnail_url": "https://i.ytimg.example/older.jpg",
    }
    return {CHANNEL_FEED: youtube(), CHANNEL_PAGE: channel_page(), OEMBED: oembed} | extra


class YouTubeItemTest(TestCase):
    def test_a_video_in_its_channels_feed_is_that_entry(self):
        with serve(youtube_routes()):
            item = discovery.item("https://youtu.be/abcdefghijk")
        self.assertEqual(item.external_id, "yt:video:abcdefghijk")
        self.assertEqual(item.found.feed.url, CHANNEL_FEED)
        self.assertEqual(len(item.found.feed.entries), 1)

    def test_an_older_video_is_built_from_oembed_and_dated_by_its_page(self):
        watch = page('<meta itemprop="datePublished" content="2025-03-04T10:00:00-08:00">')
        with serve(youtube_routes(**{WATCH: watch})):
            item = discovery.item(f"https://www.youtube.com/shorts/{OTHER_VIDEO}")

        entry = item.entry
        self.assertEqual(item.external_id, f"yt:video:{OTHER_VIDEO}")
        self.assertEqual(
            (entry.title, entry.video_id, entry.short), ("An older video", OTHER_VIDEO, True)
        )
        self.assertEqual(entry.image_url, "https://i.ytimg.example/older.jpg")

        assert entry.published_at
        self.assertEqual(entry.published_at.isoformat(), "2025-03-04T18:00:00+00:00")

    def test_an_older_video_takes_its_description_from_its_page(self):
        watch = described("What the older video is about.\n\n00:00 Start")
        with serve(youtube_routes(**{WATCH: watch})):
            entry = discovery.item(f"https://www.youtube.com/watch?v={OTHER_VIDEO}").entry

        self.assertEqual(entry.description, "What the older video is about.\n\n00:00 Start")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertEqual(entry.excerpt, "What the older video is about. 00:00 Start")

    def test_an_older_video_without_a_date_stays_undated(self):
        with serve(youtube_routes(**{WATCH: page("<title>Before you continue</title>")})):
            item = discovery.item(f"https://www.youtube.com/watch?v={OTHER_VIDEO}")
        entry = item.entry
        self.assertIsNone(entry.published_at)
        self.assertFalse(entry.short)

    def test_a_channel_link_is_no_item(self):
        with serve(youtube_routes()), self.assertRaises(DiscoveryError) as raised:
            discovery.item(CHANNEL_PAGE)
        self.assertEqual(raised.exception.reason, "not_an_item")


BLOG_POST = "https://blog.example.org/2026/one-and-two/"
BLOG_FEED = "https://blog.example.org/feed/"


def podigee_player(episode: str) -> str:
    """The script a site embeds an episode of Podigee with."""

    return (
        '<script class="podigee-podcast-player" src="https://player.podigee-cdn.net/player.js" '
        f'data-configuration="{episode}/embed?context=external"></script>'
    )


class PodigeePlayerItemTest(TestCase):
    """A blog that links an old feed and embeds its newer episodes in Podigee's player."""

    def routes(self, *players: str, head: str = alternate(BLOG_FEED)) -> dict:
        return {
            BLOG_POST: page(head, "".join(players)),
            BLOG_FEED: podcast("Old feed"),
            PODCAST_PAGE: page(alternate(FEED)),
            FEED: podcast(),
        }

    def test_the_embedded_episode_is_the_item_and_its_feed_comes_first(self):
        with serve(self.routes(podigee_player(PODCAST_PAGE))):
            found = discovery.discover(BLOG_POST)

        self.assertEqual([each.feed.url for each in found], [FEED, BLOG_FEED])

        item = discovery.item_in(BLOG_POST, found)
        self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))
        self.assertNotIn(BLOG_POST, item.found.aliases)

    def test_a_page_without_a_feed_link_leads_to_the_embedded_episode(self):
        with serve(self.routes(podigee_player(PODCAST_PAGE), head="")):
            item = discovery.item(BLOG_POST)
        self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))

    def test_a_player_shown_twice_is_one_episode(self):
        with serve(self.routes(podigee_player(PODCAST_PAGE) * 2)):
            self.assertEqual(discovery.item(BLOG_POST).found.feed.url, FEED)

    def test_a_page_with_several_players_is_no_item(self):
        other = podigee_player("https://show.example.org/2-other")
        requested: list[str] = []
        with serve(self.routes(podigee_player(PODCAST_PAGE), other), requested):
            found = discovery.discover(BLOG_POST)
        self.assertEqual([each.feed.url for each in found], [BLOG_FEED])
        self.assertNotIn(PODCAST_PAGE, requested)

        with self.assertRaises(DiscoveryError):
            discovery.item_in(BLOG_POST, found)

    def test_an_entry_of_the_linked_feed_needs_no_player(self):
        routes = self.routes() | {PODCAST_PAGE: page(alternate(FEED), podigee_player(BLOG_POST))}
        requested: list[str] = []
        with serve(routes, requested):
            item = discovery.item(PODCAST_PAGE)

        self.assertEqual(item.found.feed.url, FEED)
        self.assertNotIn(BLOG_POST, requested)

    def test_an_episode_that_cannot_be_found_leaves_the_linked_feed(self):
        gone = podigee_player("https://show.example.org/gone")
        # A page that links a feed without an entry for it.
        unlisted = podigee_player("https://show.example.org/unlisted")
        extra = {"https://show.example.org/unlisted": page(alternate(FEED))}

        for player in (gone, unlisted):
            with self.subTest(player), serve(self.routes(player) | extra):
                found = discovery.discover(BLOG_POST)
                self.assertEqual([each.feed.url for each in found], [BLOG_FEED])

    def test_a_start_page_is_no_episode(self):
        # The site's root, and the page the linked feed names as its show's.
        show = "https://blog.example.org/show/"
        linked = podcast("Old feed").replace(PODCAST_SITE, show)
        for link in ("https://blog.example.org/", show):
            body = page(alternate(BLOG_FEED), podigee_player(PODCAST_PAGE))
            with self.subTest(link), serve(self.routes() | {link: body, BLOG_FEED: linked}):
                found = discovery.discover(link)
                self.assertEqual([each.feed.url for each in found], [BLOG_FEED])

                with self.assertRaises(DiscoveryError):
                    discovery.item_in(link, found)

    def test_a_start_page_without_a_feed_link_leads_to_the_embedded_podcast(self):
        start = "https://blog.example.org/"
        with serve(self.routes() | {start: page("", podigee_player(PODCAST_PAGE))}):
            found = discovery.discover(start)
        self.assertEqual([each.feed.url for each in found], [FEED])

        with self.assertRaises(DiscoveryError):
            discovery.item_in(start, found)

    def test_an_episode_page_that_moved_is_found_at_its_new_address(self):
        moved = "https://show.example.org/1-one-and-two"
        redirect = httpx2.Response(301, headers={"Location": PODCAST_PAGE})
        with serve(self.routes(podigee_player(moved)) | {moved: redirect}):
            item = discovery.item(BLOG_POST)
        self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))

    def test_a_link_that_redirects_to_a_listed_episode_needs_no_player(self):
        old = "https://example.org/old-link"
        redirect = httpx2.Response(301, headers={"Location": PODCAST_PAGE})
        body = page(alternate(FEED), podigee_player(BLOG_POST))
        requested: list[str] = []
        with serve(self.routes() | {old: redirect, PODCAST_PAGE: body}, requested):
            item = discovery.item(old)

        self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))
        self.assertNotIn(BLOG_POST, requested)

    def test_the_embedded_podcast_keeps_the_addresses_the_page_links(self):
        moved = "https://example.org/moved.xml"
        redirect = httpx2.Response(301, headers={"Location": FEED})
        routes = self.routes(podigee_player(PODCAST_PAGE), head=alternate(moved))
        with serve(routes | {moved: redirect}):
            [found] = discovery.discover(BLOG_POST)

        self.assertEqual(found.feed.url, FEED)
        self.assertIn(moved, found.aliases)

    def test_a_player_configured_by_a_script_counts_as_another_player(self):
        script = '<script class="podigee-podcast-player" data-configuration="config"></script>'
        with serve(self.routes(podigee_player(PODCAST_PAGE), script)):
            found = discovery.discover(BLOG_POST)
        self.assertEqual([each.feed.url for each in found], [BLOG_FEED])

    def test_a_player_configured_by_a_script_is_ignored(self):
        script = '<script class="podigee-podcast-player" data-configuration="config"></script>'
        with serve(self.routes(script)):
            self.assertEqual(len(discovery.discover(BLOG_POST)), 1)


DJANGOTV_VIDEO = "https://djangotv.com/videos/djangocon-us/2026/a-good-talk/"
PYVIDEO_VIDEO = "https://pyvideo.org/north-bay-python-2026/a-good-talk.html"


def djangotv_page(video_id: str) -> str:
    """A DjangoTV video page: its head names the embed, and it links no feed."""

    embed = f"https://www.youtube.com/embed/{video_id}"
    return page(
        f'<meta property="og:video" content="{embed}">'
        f'<meta property="og:video:url" content="{embed}">'
        '<link rel="alternate" type="text/markdown" href="transcript.md">',
        f'<lite-youtube videoid="{video_id}"></lite-youtube>',
    )


def pyvideo_page(src: str) -> str:
    """A PyVideo video page: a player in a frame, and links to feeds without a file to play."""

    return page(
        alternate("https://pyvideo.org/feeds/all.rss.xml"), f'<iframe src="{src}"></iframe>'
    )


class VideoIndexItemTest(TestCase):
    def test_a_video_page_leads_to_its_youtube_video(self):
        pages = {
            DJANGOTV_VIDEO: djangotv_page("abcdefghijk"),
            PYVIDEO_VIDEO: pyvideo_page("https://www.youtube.com/embed/abcdefghijk"),
        }

        for link, body in pages.items():
            with self.subTest(link), serve(youtube_routes(**{link: body})):
                item = discovery.item(link)
                self.assertEqual(item.external_id, "yt:video:abcdefghijk")
                self.assertEqual(item.entry.title, "A good video")
                self.assertEqual(item.found.feed.url, CHANNEL_FEED)
                self.assertNotIn(link, item.found.aliases)

    def test_a_video_its_channels_feed_no_longer_lists_is_built_from_oembed(self):
        with serve(youtube_routes(**{DJANGOTV_VIDEO: djangotv_page(OTHER_VIDEO)})):
            item = discovery.item(DJANGOTV_VIDEO)
        self.assertEqual(item.external_id, f"yt:video:{OTHER_VIDEO}")
        self.assertEqual((item.entry.title, item.entry.short), ("An older video", False))

    def test_the_video_page_is_read_once(self):
        requested: list[str] = []
        with serve(youtube_routes(**{DJANGOTV_VIDEO: djangotv_page("abcdefghijk")}), requested):
            discovery.item(DJANGOTV_VIDEO)
        self.assertEqual(requested.count(DJANGOTV_VIDEO), 1)

    def test_a_malformed_link_on_the_page_hides_no_video(self):
        for tag in (
            '<a href="http://[host">x</a>',
            '<link rel="alternate" href="http://[host">',
            '<link rel="icon" href="http://[host">',
            '<iframe src="http://[host"></iframe>',
        ):
            body = tag + djangotv_page("abcdefghijk")
            with self.subTest(tag), serve(youtube_routes(**{DJANGOTV_VIDEO: body})):
                self.assertEqual(discovery.item(DJANGOTV_VIDEO).external_id, "yt:video:abcdefghijk")

    def test_only_a_youtube_embed_with_a_video_id_counts(self):
        frames = (
            '<iframe src="https://player.example.org/embed/abcdefghijk"></iframe>'
            '<iframe src="https://www.youtube.com/embed/no"></iframe>'
            '<iframe src="https://www.youtube.com/embed/videoseries?list=PL1"></iframe>'
            '<iframe src="https://www.youtube.com/embed/live_stream?channel=UC1"></iframe>'
            f'<iframe src="https://www.youtube.com/embed/{OTHER_VIDEO}?rel=0"></iframe>'
        )
        with serve(youtube_routes(**{PYVIDEO_VIDEO: page("", frames)})):
            item = discovery.item(PYVIDEO_VIDEO)

        self.assertEqual(item.external_id, f"yt:video:{OTHER_VIDEO}")

    def test_a_page_without_a_youtube_video_leads_nowhere(self):
        pages = {
            "https://djangotv.com/conferences/djangocon-us/": page("<title>DjangoCon US</title>"),
            PYVIDEO_VIDEO: pyvideo_page("https://player.vimeo.com/video/269018080"),
            "https://pyvideo.org/a/b.html": pyvideo_page("https://www.youtube.com/embed/no"),
            "https://pyvideo.org/a/c.html": pyvideo_page("https://[broken/embed/abcdefghijk"),
        }

        for link, body in pages.items():
            with self.subTest(link), serve(youtube_routes(**{link: body})):
                with self.assertRaises(DiscoveryError) as raised:
                    discovery.item(link)
                self.assertEqual(raised.exception.reason, "not_found")

    def test_a_video_embedded_on_another_site_does_not_hide_its_feed(self):
        embed = '<iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>'
        routes = youtube_routes(**{PODCAST_PAGE: page(alternate(FEED), embed), FEED: podcast()})
        with serve(routes):
            item = discovery.item(PODCAST_PAGE)
        self.assertEqual(item.found.feed.url, FEED)


class AppleItemTest(TestCase):
    def test_an_episode_link_names_its_feed_and_guid(self):
        lookup = {
            "results": [
                {"wrapperType": "track", "kind": "podcast", "feedUrl": FEED},
                {"wrapperType": "podcastEpisode", "trackId": 456, "episodeGuid": "episode-1"},
            ]
        }
        with serve({"https://itunes.apple.com/lookup": lookup, FEED: podcast()}):
            item = discovery.item("https://podcasts.apple.com/de/podcast/small-hours/id123?i=456")

        self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))

    def test_a_show_link_is_no_item(self):
        lookup = {"results": [{"feedUrl": FEED}]}
        routes = {"https://itunes.apple.com/lookup": lookup, FEED: podcast()}
        with serve(routes), self.assertRaises(DiscoveryError) as raised:
            discovery.item("https://podcasts.apple.com/de/podcast/small-hours/id123")
        self.assertEqual(raised.exception.reason, "not_an_item")


class PageItemTest(TestCase):
    def test_an_episode_page_finds_the_entry_that_links_it(self):
        episode = page(alternate(FEED))
        for link in (PODCAST_PAGE, PODCAST_PAGE + "/", PODCAST_PAGE + "#notes"):
            with self.subTest(link=link), serve({link.split("#")[0]: episode, FEED: podcast()}):
                item = discovery.item(link)
                self.assertEqual((item.found.feed.url, item.external_id), (FEED, "episode-1"))

    def test_a_show_page_or_a_feed_is_no_item(self):
        for link, routes in (
            (PODCAST_SITE, {PODCAST_SITE: page(alternate(FEED)), FEED: podcast()}),
            (FEED, {FEED: podcast()}),
        ):
            with (
                self.subTest(link=link),
                serve(routes),
                self.assertRaises(DiscoveryError) as raised,
            ):
                discovery.item(link)

            self.assertEqual(raised.exception.reason, "not_an_item")


class UnsafeItemTest(SimpleTestCase):
    def test_an_unsafe_link_is_refused(self):
        with self.assertRaises(DiscoveryError) as raised:
            discovery.item("ftp://example.org/x")
        self.assertEqual(raised.exception.reason, "UnsafeURLError")


class SaveTest(TestCase):
    def setUp(self):
        from model_bakery import baker

        from sikio.models import User

        self.alice = baker.make(User)

    def item(self):
        with serve(youtube_routes()):
            return discovery.item("https://youtu.be/abcdefghijk")

    def test_an_item_is_saved_without_a_subscription_and_stays_new(self):
        from sikio import library
        from sikio.models import PlaybackState, Subscription

        entry = library.save(self.alice, self.item(), "inbox")
        self.assertEqual(list(self.alice.saved.all()), [entry])
        self.assertFalse(Subscription.objects.exists())

        state = PlaybackState.objects.get(user=self.alice, entry=entry)
        self.assertEqual((state.status, state.queue_rank), ("new", None))

    def test_the_queue_takes_it_at_its_end(self):
        from sikio import library
        from sikio.models import PlaybackState

        entry = library.save(self.alice, self.item(), "queue")
        self.assertIsNotNone(PlaybackState.objects.get(user=self.alice, entry=entry).queue_rank)

    def test_a_platform_switched_off_saves_nothing(self):
        from sikio import library
        from sikio.models import Platforms

        Platforms.objects.update_or_create(pk=1, defaults={"youtube": False})

        with self.assertRaises(library.PlatformOffError):
            library.save(self.alice, self.item(), "inbox")
        self.assertFalse(self.alice.saved.exists())


class SavedOldItemTest(TestCase):
    """An item its feed's page no longer lists reaches the saving account alone."""

    def test_subscribers_of_its_feed_receive_nothing(self):
        from datetime import UTC, datetime

        from model_bakery import baker

        from sikio import library
        from sikio.feeds import store
        from sikio.feeds.parser import ParsedEntry, ParsedFeed
        from sikio.models import Delivery, DescriptionFormat, FeedKind, PlaybackState, User

        def parsed(external_id: str, year: int) -> ParsedFeed:
            entry = ParsedEntry(
                external_id=external_id,
                title=external_id,
                description_format=DescriptionFormat.HTML,
                media_url=f"https://audio.example.org/{external_id}.mp3",
                published_at=datetime(year, 1, 1, tzinfo=UTC),
            )
            return ParsedFeed(
                url="https://example.org/feed.xml",
                title="Show",
                kind=FeedKind.PODCAST,
                icon_url="https://img.example.org/show.jpg",
                entries=[entry],
            )

        alice, bob = baker.make(User), baker.make(User)
        feed = store.store(parsed("current", 2026)).feed
        baker.make("sikio.Subscription", user=bob, feed=feed, delivery=Delivery.QUEUE)
        item = discovery.Item(discovery.Found(parsed("old", 2020)), "old")
        library.save(alice, item, "inbox")

        self.assertTrue(alice.saved.filter(external_id="old").exists())
        self.assertFalse(PlaybackState.objects.filter(user=bob, entry__external_id="old").exists())
