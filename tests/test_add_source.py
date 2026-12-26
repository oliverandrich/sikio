# SPDX-License-Identifier: AGPL-3.0-or-later
import json
import re
from unittest import mock

import httpx2
from django.core import signing
from django.test import TestCase
from model_bakery import baker

from sikio import library, sources
from sikio.feeds import discovery
from sikio.models import (
    Delivery,
    Entry,
    Feed,
    FeedAlias,
    PlaybackState,
    Platforms,
    Subscription,
    User,
)
from tests.feed_fixtures import (
    CCC_API,
    CCC_FEED_URL,
    ccc,
    ccc_conference,
    ccc_event,
    ccc_recording,
    ccc_talk,
    MAUS_SERIES,
    MEDIATHEK_PUBLIC,
    MEDIATHEK_FEED_URL,
    PEERTUBE_FEED_URL,
    PEERTUBE_ORIGIN,
    mediathek_programme,
    mediathek_results,
    mediathek,
    peertube,
    programme,
    podcast,
)
from tests.test_feeds_discovery import (
    CHANNEL_HIT,
    INDEX,
    VIDEO_HIT,
    instance,
    page,
    serve,
)
from tests.utils import feed_server

ADD = "/add/"
FEED = "https://example.org/feed.xml"
OTHER = "https://example.org/other.xml"
SITE = "https://example.org/"


def linking(*hrefs: str) -> str:
    links = "".join(
        f'<link rel="alternate" type="application/rss+xml" href="{href}">' for href in hrefs
    )
    return page(links)


class AddSourceTestCase(TestCase):
    def setUp(self):
        self.alice = baker.make(User, username="alice")
        self.client.force_login(self.alice)

    def look_up(self, q: str, routes: dict):
        with serve(routes):
            return self.client.post(
                ADD, {"action": "lookup", "q": q}, headers={"HX-Request": "true"}
            )

    def token(self, page) -> str:
        found = re.search(r'data-token="([^"]+)"', page.content.decode())
        assert found, "the preview carries no token"
        return found.group(1)


class LookupTest(AddSourceTestCase):
    def test_a_feed_link_shows_its_preview_with_the_items(self):
        page = self.look_up(FEED, {FEED: podcast()})
        self.assertContains(page, "Small Hours")
        self.assertContains(page, "1 item")
        self.assertContains(page, "data-token=")

    def test_a_page_with_several_feeds_lists_each(self):
        routes = {SITE: linking(FEED, OTHER), FEED: podcast(), OTHER: podcast("Late Hours")}
        page = self.look_up(SITE, routes)

        self.assertContains(page, "Small Hours")
        self.assertContains(page, "Late Hours")
        self.assertContains(page, "data-token=", count=2)
        # One dialog serves every row.
        self.assertContains(page, '<dialog id="subscribe"', count=1)

    def test_a_link_without_a_feed_names_why(self):
        page = self.look_up(SITE, {SITE: page_without_feeds()})
        self.assertContains(page, "No podcast, YouTube, PeerTube or Mediathek feed found")

    def test_an_unsafe_address_is_refused(self):
        # The connection refuses private addresses; normalize() refuses other ports at once.
        page = self.look_up("http://example.org:8080/feed.xml", {})
        self.assertContains(page, "public http or https URL")

    def test_a_subscribed_feed_links_to_its_place(self):
        feed = baker.make(Feed, url=FEED, title="Small Hours")
        baker.make(Subscription, user=self.alice, feed=feed)
        page = self.look_up(FEED, {FEED: podcast()})

        self.assertContains(page, "Already subscribed")
        self.assertContains(page, f'href="/feeds/{feed.pk}-small-hours/"')
        self.assertNotContains(page, "data-token=")

    def test_a_link_in_the_address_is_looked_up_at_once(self):
        with serve({FEED: podcast()}):
            page = self.client.get(ADD, {"url": FEED})
        self.assertContains(page, f'value="{FEED}"')
        self.assertContains(page, "Small Hours")

    def test_the_sidebar_and_the_add_button_lead_here(self):
        content = self.client.get("/inbox/").content.decode()

        for link in ("sidebar-add", "add-button"):
            self.assertRegex(content, rf'id="{link}"\s+href="{ADD}"')

        self.assertNotIn('id="menu-add"', content)
        self.assertNotRegex(content, r'id="sidebar-add"[^>]*aria-current')
        self.assertRegex(
            self.client.get(ADD).content.decode(), r'id="sidebar-add"[^>]*aria-current="page"'
        )

    def test_a_boosted_visit_gets_the_whole_page(self):
        # A partial lacks #page-content; a full load would stop the player.
        page = self.client.get(ADD, headers={"HX-Request": "true"})
        self.assertContains(page, 'id="page-content"')

    def test_signing_in_is_required(self):
        self.client.logout()
        self.assertEqual(self.client.get(ADD).status_code, 302)


