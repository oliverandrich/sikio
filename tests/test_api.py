# SPDX-License-Identifier: AGPL-3.0-or-later
"""The extension API's contract, as sikio-extension's api.mjs and docs/api.md state it."""

from unittest import mock

import httpx2
from django.test import TestCase
from model_bakery import baker

from sikio import api, extensions, pictures
from sikio.models import BlockedEntry, Feed, FeedAlias, Platforms, PlaybackState, Subscription, User
from tests.feed_fixtures import PODCAST_PAGE, podcast, podcast_naming
from tests.test_feeds_discovery import CHANNEL, CHANNEL_FEED, alternate, page, serve
from tests.test_item import PYVIDEO_VIDEO, pyvideo_page, youtube_routes
from tests.utils import FIREFOX, VERIFIER, challenge

FEED = "https://example.org/feed.xml"
SHOW = "https://example.org/show"


def picture_path(*urls: str) -> str:
    """The API's path to the first of `urls` that loads."""

    return f"/api/v1/pictures/{pictures.reference(list(urls))}"


class ApiTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User)
        code = extensions.authorize(self.alice, FIREFOX, challenge(), None)
        token = extensions.exchange(code, VERIFIER, FIREFOX)
        assert token
        self.headers = {"Authorization": f"Bearer {token}"}

    def get(self, path: str):
        return self.client.get(f"/api/v1/{path}", headers=self.headers)

    def post(self, path: str, body):
        return self.client.post(
            f"/api/v1/{path}", body, content_type="application/json", headers=self.headers
        )


class SubscriptionsTest(ApiTestCase):
    def test_the_account_s_sources_carry_their_identifiers(self):
        feed = baker.make(
            Feed,
            url=CHANNEL_FEED,
            kind="youtube",
            title="A channel",
            page_url=f"https://www.youtube.com/channel/{CHANNEL}",
        )
        FeedAlias.objects.create(feed=feed, url="https://example.org/old.xml")
        baker.make(Subscription, user=self.alice, feed=feed)
        baker.make(Subscription, feed=baker.make(Feed, url="https://example.org/theirs.xml"))

        self.assertEqual(
            self.get("subscriptions").json(),
            {
                "subscriptions": [
                    {
                        "feed_url": CHANNEL_FEED,
                        "aliases": ["https://example.org/old.xml"],
                        "kind": "youtube",
                        "title": "A channel",
                        "page_url": f"https://www.youtube.com/channel/{CHANNEL}",
                        "channel_id": CHANNEL,
                    }
                ]
            },
        )

    def test_the_newest_subscription_comes_first_with_its_aliases_by_url(self):
        older = baker.make(Feed, url="https://example.org/a.xml", title="A", kind="podcast")
        newer = baker.make(Feed, url="https://example.org/b.xml", title="B", kind="podcast")
        FeedAlias.objects.create(feed=newer, url="https://example.org/z.xml")
        FeedAlias.objects.create(feed=newer, url="https://example.org/y.xml")
        baker.make(Subscription, user=self.alice, feed=older)
        baker.make(Subscription, user=self.alice, feed=newer)

        listed = self.get("subscriptions").json()["subscriptions"]

        self.assertEqual([each["title"] for each in listed], ["B", "A"])
        self.assertEqual(
            listed[0]["aliases"], ["https://example.org/y.xml", "https://example.org/z.xml"]
        )

    def test_a_podcast_names_no_channel(self):
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url=FEED, kind="podcast"))
        [source] = self.get("subscriptions").json()["subscriptions"]
        self.assertIsNone(source["channel_id"])

    def test_every_endpoint_wants_a_token(self):
        self.headers = {}

        for method, path in (
            ("get", "subscriptions"),
            ("post", "subscriptions/match"),
            ("post", "lookup"),
            ("post", "subscriptions"),
            ("post", "items"),
            ("get", f"pictures/{pictures.reference(['https://img.example.org/1.jpg'])}"),
        ):
            with self.subTest(path=path):
                answer = self.get(path) if method == "get" else self.post(path, {})
                self.assertEqual(
                    (answer.status_code, answer.json()), (401, {"error": "invalid_token"})
                )


class MatchTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        feed = baker.make(Feed, url="https://Example.org/feed.xml", kind="podcast")
        FeedAlias.objects.create(feed=feed, url="https://example.org/old.xml")
        baker.make(Subscription, user=self.alice, feed=feed)
        baker.make(
            Subscription, user=self.alice, feed=baker.make(Feed, url=CHANNEL_FEED, kind="youtube")
        )

    def test_the_sent_values_the_account_subscribes_to_come_back_as_sent(self):
        sent = [
            "http://EXAMPLE.org:80/feed.xml/?#top",
            "https://example.org/old.xml",
            "https://example.org/other.xml",
            "https://example.org/feed.xml?page=2",
        ]
        answer = self.post(
            "subscriptions/match", {"feed_urls": sent, "channel_ids": [CHANNEL, "UCother"]}
        )

        self.assertEqual(
            answer.json(),
            {"feed_urls": sent[:2], "channel_ids": [CHANNEL]},
        )

    def test_anything_but_two_short_lists_of_strings_is_invalid(self):
        for body in (
            {"feed_urls": []},
            {"feed_urls": "x", "channel_ids": []},
            {"feed_urls": [1], "channel_ids": []},
            {"feed_urls": ["x"] * 51, "channel_ids": []},
            [],
        ):
            with self.subTest(body=str(body)[:40]):
                answer = self.post("subscriptions/match", body)
                self.assertEqual(
                    (answer.status_code, answer.json()), (400, {"error": "invalid_request"})
                )


