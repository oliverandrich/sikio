# SPDX-License-Identifier: AGPL-3.0-or-later
import json

from django.test import SimpleTestCase

from sikio.feeds import discovery
from sikio.feeds.discovery import DiscoveryError
from tests.test_feeds_discovery import page, serve

RESULTS = "https://www.youtube.com/results"
CHANNEL = "UCabcdefghijklmnopqrstuv"
OTHER = "UCzyxwvutsrqponmlkjihgfe"
VIDEO = "abcdefghijk"


def results(*items: dict, shelf: dict | None = None) -> str:
    """A results page whose ytInitialData lists `items` in its first section."""

    sections = [{"itemSectionRenderer": {"contents": list(items)}}]
    if shelf:
        sections.append(shelf)

    data = {
        "contents": {
            "twoColumnSearchResultsRenderer": {
                "primaryContents": {"sectionListRenderer": {"contents": sections}}
            }
        }
    }
    return page(body=f"<script>var ytInitialData = {json.dumps(data)};</script>")


def channel(channel_id: str = CHANNEL, title: str = "Small Hours") -> dict:
    return {
        "channelRenderer": {
            "channelId": channel_id,
            "title": {"simpleText": title},
            "thumbnail": {
                "thumbnails": [
                    {"url": "//yt3.ggpht.example/s88.jpg", "width": 88},
                    {"url": "//yt3.ggpht.example/s176.jpg", "width": 176},
                ]
            },
        }
    }


def video(video_id: str = VIDEO, length: str | None = "12:34", owner: str = CHANNEL) -> dict:
    hit = {
        "videoId": video_id,
        "title": {"runs": [{"text": "Episode one"}]},
        "ownerText": {
            "runs": [
                {
                    "text": "Small Hours",
                    "navigationEndpoint": {"browseEndpoint": {"browseId": owner}},
                }
            ]
        },
        "thumbnail": {"thumbnails": [{"url": "https://i.ytimg.example/v.jpg", "width": 360}]},
    }
    if length is not None:
        hit["lengthText"] = {"simpleText": length}

    return {"videoRenderer": hit}


class YouTubeSearchTest(SimpleTestCase):
    def test_channels_name_their_feed_title_and_avatar(self):
        with serve({RESULTS: results(channel(), channel(OTHER, "Late Hours"))}):
            found = discovery.youtube_channel_search("small hours")

        self.assertEqual(
            [(hit.url, hit.title, hit.kind) for hit in found],
            [
                (
                    f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}",
                    "Small Hours",
                    "channel",
                ),
                (
                    f"https://www.youtube.com/feeds/videos.xml?channel_id={OTHER}",
                    "Late Hours",
                    "channel",
                ),
            ],
        )
        # The smallest avatar that fills a 48 px row at twice the density, with a scheme.
        self.assertEqual(found[0].icon_url, "https://yt3.ggpht.example/s176.jpg")

    def test_videos_lead_to_their_channel_and_live_ones_are_left_out(self):
        page = results(video(), video("zyxwvutsrqp", length=None), video("bad", owner="nope"))
        with serve({RESULTS: page}):
            found = discovery.youtube_video_search("episode")
        self.assertEqual(len(found), 1)

        hit = found[0]
        self.assertEqual((hit.title, hit.author, hit.kind), ("Episode one", "Small Hours", "video"))
        self.assertEqual(hit.url, f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}")

    def test_two_videos_with_one_title_both_stay(self):
        with serve({RESULTS: results(video(), video("zyxwvutsrqp"), video())}):
            found = discovery.youtube_video_search("episode")

        self.assertEqual(
            [hit.link for hit in found],
            [
                f"https://www.youtube.com/watch?v={VIDEO}",
                "https://www.youtube.com/watch?v=zyxwvutsrqp",
            ],
        )

    def test_shelves_outside_the_result_section_are_left_out(self):
        shelf = {"shelfRenderer": {"content": {"items": [channel(OTHER)]}}}
        with serve({RESULTS: results(channel(), shelf=shelf)}):
            self.assertEqual(len(discovery.youtube_channel_search("small")), 1)

    def test_a_page_without_results_data_is_unavailable(self):
        for answer in (page("<title>Before you continue</title>"), "not html"):
            with self.subTest(answer=answer[:20]), serve({RESULTS: answer}):
                with self.assertRaises(DiscoveryError) as raised:
                    discovery.youtube_channel_search("small")
                self.assertEqual(raised.exception.reason, "youtube_unavailable")

    def test_a_term_needs_two_to_120_characters(self):
        with self.assertRaises(DiscoveryError) as raised:
            discovery.youtube_video_search("x")
        self.assertEqual(raised.exception.reason, "invalid_search")

    def test_the_search_asks_for_its_kind_and_term(self):
        asked = []
        with serve({RESULTS: results()}, asked):
            discovery.youtube_channel_search("small hours")
        self.assertIn("sp=EgIQAg%3D%3D", asked[0])
        self.assertIn("search_query=small+hours", asked[0])