class SubscribeTest(AddSourceTestCase):
    def subscribe(self, token: str, **fields):
        data = {"action": "subscribe", "token": token, "existing": "all", "delivery": "queue"}
        with serve({FEED: podcast()}):
            return self.client.post(ADD, data | fields, headers={"HX-Request": "true"})

    def test_subscribing_takes_the_choices_and_opens_the_source(self):
        page = self.subscribe(self.token(self.look_up(FEED, {FEED: podcast()})))
        subscription = Subscription.objects.get(user=self.alice)
        self.assertEqual(subscription.delivery, "queue")
        self.assertEqual(Entry.objects.filter(feed=subscription.feed).count(), 1)

        location = json.loads(page["HX-Location"])["path"]
        self.assertEqual(location, f"/feeds/{subscription.feed.pk}-small-hours/")

    def test_a_forged_token_subscribes_nothing(self):
        forged = signing.dumps({"url": FEED, "aliases": []}, salt="other")
        page = self.subscribe(forged)
        self.assertEqual(page.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_an_expired_preview_asks_for_a_new_lookup(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        with mock.patch.object(sources, "TOKEN_SECONDS", -1):
            page = self.subscribe(token)
        self.assertContains(page, "Look the link up again", status_code=400)
        self.assertFalse(Subscription.objects.exists())

    def test_an_invalid_choice_subscribes_nothing(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        self.assertEqual(self.subscribe(token, delivery="elsewhere").status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_a_platform_switched_off_says_so(self):
        token = self.token(self.look_up(FEED, {FEED: podcast()}))
        Platforms.objects.update_or_create(pk=1, defaults={"podcast": False})
        page = self.subscribe(token)
        self.assertContains(page, "switched off")
        self.assertFalse(Subscription.objects.exists())


def page_without_feeds() -> str:
    return page("<title>Nothing here</title>")


def apple(*names: tuple[str, str]) -> dict:
    """Apple's search answer for podcasts with these titles and feed URLs."""

    return {
        "results": [
            {"collectionName": title, "feedUrl": url, "artistName": "Ann"} for title, url in names
        ]
    }


class SearchTestCase(AddSourceTestCase):
    def search(
        self,
        term: str,
        *,
        apple_answer=None,
        youtube_answer=None,
        peertube_channels=None,
        peertube_videos=None,
        mediathek_answer=None,
        ccc_talks=None,
        ccc_conferences=None,
        ccc_empty=None,
        asked=None,
    ):
        from tests.test_youtube_search import channel, results, video

        answers = {
            "https://itunes.apple.com/search": apple_answer
            or apple(("Late Hours", OTHER), ("Small Hours", FEED)),
            "https://www.youtube.com/results": youtube_answer
            or results(channel(title="Small Hours Live"), video()),
            f"{INDEX}/api/v1/search/video-channels": peertube_channels or {"data": []},
            f"{INDEX}/api/v1/search/videos": peertube_videos or {"data": []},
            f"{MEDIATHEK_PUBLIC}/api/query": mediathek_answer or mediathek_results(),
            f"{CCC_API}/events/search": ccc_talks or {"events": []},
            f"{CCC_API}/conferences": ccc_conferences or {"conferences": []},
            f"{CCC_API}/conferences/40c3": ccc_empty or httpx2.Response(404),
        }

        def handler(request):
            url = str(request.url)
            if asked is not None:
                asked.append(url)

            answer = answers.get(url.split("?")[0])
            if isinstance(answer, httpx2.Response):
                return answer
            if isinstance(answer, dict):
                return httpx2.Response(200, text=json.dumps(answer))
            return httpx2.Response(200, text=answer or "")

        with feed_server(handler):
            return self.client.post(
                ADD, {"action": "lookup", "q": term}, headers={"HX-Request": "true"}
            )

    def titles(self, page) -> list[str]:
        return re.findall(
            r'<p class="truncate font-semibold text-ink">([^<]+)</p>', page.content.decode()
        )

    def save_token(self, page) -> str:
        found = re.search(r'name="token" value="([^"]+)"', page.content.decode())
        assert found, "no row offers saving"
        return found[1]

    def save(self, token: str, at: str = "queue"):
        return self.client.post(
            ADD,
            {"action": "save", "token": token, "at": at, "in": "row"},
            headers={"HX-Request": "true"},
        )


class SearchTest(SearchTestCase):
    def test_hits_of_every_source_rank_by_their_title(self):
        page = self.search("small hours")
        titles = self.titles(page)

        self.assertEqual(titles[0], "Small Hours")
        self.assertEqual(
            set(titles), {"Small Hours", "Late Hours", "Small Hours Live", "Episode one"}
        )
        for kind in ("podcast", "channel", "video"):
            self.assertContains(page, f'data-kind="{kind}"')

    def test_each_kind_has_a_filter_with_its_count(self):
        page = self.search("small hours")
        self.assertContains(page, 'id="kind-podcast"')
        self.assertRegex(
            page.content.decode(), r'for="kind-podcast"[^>]*>\s*Podcasts\s*<span[^>]*>2<'
        )

    def test_the_filters_speak_the_readers_language(self):
        User.objects.filter(pk=self.alice.pk).update(locale="de")
        self.assertContains(self.search("small hours"), "Kanäle")

    def test_a_failing_source_says_so_and_the_others_stay(self):
        page = self.search("small hours", youtube_answer=httpx2.Response(503))
        self.assertContains(page, "YouTube search is unavailable")
        self.assertEqual(set(self.titles(page)), {"Small Hours", "Late Hours"})

    def test_a_platform_switched_off_is_not_asked(self):
        Platforms.objects.update_or_create(pk=1, defaults={"youtube": False})
        asked = []
        page = self.search("small hours", asked=asked)
        self.assertFalse(any("youtube" in url for url in asked))
        self.assertNotContains(page, 'data-kind="video"')

    def test_a_hit_the_account_follows_is_marked(self):
        feed = baker.make(Feed, url=FEED, title="Small Hours")
        baker.make(Subscription, user=self.alice, feed=feed)
        self.assertContains(self.search("small hours"), "Already subscribed", count=1)

    def test_a_channel_hit_subscribes_with_its_avatar(self):
        from tests.feed_fixtures import youtube
        from tests.test_youtube_search import CHANNEL

        page = self.search("small hours")
        tokens = re.findall(r'data-token="([^"]+)"', page.content.decode())
        signed = [signing.loads(token, salt=sources.SALT) for token in tokens]
        token = tokens[next(n for n, each in enumerate(signed) if each.get("icon"))]
        feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}"
        data = {"action": "subscribe", "token": token, "existing": "none", "delivery": "inbox"}

        with serve({feed_url: youtube()}):
            self.client.post(ADD, data, headers={"HX-Request": "true"})

        feed = Subscription.objects.get(user=self.alice).feed
        self.assertEqual(feed.icon_url, "https://yt3.ggpht.example/s176.jpg")


class SaveItemTest(AddSourceTestCase):
    VIDEO = "https://youtu.be/abcdefghijk"

    def routes(self) -> dict:
        from tests.test_item import youtube_routes

        return youtube_routes()

    def item_token(self, page) -> str:
        found = re.search(r'name="token" value="([^"]+)"', page.content.decode())
        assert found, "the page offers no item"
        return found[1]

    def test_a_link_to_one_video_offers_it_alone_beside_its_channel(self):
        page = self.look_up(self.VIDEO, self.routes())
        self.assertContains(page, 'id="add-item"')
        self.assertContains(page, "A good video")
        self.assertContains(page, "data-token=")

    def test_a_djangotv_link_offers_and_saves_its_youtube_video(self):
        from tests.test_item import DJANGOTV_VIDEO, djangotv_page

        routes = self.routes() | {DJANGOTV_VIDEO: djangotv_page("abcdefghijk")}
        offered = self.look_up(DJANGOTV_VIDEO, routes)
        self.assertContains(offered, 'id="add-item"')

        save = {"action": "save", "token": self.item_token(offered), "at": "inbox"}
        with serve(routes):
            saved = self.client.post(ADD, save, headers={"HX-Request": "true"})
        self.assertContains(saved, "Added A good video to the inbox.")
        self.assertEqual(self.alice.saved.get().video_id, "abcdefghijk")
        self.assertFalse(Subscription.objects.exists())

    def test_a_link_to_a_feed_offers_no_item(self):
        self.assertNotContains(self.look_up(FEED, {FEED: podcast()}), 'id="add-item"')

    def test_saving_puts_the_item_in_the_queue_and_says_so(self):
        token = self.item_token(self.look_up(self.VIDEO, self.routes()))
        with serve(self.routes()):
            page = self.client.post(
                ADD,
                {"action": "save", "token": token, "at": "queue"},
                headers={"HX-Request": "true"},
            )
        self.assertContains(page, "Added A good video to the queue.")

        entry = self.alice.saved.get()
        self.assertContains(page, f'href="/queue/{entry.pk}-')
        self.assertFalse(Subscription.objects.exists())

    def test_a_forged_item_saves_nothing(self):
        forged = signing.dumps({"url": self.VIDEO}, salt="other")
        page = self.client.post(
            ADD, {"action": "save", "token": forged, "at": "inbox"}, headers={"HX-Request": "true"}
        )

        self.assertEqual(page.status_code, 400)
        self.assertFalse(self.alice.saved.exists())


class PeerTubeAddTest(SearchTestCase):
    CHANNEL = CHANNEL_HIT["url"]

    def peertube_search(self, **answers):
        hits = {
            "peertube_channels": {"data": [CHANNEL_HIT]},
            "peertube_videos": {"data": [VIDEO_HIT]},
        }
        return self.search("talks", **(hits | answers))

    def test_channels_and_videos_are_hits_of_their_own(self):
        page = self.peertube_search()

        for kind in ("peertube-channel", "peertube-video"):
            self.assertContains(page, f'data-kind="{kind}"')

        self.assertContains(page, "PeerTube channels")
        self.assertContains(page, "PeerTube videos")
        self.assertContains(page, "YouTube channels")

    def test_a_channel_hit_subscribes_through_its_page(self):
        tokens = re.findall(r'data-token="([^"]+)"', self.peertube_search().content.decode())
        signed = [signing.loads(token, salt=sources.SALT) for token in tokens]
        token = tokens[next(n for n, each in enumerate(signed) if each["url"] == self.CHANNEL)]
        data = {"action": "subscribe", "token": token, "existing": "none", "delivery": "inbox"}

        with serve({self.CHANNEL: page(), **instance()}):
            self.client.post(ADD, data, headers={"HX-Request": "true"})

        feed = Subscription.objects.get(user=self.alice).feed
        self.assertEqual(feed.url, PEERTUBE_FEED_URL)
        # The page stays known, so a later search marks the hit.
        self.assertTrue(FeedAlias.objects.filter(feed=feed, url=self.CHANNEL).exists())
        self.assertContains(self.peertube_search(), "Already subscribed", count=2)

    def test_the_page_of_a_followed_feed_that_is_gone_can_be_subscribed_again(self):
        # Its channel was deleted, and a new channel took its name.
        gone = baker.make(Feed, url="https://video.example.org/old.xml", last_error="gone")
        baker.make(FeedAlias, feed=gone, url=self.CHANNEL)
        baker.make(Subscription, user=self.alice, feed=gone)
        self.assertNotContains(self.peertube_search(), "Already subscribed")

    def subscribe_hit(self, hit: dict, routes: dict):
        answers = {"peertube_channels": {"data": [hit]}, "peertube_videos": {"data": []}}
        tokens = re.findall(
            r'data-token="([^"]+)"', self.search("talks", **answers).content.decode()
        )
        token = next(t for t in tokens if signing.loads(t, salt=sources.SALT)["url"] == hit["url"])
        data = {"action": "subscribe", "token": token, "existing": "none", "delivery": "inbox"}

        with serve(routes):
            return self.client.post(ADD, data, headers={"HX-Request": "true"})

    def test_a_hit_that_leads_elsewhere_subscribes_nothing(self):
        # The index is untrusted: a row named "Talks" may point at any page.
        elsewhere = {**CHANNEL_HIT, "url": "https://example.org/"}
        for routes in (
            {"https://example.org/": linking(FEED), FEED: podcast()},
            {"https://example.org/": linking(FEED, OTHER), FEED: podcast(), OTHER: podcast("Late")},
            {"https://example.org/": linking(PEERTUBE_FEED_URL), PEERTUBE_FEED_URL: peertube()},
        ):
            with self.subTest(feeds=len(routes) - 1):
                page = self.subscribe_hit(elsewhere, routes)
                self.assertEqual(page.status_code, 200)
                self.assertFalse(Subscription.objects.exists())

    def test_a_peertube_link_offers_a_channel(self):
        routes = {f"{PEERTUBE_ORIGIN}/c/talks": page(), **instance()}
        self.assertContains(
            self.look_up(f"{PEERTUBE_ORIGIN}/c/talks", routes), 'data-kind="peertube-channel"'
        )

    def test_a_failing_index_says_so(self):
        page = self.peertube_search(peertube_channels=httpx2.Response(503))
        self.assertContains(page, "PeerTube search is unavailable")

    def test_peertube_switched_off_is_not_asked(self):
        Platforms.objects.update_or_create(pk=1, defaults={"peertube": False})
        asked = []
        self.search("talks", asked=asked)
        self.assertFalse(any(url.startswith(INDEX) for url in asked))


class MediathekAddTest(SearchTestCase):
    def mediathek_search(self, *hits: dict, **answers):
        return self.search(
            "maus", mediathek_answer=mediathek_results(*(hits or (programme(),))), **answers
        )

    def test_series_and_programmes_are_hits_of_their_own(self):
        page = self.mediathek_search()
        for kind in ("mediathek-series", "mediathek-programme"):
            self.assertContains(page, f'data-kind="{kind}"')
        self.assertContains(page, "Mediathek series")
        self.assertContains(page, "Mediathek programmes")

    def test_one_search_asks_the_mediathek_once(self):
        asked = []
        self.mediathek_search(asked=asked)
        self.assertEqual(asked.count(f"{MEDIATHEK_PUBLIC}/api/query"), 1)

    def test_a_programme_is_saved_to_the_queue_without_a_subscription(self):
        token = self.save_token(self.mediathek_search())

        # Saving fetches nothing: the signed row holds the programme.
        with serve({}):
            page = self.save(token)
        self.assertContains(page, "Added Sachgeschichte: Immer geradeaus to the queue.")
        self.assertNotContains(page, 'id="add-saved"')

        entry = self.alice.saved.get()
        self.assertEqual(entry.feed.url, MAUS_SERIES)
        self.assertEqual(entry.media_url, "https://ard.example.org/maus/1-hd.mp4")
        self.assertFalse(Subscription.objects.exists())

    def test_a_programme_row_offers_saving_even_when_its_series_is_followed(self):
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url=MAUS_SERIES))
        page = self.mediathek_search()
        self.assertContains(page, "Already subscribed", count=1)
        self.save_token(page)

    def test_the_mediathek_switched_off_saves_nothing(self):
        token = self.save_token(self.mediathek_search())
        Platforms.objects.update_or_create(pk=1, defaults={"mediathek": False})
        self.save(token)
        self.assertFalse(self.alice.saved.exists())

    def subscribe_series(self, existing: str) -> list[str]:
        tokens = re.findall(r'data-token="([^"]+)"', self.mediathek_search().content.decode())
        token = next(t for t in tokens if signing.loads(t, salt=sources.SALT)["url"] == MAUS_SERIES)
        asked: list[str] = []
        data = {"action": "subscribe", "token": token, "existing": existing, "delivery": "inbox"}

        with serve({MAUS_SERIES.split("?")[0]: mediathek()}, asked):
            self.client.post(ADD, data, headers={"HX-Request": "true"})

        self.assertEqual(Subscription.objects.get(user=self.alice).feed.url, MAUS_SERIES)
        return asked

    def test_a_series_taken_whole_is_fetched_with_a_hundred_programmes(self):
        [asked] = self.subscribe_series("all")
        self.assertIn("size=100", asked)

    def test_a_series_subscribed_otherwise_asks_its_own_page(self):
        self.assertEqual(self.subscribe_series("newest"), [MAUS_SERIES])

    def test_a_failing_search_says_so(self):
        page = self.search("maus", mediathek_answer=httpx2.Response(503))
        self.assertContains(page, "The Mediathek search is unavailable")

    def test_the_mediathek_switched_off_is_not_asked(self):
        Platforms.objects.update_or_create(pk=1, defaults={"mediathek": False})
        asked = []
        self.mediathek_search(asked=asked)
        self.assertNotIn(f"{MEDIATHEK_PUBLIC}/api/query", asked)

    def test_a_pasted_series_feed_counts_as_a_series(self):
        page = self.look_up(MEDIATHEK_FEED_URL, {MEDIATHEK_FEED_URL: mediathek()})
        self.assertContains(page, 'data-kind="mediathek-series"')

    def test_a_programme_token_subscribes_nothing(self):
        token = self.save_token(self.mediathek_search())
        data = {"action": "subscribe", "token": token, "existing": "none", "delivery": "inbox"}
        page = self.client.post(ADD, data, headers={"HX-Request": "true"})
        self.assertEqual(page.status_code, 400)
        self.assertFalse(Subscription.objects.exists())

    def test_a_programme_of_an_older_release_has_expired(self):
        signed = {"programme": {**programme(), "renamed": True}}
        page = self.save(signing.dumps(signed, salt=sources.SALT))
        self.assertEqual(page.status_code, 400)
        self.assertContains(page, "expired", status_code=400)

    def follower(self) -> User:
        """Another account, which receives the series' new programmes in its queue."""

        bob = baker.make(User)
        with serve({MAUS_SERIES.split("?")[0]: mediathek()}):
            [found] = discovery.discover(MAUS_SERIES)
        library.subscribe(bob, found, existing="none", delivery=Delivery.QUEUE)
        return bob

    def test_an_older_programme_saved_reaches_no_follower_of_its_series(self):
        bob = self.follower()
        older = programme(id="old", title="Alt", timestamp=1700000000, url_website="")
        self.save(self.save_token(self.mediathek_search(older)))
        self.assertTrue(self.alice.saved.filter(title="Alt").exists())
        self.assertFalse(PlaybackState.objects.filter(user=bob, entry__title="Alt").exists())

    def test_a_whole_series_reaches_no_follower_with_its_older_programmes(self):
        bob = self.follower()
        before = PlaybackState.objects.filter(user=bob).count()
        older = mediathek_programme("Alt", "https://ard.example.org/alt.mp4", guid="alt")
        tokens = re.findall(r'data-token="([^"]+)"', self.mediathek_search().content.decode())
        data = {"action": "subscribe", "token": tokens[0], "existing": "all", "delivery": "inbox"}

        with serve(
            {MAUS_SERIES.split("?")[0]: mediathek().replace("</channel>", older + "</channel>")}
        ):
            self.client.post(ADD, data, headers={"HX-Request": "true"})

        self.assertTrue(Entry.objects.filter(title="Alt").exists())
        self.assertEqual(PlaybackState.objects.filter(user=bob).count(), before)

    def test_rows_show_the_programmes_page_picture_and_the_broadcasters_icon(self):
        from sikio import pictures

        body = self.mediathek_search().content.decode()
        icon = "icon https://www.daserste.de"
        page = f"page {programme()['url_website']}"

        self.assertIn(f'src="{pictures.url([page, icon])}"', body)
        self.assertIn(f'src="{pictures.url([icon])}"', body)

        # The token names no candidate as the feed's own icon.
        tokens = re.findall(r'data-token="([^"]+)"', body)
        self.assertEqual(signing.loads(tokens[0], salt=sources.SALT)["icon"], "")


class CCCAddTest(SearchTestCase):
    def ccc_search(self, term: str, *talks: object, conferences: tuple = (), **answers):
        return self.search(
            term,
            ccc_talks={"events": list(talks)},
            ccc_conferences={"conferences": list(conferences)},
            **answers,
        )

    def titles_of(self, page, kind: str) -> list[str]:
        rows = re.split(r"<li ", page.content.decode())[1:]
        found = (re.search(r'text-ink">([^<]+)</p>', row) for row in rows if f'"{kind}"' in row)
        return [match[1] for match in found if match]

    def test_talks_and_conferences_are_hits_of_their_own(self):
        page = self.ccc_search("opening", ccc_event("opening"))
        self.assertEqual(self.titles_of(page, "ccc-talk"), ["Talk opening"])
        self.assertContains(page, "media.ccc.de talk · 40C3: Model Citizens")

        page = self.ccc_search("40c3", conferences=(ccc_conference(),))
        self.assertEqual(self.titles_of(page, "ccc-conference"), ["40C3: Model Citizens"])

    def test_a_conference_is_found_by_every_word_of_its_title_or_acronym(self):
        gpn = ccc_conference("gpn22", title="Gulaschprogrammiernacht 22")
        for term, found in {"gpn22": 1, "22 gulasch": 1, "GPN": 1, "gulasch 23": 0}.items():
            with self.subTest(term):
                page = self.ccc_search(term, conferences=(gpn, ccc_conference()))
                self.assertEqual(len(self.titles_of(page, "ccc-conference")), found)

    def test_a_conference_without_talks_is_found_by_its_acronym(self):
        # The API's list leaves it out.
        for term in ("40c3", "40C3"):
            with self.subTest(term):
                page = self.ccc_search(term, ccc_empty=ccc_conference())
                self.assertEqual(self.titles_of(page, "ccc-conference"), ["40C3: Model Citizens"])

    def test_an_acronym_with_capitals_is_asked_for_as_typed(self):
        asked: list[str] = []
        self.ccc_search("DS2026", asked=asked)
        lookups = [url for url in asked if url.startswith(f"{CCC_API}/conferences/")]
        self.assertEqual(
            lookups, [f"{CCC_API}/conferences/DS2026", f"{CCC_API}/conferences/ds2026"]
        )

    def test_a_slow_lookup_keeps_the_listed_conferences(self):
        # Without time left the lookup fails at once, as after a request that hangs.
        listed = ccc_conference("x40c3", title="Before 40c3")
        with mock.patch("sikio.feeds.discovery.ccc.CCC_LOOKUP_SECONDS", 0):
            page = self.ccc_search("40c3", ccc_empty=ccc_conference(), conferences=(listed,))
        self.assertEqual(self.titles_of(page, "ccc-conference"), ["Before 40c3"])

    def test_the_best_conferences_survive_the_limit(self):
        many = [ccc_conference(f"x{n}", title=f"Falcon {n}") for n in range(60)]
        page = self.ccc_search("con", conferences=(*many, ccc_conference("con", title="Con")))
        titles = self.titles_of(page, "ccc-conference")
        self.assertEqual(len(titles), 50)
        self.assertEqual(titles[0], "Con")

    def test_a_term_without_letters_finds_no_conference(self):
        page = self.ccc_search("???", conferences=(ccc_conference(),))
        self.assertEqual(self.titles_of(page, "ccc-conference"), [])

    def test_a_listed_conference_is_not_asked_for_again(self):
        asked: list[str] = []
        self.ccc_search("40c3", conferences=(ccc_conference(),), asked=asked)
        self.assertNotIn(f"{CCC_API}/conferences/40c3", asked)

    def test_a_talk_without_an_mp4_file_is_left_out(self):
        silent = ccc_event("opening", ccc_recording("webm-hd/x.webm", "video/webm"))
        page = self.ccc_search("opening", silent)
        self.assertEqual(self.titles_of(page, "ccc-talk"), [])

    def test_malformed_hits_are_left_out(self):
        talks = ("x", {}, ccc_event("a") | {"slug": 1}, ccc_event("b") | {"recordings": {"x": 1}})
        broken = ccc_recording("x.mp4") | {"recording_url": "https://[x/a.mp4"}
        talks += (ccc_event("c", broken),)
        conferences = ("x", {}, ccc_conference(title=None), ccc_conference() | {"acronym": 3})
        page = self.ccc_search("40c3", *talks, conferences=conferences)
        self.assertEqual(self.titles_of(page, "ccc-talk"), [])
        self.assertEqual(self.titles_of(page, "ccc-conference"), [])
        self.assertNotContains(page, "media.ccc.de search is unavailable")

    def test_a_talk_is_saved_from_its_row_without_a_subscription(self):
        page = self.ccc_search("opening", ccc_event("opening"))
        token = self.save_token(page)
        routes = {
            f"{CCC_API}/events/40c3-opening": ccc_event("opening"),
            CCC_FEED_URL: ccc(ccc_talk("closing"), ccc_talk("opening")),
        }
        with serve(routes):
            page = self.save(token)

        self.assertContains(page, "Added Talk opening to the queue.")
        self.assertEqual(self.alice.saved.get().feed.url, CCC_FEED_URL)
        self.assertFalse(Subscription.objects.exists())

    def test_a_conference_is_subscribed_from_its_row(self):
        page = self.ccc_search("40c3", conferences=(ccc_conference(),))
        rows = re.split(r"<li ", page.content.decode())[1:]
        row = next(row for row in rows if '"ccc-conference"' in row)
        token = re.search(r'data-token="([^"]+)"', row)
        assert token, "the conference's row offers no subscription"
        signed = signing.loads(token[1], salt=sources.SALT)
        self.assertEqual(signed["url"], CCC_FEED_URL)

    def test_a_followed_conference_is_marked(self):
        baker.make(Subscription, user=self.alice, feed=baker.make(Feed, url=CCC_FEED_URL))
        page = self.ccc_search("40c3", ccc_event("opening"), conferences=(ccc_conference(),))
        self.assertContains(page, "Already subscribed", count=1)

    def test_a_failed_search_says_so_once(self):
        failed = httpx2.Response(503)
        page = self.search("opening", ccc_talks=failed, ccc_conferences=failed)
        self.assertContains(page, "media.ccc.de search is unavailable right now.", count=1)

    def test_the_platform_switched_off_is_not_asked(self):
        Platforms.objects.update_or_create(pk=1, defaults={"ccc": False})
        asked: list[str] = []
        self.ccc_search("opening", ccc_event("opening"), asked=asked)
        self.assertEqual([url for url in asked if url.startswith(CCC_API)], [])