class LookupTest(ApiTestCase):
    def test_a_show_page_offers_its_feed_and_no_item(self):
        routes = {SHOW: page(alternate(FEED)), FEED: podcast()}
        with serve(routes):
            answer = self.post("lookup", {"url": SHOW})

        self.assertEqual(
            answer.json(),
            {
                "sources": [
                    {
                        "feed_url": FEED,
                        "kind": "podcast",
                        "title": "Small Hours",
                        "icon_url": "https://img.example.org/show.jpg",
                        "picture_url": picture_path("https://img.example.org/show.jpg"),
                        "subscribed": False,
                    }
                ],
                "item": None,
            },
        )

    def test_an_episode_page_names_the_item_and_where_the_account_has_it(self):
        routes = {PODCAST_PAGE: page(alternate(FEED)), FEED: podcast()}
        with serve(routes):
            first = self.post("lookup", {"url": PODCAST_PAGE}).json()
        self.assertEqual(
            first["item"],
            {
                "title": "One & two",
                "source": "Small Hours",
                "picture_url": picture_path(
                    "https://img.example.org/1.jpg", "https://img.example.org/show.jpg"
                ),
                "published": "2026-09-18T09:00:00+00:00",
                "duration": 3723,
                "place": None,
            },
        )

        with serve(routes):
            self.post("subscriptions", {"feed_url": FEED})
            second = self.post("lookup", {"url": PODCAST_PAGE}).json()
        self.assertTrue(second["sources"][0]["subscribed"])
        self.assertEqual(second["item"]["place"], "inbox")

    def test_an_item_without_its_own_image_or_duration_shows_its_sources(self):
        bare = podcast().replace('<itunes:image href="https://img.example.org/1.jpg" />', "")
        bare = bare.replace("<itunes:duration>01:02:03</itunes:duration>", "")
        with serve({PODCAST_PAGE: page(alternate(FEED)), FEED: bare}):
            item = self.post("lookup", {"url": PODCAST_PAGE}).json()["item"]

        self.assertEqual(item["picture_url"], picture_path("https://img.example.org/show.jpg"))
        self.assertIsNone(item["duration"])

    def test_a_video_shows_its_widescreen_thumbnails_first(self):
        with serve(youtube_routes()):
            item = self.post("lookup", {"url": "https://youtu.be/abcdefghijk"}).json()["item"]

        reference = item["picture_url"].removeprefix("/api/v1/pictures/")
        signed = pictures.verify(reference)
        assert signed
        self.assertEqual(
            signed[0][:2],
            [f"https://i.ytimg.com/vi/abcdefghijk/{size}.jpg" for size in pictures.YOUTUBE_SIZES],
        )

    def test_a_pyvideo_page_names_its_youtube_video_and_channel(self):
        body = pyvideo_page("https://www.youtube.com/embed/abcdefghijk")
        with serve(youtube_routes(**{PYVIDEO_VIDEO: body})):
            answer = self.post("lookup", {"url": PYVIDEO_VIDEO}).json()
        self.assertEqual(answer["item"]["title"], "A good video")
        self.assertEqual([source["feed_url"] for source in answer["sources"]], [CHANNEL_FEED])

    def test_a_source_followed_under_an_alias_counts_as_subscribed(self):
        # The account follows the feed at its old URL, which now redirects to FEED.
        moved = "https://example.org/moved.xml"
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url=moved, kind="podcast"))
        redirect = httpx2.Response(301, headers={"Location": FEED})

        with serve({moved: redirect, FEED: podcast()}):
            [source] = self.post("lookup", {"url": moved}).json()["sources"]

        self.assertEqual(source["feed_url"], FEED)
        self.assertTrue(source["subscribed"])

    def test_a_page_that_cannot_be_read_offers_nothing(self):
        with serve({}):
            answer = self.post("lookup", {"url": "https://example.org/gone"})
        self.assertEqual(answer.json(), {"sources": [], "item": None})

    def test_a_page_beyond_the_deadline_counts_as_one_without_sources(self):
        with serve({SHOW: page(alternate(FEED)), FEED: podcast()}):
            with mock.patch.object(api, "DEADLINE", 0):
                answer = self.post("lookup", {"url": SHOW})
        self.assertEqual(answer.json(), {"sources": [], "item": None})

    def test_a_missing_url_is_invalid(self):
        self.assertEqual(self.post("lookup", {"url": 1}).status_code, 400)


class PictureTest(ApiTestCase):
    def test_a_picture_comes_through_sikio(self):
        found = pictures.Picture(type="image/png", body=b"png")
        with mock.patch.object(pictures, "fetch", return_value=found) as fetch:
            answer = self.client.get(
                picture_path("https://img.example.org/1.jpg"), headers=self.headers
            )

        fetch.assert_called_once_with(["https://img.example.org/1.jpg"])
        self.assertEqual((answer.status_code, answer["Content-Type"]), (200, "image/png"))
        self.assertEqual(answer.content, b"png")

    def test_a_picture_that_does_not_load_or_an_unsigned_reference_is_not_found(self):
        with mock.patch.object(pictures, "fetch", return_value=None):
            missing = self.client.get(
                picture_path("https://img.example.org/1.jpg"), headers=self.headers
            )

        forged = self.get("pictures/forged")
        for answer in (missing, forged):
            self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not_found"}))


class SubscribeTest(ApiTestCase):
    def test_subscribing_answers_201_then_200(self):
        with serve({FEED: podcast()}):
            created = self.post("subscriptions", {"feed_url": FEED})
            again = self.post("subscriptions", {"feed_url": FEED})

        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json()["subscription"]["feed_url"], FEED)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(Subscription.objects.filter(user=self.alice).count(), 1)

    def test_an_alias_subscribes_to_its_feed(self):
        moved = "https://example.org/moved.xml"
        # The feed names FEED as its self URL, so it is stored there with `moved` as an alias.
        with serve({moved: podcast_naming(FEED), FEED: podcast_naming(FEED)}):
            answer = self.post("subscriptions", {"feed_url": moved})

        subscription = answer.json()["subscription"]
        self.assertEqual((subscription["feed_url"], subscription["aliases"]), (FEED, [moved]))
        self.assertEqual(Subscription.objects.get(user=self.alice).feed.url, FEED)

    def test_a_page_s_other_feed_is_never_subscribed_instead(self):
        with serve({SHOW: page(alternate(FEED)), FEED: podcast()}):
            answer = self.post("subscriptions", {"feed_url": SHOW})
        self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not_found"}))
        self.assertFalse(Subscription.objects.exists())

    def test_a_platform_switched_off_answers_403(self):
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        with serve({FEED: podcast()}):
            answer = self.post("subscriptions", {"feed_url": FEED})
        self.assertEqual((answer.status_code, answer.json()), (403, {"error": "platform_off"}))

    def test_an_unsafe_feed_url_names_no_feed(self):
        for url in ("", "ftp://example.org/feed.xml"):
            with self.subTest(url=url), serve({}):
                answer = self.post("subscriptions", {"feed_url": url})
                self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not_found"}))

    def test_a_missing_feed_url_is_invalid(self):
        self.assertEqual(self.post("subscriptions", {}).json(), {"error": "invalid_request"})


class ItemsTest(ApiTestCase):
    def test_a_video_is_added_to_the_queue(self):
        with serve(youtube_routes()):
            answer = self.post("items", {"url": "https://youtu.be/abcdefghijk", "at": "queue"})
        self.assertEqual(answer.status_code, 201)
        self.assertEqual(answer.json(), {"item": {"title": "A good video", "place": "queue"}})

        state = PlaybackState.objects.get(user=self.alice)
        self.assertIsNotNone(state.queue_rank)
        self.assertFalse(Subscription.objects.exists())

    def test_a_page_without_an_item_answers_404(self):
        with serve({SHOW: page(alternate(FEED)), FEED: podcast()}):
            answer = self.post("items", {"url": SHOW, "at": "inbox"})
        self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not_found"}))

    def test_a_platform_switched_off_answers_403(self):
        Platforms.objects.update_or_create(pk=1, defaults={"youtube": False})
        with serve(youtube_routes()):
            answer = self.post("items", {"url": "https://youtu.be/abcdefghijk", "at": "inbox"})
        self.assertEqual((answer.status_code, answer.json()), (403, {"error": "platform_off"}))

    def test_an_entry_an_administrator_removed_is_not_found(self):
        feed = baker.make(Feed, url=CHANNEL_FEED, kind="youtube")
        BlockedEntry.objects.create(feed=feed, external_id="yt:video:abcdefghijk")
        with serve(youtube_routes()):
            answer = self.post("items", {"url": "https://youtu.be/abcdefghijk", "at": "inbox"})
        self.assertEqual((answer.status_code, answer.json()), (404, {"error": "not_found"}))

    def test_another_place_is_invalid(self):
        answer = self.post("items", {"url": "https://youtu.be/abcdefghijk", "at": "heard"})
        self.assertEqual((answer.status_code, answer.json()), (400, {"error": "invalid_request"}))
