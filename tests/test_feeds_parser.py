# SPDX-License-Identifier: AGPL-3.0-or-later
from datetime import UTC, datetime

from django.test import SimpleTestCase

from sikio.feeds import parser
from sikio.feeds.parser import parse
from sikio.models import DescriptionFormat, FeedKind
from tests.feed_fixtures import (
    MEDIATHEK_FEED_URL,
    MEDIATHEK_FILE,
    MEDIATHEK_PAGE,
    PEERTUBE_AUDIO,
    PEERTUBE_EMBED,
    PEERTUBE_FEED_URL,
    PEERTUBE_ORIGIN,
    PEERTUBE_WATCH,
    PODCAST_PAGE,
    PODCAST_SITE,
    YOUTUBE_FEED_URL,
    mediathek,
    mediathek_programme,
    podcast,
    podcast_lasting,
    podcast_naming,
    podcast_noting,
    peertube,
    podcast_published,
    thin_podcast,
    without_notes,
    youtube,
)

FEED_URL = "https://example.org/rss"


def entry_of(body: str, url: str = FEED_URL) -> parser.ParsedEntry:
    [entry] = parse(body, url).entries
    return entry


def with_item_extra(extra: str) -> str:
    return podcast().replace("<itunes:duration>", extra + "<itunes:duration>")


def chapter_titles(chapters: str) -> list[str]:
    return [chapter["title"] for chapter in entry_of(with_item_extra(chapters)).chapters or []]


class PodcastTest(SimpleTestCase):
    def test_extracts_episodes_and_decodes_text_entities(self):
        feed = parse(podcast(), FEED_URL)
        self.assertEqual(
            (feed.title, feed.kind, feed.url), ("Small Hours", FeedKind.PODCAST, FEED_URL)
        )

        [entry] = feed.entries
        self.assertEqual(
            (entry.external_id, entry.title, entry.media_url),
            ("episode-1", "One & two", "https://audio.example.org/1.mp3"),
        )

    def test_accepts_bytes(self):
        self.assertEqual(parse(podcast().encode(), FEED_URL).title, "Small Hours")

    def test_keeps_an_empty_podcast_that_declares_a_podcast_namespace(self):
        body = (
            '<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd">'
            "<channel><title>New show</title></channel></rss>"
        )
        feed = parse(body, FEED_URL)

        self.assertEqual((feed.kind, feed.entries), (FeedKind.PODCAST, []))

    def test_long_guids_stay_distinct(self):
        # The guid matches an episode across polls, so it is not cut like a title.
        prefix = "a" * 600
        first = entry_of(podcast().replace("episode-1", prefix + "-first"))
        second = entry_of(podcast().replace("episode-1", prefix + "-second"))
        self.assertNotEqual(first.external_id, second.external_id)

    def test_a_guid_too_long_to_index_is_hashed(self):
        entry = entry_of(podcast().replace("episode-1", "b" * 2001))
        self.assertRegex(entry.external_id, r"\Asha256:[0-9a-f]{64}\Z")

    def test_an_item_without_guid_is_known_by_its_file(self):
        entry = entry_of(podcast().replace("<guid>episode-1</guid>", ""))
        self.assertEqual(entry.external_id, "https://audio.example.org/1.mp3")

    def test_keeps_the_artwork_runtime_and_notes_of_an_item(self):
        feed = parse(podcast(), FEED_URL)
        self.assertEqual(feed.icon_url, "https://img.example.org/show.jpg")

        [entry] = feed.entries
        self.assertEqual(entry.image_url, "https://img.example.org/1.jpg")
        self.assertEqual(entry.duration, 3723)
        self.assertIn('<a href="https://example.org">link</a>', entry.description)
        self.assertEqual(entry.excerpt, "Notes with a link.")

    def test_an_item_without_artwork_runtime_or_notes_has_blank_fields(self):
        entry = entry_of(thin_podcast())
        self.assertEqual(
            (entry.image_url, entry.duration, entry.description, entry.excerpt, entry.page_url),
            ("", None, "", "", ""),
        )

    def test_notes_fall_back_to_the_description(self):
        entry = entry_of(without_notes(podcast()))
        self.assertEqual(entry.description, "Plain summary")
        self.assertEqual(entry.description_format, DescriptionFormat.HTML)

    def test_markup_is_stored_as_written_and_labelled_as_markup(self):
        entry = entry_of(podcast())
        self.assertEqual(entry.description_format, DescriptionFormat.HTML)
        self.assertIn("<script>alert(1)</script>", entry.description)

    def test_a_summary_is_text_even_beside_markup(self):
        # itunes:summary is plain text by specification, so 5 < 6 is no tag.
        body = without_notes(podcast()).replace(
            "<description>Plain summary</description>",
            "<itunes:summary>5 &lt; 6 and counting</itunes:summary>",
        )
        entry = entry_of(body)

        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertEqual((entry.description, entry.excerpt), ("5 < 6 and counting",) * 2)

    def test_reads_a_runtime_in_seconds_or_stamped(self):
        self.assertEqual(entry_of(podcast_lasting("742")).duration, 742)
        self.assertEqual(entry_of(podcast_lasting("2:03")).duration, 123)

    def test_refuses_a_runtime_the_column_cannot_hold(self):
        for value in ("9999999999", "-30", "12:", "one", "1:2:3:4", "0", "1.5"):
            with self.subTest(value=value):
                self.assertIsNone(entry_of(podcast_lasting(value)).duration)

    def test_artwork_named_relative_to_the_feed_resolves_against_it(self):
        for href, expected in (
            ("art/1.jpg", "https://example.org/feeds/art/1.jpg"),
            ("/art/1.jpg", "https://example.org/art/1.jpg"),
            ("//img.example.org/1.jpg", "https://img.example.org/1.jpg"),
        ):
            body = podcast().replace('href="https://img.example.org/1.jpg"', f'href="{href}"')
            with self.subTest(href=href):
                self.assertEqual(
                    entry_of(body, "https://example.org/feeds/rss.xml").image_url, expected
                )

    def test_keeps_the_page_of_an_item(self):
        self.assertEqual(entry_of(podcast()).page_url, PODCAST_PAGE)

    def test_a_page_resolves_against_the_feed_and_must_be_the_webs(self):
        for link, expected in (
            ("/episodes/2", "https://example.org/episodes/2"),
            ("javascript:alert(1)", ""),
            ("", ""),
        ):
            body = podcast().replace(PODCAST_PAGE, link)
            with self.subTest(link=link):
                self.assertEqual(entry_of(body, "https://example.org/feeds/rss").page_url, expected)

    def test_a_file_named_relative_to_the_feed_resolves_against_it(self):
        body = podcast().replace("https://audio.example.org/1.mp3", "episodes/1.mp3")
        entry = entry_of(body, "https://example.org/feeds/rss.xml")
        self.assertEqual(entry.media_url, "https://example.org/feeds/episodes/1.mp3")

    def test_an_item_with_an_unsafe_file_is_dropped(self):
        body = podcast().replace("https://audio.example.org/1.mp3", "file:///etc/passwd")
        self.assertEqual(parse(body, FEED_URL).entries, [])

    def test_a_show_that_publishes_one_video_is_still_a_podcast(self):
        # Parsing every item as video would drop all audio episodes.
        item = (
            "<item><guid>bonus</guid><title>A bonus clip</title>"
            '<media:embed url="https://video.example.org/videos/embed/x" />'
            '<enclosure url="https://video.example.org/x.mp4" type="video/mp4" /></item>'
        )
        feed = parse(podcast().replace("</channel>", item + "</channel>"), FEED_URL)

        self.assertEqual(feed.kind, FeedKind.PODCAST)
        self.assertEqual(
            [entry.media_url for entry in feed.entries], ["https://audio.example.org/1.mp3"]
        )

    def test_keeps_at_most_500_entries(self):
        items = "".join(
            f'<item><guid>{n}</guid><title>{n}</title><enclosure url="https://a.example.org/{n}.mp3" type="audio/mpeg"/></item>'  # noqa: E501
            for n in range(501)
        )
        body = podcast().replace("</channel>", items + "</channel>")

        self.assertEqual(len(parse(body, FEED_URL).entries), 500)


class ChannelTest(SimpleTestCase):
    def test_keeps_the_website_the_channel_names(self):
        self.assertEqual(parse(podcast(), FEED_URL).page_url, PODCAST_SITE)

    def test_names_no_website_the_channel_does_not_give_or_gives_as_something_else(self):
        without = podcast().replace(f"<link>{PODCAST_SITE}</link>", "")
        self.assertEqual(parse(without, FEED_URL).page_url, "")
        script = podcast().replace(PODCAST_SITE, "javascript:alert(1)")
        self.assertEqual(parse(script, FEED_URL).page_url, "")

    def test_reads_how_long_a_channel_may_be_cached(self):
        def ttl(value: str) -> int | None:
            return parse(
                podcast().replace("</channel>", f"<ttl>{value}</ttl></channel>"), FEED_URL
            ).ttl

        self.assertEqual(ttl("90"), 90)
        self.assertIsNone(ttl("soon"))
        self.assertIsNone(ttl("-5"))
        self.assertIsNone(parse(podcast(), FEED_URL).ttl)
        self.assertIsNone(parse(youtube(), YOUTUBE_FEED_URL).ttl)


FETCHED = "https://example.org/index.php/feed/"
SELF = "https://example.org/feed/"


def self_url(body: str, url: str = FETCHED) -> str:
    return parse(body, url).self_url


class SelfLinkTest(SimpleTestCase):
    def test_reads_the_https_url_on_the_feeds_own_host(self):
        self.assertEqual(self_url(podcast_naming(SELF)), SELF)
        self.assertEqual(self_url(podcast_naming("/feed/")), SELF)
        self.assertEqual(
            self_url(podcast_naming("/feed/"), "https://EXAMPLE.org/index.php/feed/"), SELF
        )
        # Apple's directory often lists the http URL of a feed served over https.
        self.assertEqual(self_url(podcast_naming(SELF), "http://example.org/feed"), SELF)

    def test_ignores_a_url_over_http_or_on_another_host_or_port(self):
        self.assertEqual(self_url(podcast()), "")
        self.assertEqual(self_url(podcast_naming("http://example.org/feed/")), "")
        self.assertEqual(
            self_url(podcast_naming("http://example.org/feed/"), "http://example.org/rss"), ""
        )
        self.assertEqual(self_url(podcast_naming("https://other.example.org/feed/")), "")
        self.assertEqual(self_url(podcast_naming("https://example.org:80/feed/")), "")
        # Over http on port 80, only the default https port counts as the same server.
        self.assertEqual(
            self_url(podcast_naming("https://example.org:8443/feed/"), "http://example.org/rss"), ""
        )

    def test_reads_the_atom_namespace_under_any_prefix(self):
        any_prefix = (
            podcast_naming(SELF)
            .replace("atom:link", "atom10:link")
            .replace("xmlns:atom=", "xmlns:atom10=")
            .replace('rel="self"', 'rel="Self"')
        )

        default_namespace = podcast().replace(
            "<channel>",
            '<channel><link xmlns="http://www.w3.org/2005/Atom" rel="self" href="/feed/" />',
        )

        self.assertEqual(self_url(any_prefix), SELF)
        self.assertEqual(self_url(default_namespace), SELF)

    def test_ignores_a_link_outside_the_atom_namespace(self):
        other_namespace = (
            podcast_naming(SELF)
            .replace("atom:link", "foo:link")
            .replace("<channel>", '<channel xmlns:foo="https://example.org/foo">')
        )

        redeclared = podcast_naming(SELF).replace(
            "<atom:link ", '<atom:link xmlns:atom="https://example.org/foo" '
        )

        self.assertEqual(self_url(other_namespace), "")
        self.assertEqual(self_url(redeclared), "")


class YouTubeTest(SimpleTestCase):
    def test_extracts_entries(self):
        feed = parse(youtube(), YOUTUBE_FEED_URL)
        self.assertEqual((feed.kind, feed.title), (FeedKind.YOUTUBE, "Good Channel"))

        [entry] = feed.entries
        self.assertEqual(
            (entry.video_id, entry.external_id, entry.title),
            ("abcdefghijk", "yt:video:abcdefghijk", "A good video"),
        )
        self.assertEqual(entry.published_at, datetime(2026, 9, 17, 12, tzinfo=UTC))

    def test_builds_the_channel_page_from_the_validated_id(self):
        self.assertEqual(
            parse(youtube(), YOUTUBE_FEED_URL).page_url,
            "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv",
        )

    def test_accepts_the_channel_id_without_its_uc_prefix(self):
        body = youtube().replace(">abcdefghijklmnopqrstuv<", ">UCabcdefghijklmnopqrstuv<")
        self.assertEqual(parse(body, YOUTUBE_FEED_URL).kind, FeedKind.YOUTUBE)

    def test_refuses_a_channel_feed_from_another_host(self):
        # The channel id is polled later, and any other server could name any channel.
        with self.assertRaises(parser.InvalidFeedError):
            parse(youtube(), "https://example.org/feeds/videos.xml")

    def test_refuses_a_malformed_channel_id(self):
        body = youtube().replace(">abcdefghijklmnopqrstuv<", ">abc<")
        with self.assertRaises(parser.InvalidFeedError):
            parse(body, YOUTUBE_FEED_URL)

    def test_skips_an_entry_without_title(self):
        body = youtube().replace("<title>A good video</title>", "")
        self.assertEqual(parse(body, YOUTUBE_FEED_URL).entries, [])

    def test_skips_a_malformed_video_id(self):
        body = youtube().replace("<yt:videoId>abcdefghijk<", "<yt:videoId>abc/def<")
        self.assertEqual(parse(body, YOUTUBE_FEED_URL).entries, [])

    def test_keeps_the_thumbnail_and_description(self):
        entry = entry_of(youtube(), YOUTUBE_FEED_URL)

        self.assertEqual(entry.image_url, "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg")
        self.assertEqual(entry.description, "What the video is about.")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertEqual(entry.excerpt, "What the video is about.")
        self.assertIsNone(entry.duration)

    def test_a_plain_text_description_is_stored_as_written(self):
        body = youtube().replace(
            "What the video is about.",
            "Chapters:\n00:00 One &lt;not a tag&gt; and 5 &lt; 6\n01:00 Two",
        )
        entry = entry_of(body, YOUTUBE_FEED_URL)

        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertIn("<not a tag>", entry.description)
        self.assertIn("\n01:00 Two", entry.description)
        self.assertIn("<not a tag>", entry.excerpt)

    def test_the_page_is_the_alternate_link_and_nothing_else(self):
        self.assertEqual(
            entry_of(youtube(), YOUTUBE_FEED_URL).page_url,
            "https://www.youtube.com/watch?v=abcdefghijk",
        )

        body = youtube().replace(
            '<link rel="alternate" href="https://www.youtube.com/watch?v=abcdefghijk"/>',
            '<link rel="self" href="https://www.youtube.com/feeds/x"/>',
        )
        self.assertEqual(entry_of(body, YOUTUBE_FEED_URL).page_url, "")


class RefusalTest(SimpleTestCase):
    def test_refuses_blogs_malformed_xml_and_document_type_declarations(self):
        for body in (
            "<html>hello</html>",
            "<rss><channel>",
            "<!DOCTYPE rss [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><rss><channel><title>&x;</title></channel></rss>",  # noqa: E501
            "<rss><channel><title>A blog</title><item><title>Post</title></item></channel></rss>",
            b"\xff\xfe\x00",
            "",
        ):
            with self.subTest(body=body), self.assertRaises(parser.InvalidFeedError):
                parse(body, FEED_URL)

    def test_refuses_a_declaration_the_xml_reader_would_accept(self):
        # Expat expands internal entities, which allows exponential growth.
        declared = podcast().replace(
            '<?xml version="1.0"?>', '<?xml version="1.0"?><!DOCTYPE rss [<!ENTITY show "Show">]>'
        )
        with self.assertRaises(parser.InvalidFeedError):
            parse(declared.replace("Small Hours", "&show;"), FEED_URL)

    def test_refuses_a_declaration_in_any_encoding(self):
        declared = podcast().replace(
            '<?xml version="1.0"?>',
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE rss [<!ENTITY show "Show">]>',
        )
        with self.assertRaises(parser.InvalidFeedError):
            parse(declared.replace("Small Hours", "&show;").encode("utf-16"), FEED_URL)

    def test_reads_a_feed_in_utf_16(self):
        body = podcast().replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>')
        self.assertEqual(parse(body.encode("utf-16"), FEED_URL).title, "Small Hours")

    def test_refuses_a_feed_without_title(self):
        with self.assertRaises(parser.InvalidFeedError):
            parse(podcast(title=""), FEED_URL)


class PeerTubeTest(SimpleTestCase):
    def test_reads_a_channel_feed(self):
        feed = parse(peertube(), PEERTUBE_FEED_URL)
        self.assertEqual(feed.kind, FeedKind.PEERTUBE)
        self.assertEqual(feed.title, "Talks")
        self.assertEqual(feed.icon_url, f"{PEERTUBE_ORIGIN}/lazy-static/avatars/talks.png")

    def test_an_entry_names_its_embed_and_audio_file_but_no_video_file(self):
        # The video renditions are HLS fragments; the instance's API names the playlist later.
        [entry] = parse(peertube(), PEERTUBE_FEED_URL).entries

        self.assertEqual(entry.external_id, PEERTUBE_WATCH)
        self.assertEqual(entry.title, "A talk")
        self.assertEqual(entry.embed_url, PEERTUBE_EMBED)
        self.assertEqual(entry.audio_url, PEERTUBE_AUDIO)
        self.assertEqual(entry.media_url, "")
        self.assertEqual(entry.page_url, PEERTUBE_WATCH)
        self.assertEqual(entry.duration, 1830)
        self.assertEqual(entry.image_url, f"{PEERTUBE_ORIGIN}/lazy-static/thumbnails/talk.jpg")
        self.assertEqual(entry.description, "<p>What the talk is about.</p>")
        self.assertEqual(entry.description_format, DescriptionFormat.HTML)
        self.assertEqual(entry.published_at, datetime(2026, 9, 17, 12, tzinfo=UTC))

    def test_items_with_an_embed_and_a_video_file_mark_peertube_without_a_generator(self):
        # The feed declares the podcast namespace, which alone would mark an empty podcast.
        feed = parse(peertube(generator=""), PEERTUBE_FEED_URL)
        self.assertEqual(feed.kind, FeedKind.PEERTUBE)

    def test_an_empty_channel_is_peertube_by_its_generator(self):
        body = peertube()
        body = body[: body.index("<item>")] + body[body.index("</item>") + len("</item>") :]
        feed = parse(body, PEERTUBE_FEED_URL)
        self.assertEqual(feed.kind, FeedKind.PEERTUBE)
        self.assertEqual(feed.entries, [])

    def test_an_item_without_an_embed_is_dropped(self):
        body = peertube().replace(f'<media:embed url="{PEERTUBE_EMBED}"/>', "")
        self.assertEqual(parse(body, PEERTUBE_FEED_URL).entries, [])

    def test_an_item_without_an_audio_file_keeps_its_embed(self):
        body = peertube().replace(f'url="{PEERTUBE_AUDIO}"', 'url=""')
        [entry] = parse(body, PEERTUBE_FEED_URL).entries
        self.assertEqual(entry.audio_url, "")
        self.assertEqual(entry.embed_url, PEERTUBE_EMBED)


class MediathekTest(SimpleTestCase):
    def test_reads_a_search_feed_without_variants_or_http_files(self):
        feed = parse(mediathek(), MEDIATHEK_FEED_URL)
        self.assertEqual(feed.kind, FeedKind.MEDIATHEK)
        self.assertEqual(feed.title, "Die Sendung mit der Maus · ARD")
        self.assertEqual(feed.ttl, 75)
        self.assertEqual((feed.page_url, feed.icon_url, feed.self_url), ("", "", ""))

        [entry] = feed.entries
        self.assertEqual(entry.title, "Sachgeschichte: Immer geradeaus")
        self.assertEqual(entry.media_url, MEDIATHEK_FILE)
        self.assertEqual(entry.page_url, MEDIATHEK_PAGE)
        self.assertEqual(entry.published_at, datetime(2026, 10, 4, 7, 30, tzinfo=UTC))
        self.assertEqual(entry.duration, 1800)
        self.assertEqual(entry.description, "Wie fährt ein Zug geradeaus?")
        self.assertEqual(entry.description_format, DescriptionFormat.TEXT)
        self.assertEqual(entry.excerpt, "Wie fährt ein Zug geradeaus?")

    def test_an_entry_is_known_by_its_page_and_title(self):
        # MediathekViewWeb's guid changes between fetches.
        [entry] = parse(mediathek(), MEDIATHEK_FEED_URL).entries
        self.assertEqual(entry.external_id, f"{MEDIATHEK_PAGE} Sachgeschichte: Immer geradeaus")

    def test_keeps_a_page_longer_than_other_values(self):
        page = MEDIATHEK_PAGE + "/" + "x" * 600
        item = mediathek_programme("Lang", "https://ard.example.org/x.mp4", page=page)
        self.assertEqual(parse(mediathek(item), MEDIATHEK_FEED_URL).entries[0].page_url, page)

    def test_an_entry_without_page_is_known_by_its_guid(self):
        item = mediathek_programme("Ohne Seite", "https://ard.example.org/x.mp4", page="", guid="x")
        entries = parse(mediathek(item), MEDIATHEK_FEED_URL).entries
        self.assertEqual(entries[0].external_id, "x=")
        self.assertEqual(entries[0].page_url, "")

    def test_drops_every_variant(self):
        for variant in (
            "Audiodeskription",
            "Hörfassung",
            "klare Sprache",
            "Gebärdensprache",
            "Trailer",
            "trailer",
        ):
            with self.subTest(variant=variant):
                item = mediathek_programme(f"Folge 2 ({variant})", "https://ard.example.org/2.mp4")
                titles = [e.title for e in parse(mediathek(item), MEDIATHEK_FEED_URL).entries]
                self.assertEqual(titles, ["Sachgeschichte: Immer geradeaus"])

    def test_a_word_containing_trailer_is_no_variant(self):
        item = mediathek_programme(
            "Trailerpark", "https://ard.example.org/2.mp4", page="", guid="t"
        )
        titles = [e.title for e in parse(mediathek(item), MEDIATHEK_FEED_URL).entries]
        self.assertEqual(titles, ["Trailerpark", "Sachgeschichte: Immer geradeaus"])

    def test_the_open_copy_takes_the_place_of_a_geo_blocked_one(self):
        for blocked in ("/geo/de-at-ch/maus/1.mp4", "/de/maus/1.mp4", "/cms-austria/maus/1.mp4"):
            with self.subTest(blocked=blocked):
                copies = mediathek_programme(
                    "Sachgeschichte: Immer geradeaus", f"https://ard.example.org{blocked}", guid="g"
                ) + mediathek_programme("Lachgeschichte", "https://ard.example.org/maus/lach.mp4")
                entries = parse(mediathek(copies), MEDIATHEK_FEED_URL).entries

                self.assertEqual(
                    [(e.title, e.media_url) for e in entries],
                    [
                        ("Sachgeschichte: Immer geradeaus", MEDIATHEK_FILE),
                        ("Lachgeschichte", "https://ard.example.org/maus/lach.mp4"),
                    ],
                )

    def test_the_first_copy_stays_when_every_copy_is_blocked_or_open(self):
        copy = mediathek_programme(
            "Sachgeschichte: Immer geradeaus", "https://ard.example.org/copy.mp4", guid="c"
        )
        [entry] = parse(mediathek(copy), MEDIATHEK_FEED_URL).entries
        self.assertEqual(entry.media_url, "https://ard.example.org/copy.mp4")

    def test_programmes_without_page_stay_apart(self):
        items = mediathek_programme("Gleich", "https://a.example.org/1.mp4", page="", guid="1")
        items += mediathek_programme("Gleich", "https://a.example.org/2.mp4", page="", guid="2")
        entries = parse(mediathek(items), MEDIATHEK_FEED_URL).entries
        self.assertEqual([e.external_id for e in entries[:2]], ["1=", "2="])

    def test_only_the_public_feed_address_marks_a_mediathek_feed(self):
        for url in (
            "https://example.org/feed?query=x",
            "http://mediathekviewweb.de/feed?query=x",
            "https://mediathekviewweb.de/other?query=x",
        ):
            with self.subTest(url=url), self.assertRaises(parser.InvalidFeedError):
                parse(mediathek(), url)

    def test_a_series_without_programmes_is_named_after_its_search(self):
        body = mediathek()
        body = body[: body.index("<item>")] + body[body.rindex("</item>") + len("</item>") :]
        feed = parse(body, MEDIATHEK_FEED_URL)
        self.assertEqual((feed.title, feed.entries), ("Die Sendung mit der Maus · ard", []))

    def test_the_topic_alone_names_a_series_without_broadcaster(self):
        feed = parse(mediathek().replace("<![CDATA[ARD]]>", ""), MEDIATHEK_FEED_URL)
        self.assertEqual(feed.title, "Die Sendung mit der Maus")


class ChapterTest(SimpleTestCase):
    def test_reads_the_chapters_an_item_lists(self):
        chapters = """
        <psc:chapters version="1.2" xmlns:psc="http://podlove.org/simple-chapters">
          <psc:chapter start="00:00:00.000" title="Intro" />
          <psc:chapter start="00:01:58.500" title="Akkus &amp; Laderegler" href="https://example.org/a" />
          <psc:chapter start="4:51" title="Solar" />
        </psc:chapters>
        """  # noqa: E501
        entry = entry_of(with_item_extra(chapters))

        self.assertEqual(
            entry.chapters,
            [
                {"at": 0, "title": "Intro"},
                {"at": 118, "title": "Akkus & Laderegler"},
                {"at": 291, "title": "Solar"},
            ],
        )
        self.assertEqual(entry.chapters_url, "")

    def test_skips_a_start_no_episode_could_reach(self):
        # The prefix is undeclared, as in some real feeds.
        chapters = (
            '<psc:chapters><psc:chapter start="1e308:00" title="Kaputt" />'
            '<psc:chapter start="0" title="A" /><psc:chapter start="200:00:00" title="Zu weit" />'
            '<psc:chapter start="nan" title="Nichts" /><psc:chapter start="60" title="B" />'
            "</psc:chapters>"
        )

        self.assertEqual(chapter_titles(chapters), ["A", "B"])

    def test_puts_chapters_in_time_order(self):
        chapters = (
            '<psc:chapters><psc:chapter start="00:10:00" title="Später" />'
            '<psc:chapter start="0" title="Anfang" /></psc:chapters>'
        )
        self.assertEqual(chapter_titles(chapters), ["Anfang", "Später"])

    def test_fewer_than_two_chapters_leave_room_for_a_linked_file(self):
        extra = (
            '<psc:chapters><psc:chapter start="0" title="Einzig" />'
            '<psc:chapter start="x" title="Kaputt" /></psc:chapters>'
            '<podcast:chapters url="/c.json" type="application/json+chapters"/>'
        )
        entry = entry_of(with_item_extra(extra))

        self.assertIsNone(entry.chapters)
        self.assertEqual(entry.chapters_url, "https://example.org/c.json")

    def test_keeps_the_chapters_file_spelled_url_or_href(self):
        # Podcasting 2.0 says url; Podigee writes href.
        for attribute in ("url", "href"):
            link = f'<podcast:chapters {attribute}="/43/chapters.json" type="application/json+chapters"/>'  # noqa: E501
            entry = entry_of(with_item_extra(link))
            with self.subTest(attribute=attribute):
                self.assertEqual(entry.chapters_url, "https://example.org/43/chapters.json")
                self.assertIsNone(entry.chapters)

    def test_an_item_naming_no_chapters_has_none(self):
        for entry in (entry_of(podcast()), entry_of(youtube(), YOUTUBE_FEED_URL)):
            self.assertEqual((entry.chapters, entry.chapters_url), (None, ""))


class DateTest(SimpleTestCase):
    def published(self, value: str) -> datetime | None:
        return entry_of(podcast_published(value)).published_at

    def test_reads_the_forms_publishers_write(self):
        nine = datetime(2026, 9, 18, 9, tzinfo=UTC)
        for value, expected in (
            ("Fri, 18 Sep 2026 09:00:00 GMT", nine),
            ("Fri, 18 Sep 2026 09:00:00 +0000", nine),
            ("Fri, 18 Sep 2026 11:00:00 +0200", nine),
            ("18 Sep 2026 09:00:00 UT", nine),
            ("Fri, 18 Sep 2026 05:00:00 EDT", nine),
            ("Fri, 18 Sep 2026 02:00:00 PDT", nine),
            ("Fri, 18 Sep 2026 09:00 GMT", nine),
            ("Fri, 18 Sep 26 09:00:00 GMT", nine),
            ("Fri, 18 Sep 2026 09:00:00 -0000", nine),
            ("2026-09-18T09:00:00Z", nine),
            ("2026-09-18T11:00:00+02:00", nine),
            ("2026-09-18T09:00:00", nine),
        ):
            with self.subTest(value=value):
                self.assertEqual(self.published(value), expected)

    def test_an_unreadable_date_is_none(self):
        for value in ("", "yesterday", "Fri, 32 Sep 2026 09:00:00 GMT", "2026-13-01"):
            with self.subTest(value=value):
                self.assertIsNone(self.published(value))


class FieldTest(SimpleTestCase):
    def test_a_title_is_cut_at_the_column_length(self):
        entry = entry_of(podcast().replace("One &amp; two", "x" * 600))
        self.assertEqual(len(entry.title), 512)

    def test_notes_are_capped(self):
        long_notes = "<p>" + "word " * 5000 + "</p>"
        entry = entry_of(podcast_noting(long_notes))
        self.assertEqual(len(entry.description), 20_000)
        self.assertLessEqual(len(entry.excerpt), 300)

    def test_an_excerpt_comes_from_the_start_of_long_notes(self):
        # The notes are read in parts; a word across two parts stays one word.
        notes = "<p>" + "x" * 1999 + "word</p>" + "<p>more</p>" * 3000
        excerpt = entry_of(podcast_noting(notes)).excerpt

        self.assertEqual(excerpt, ("x" * 1999 + "word")[:300])
        self.assertEqual(
            entry_of(podcast_noting("<p>a" + "b" * 2100 + "</p>")).excerpt, "a" + "b" * 299
        )

    def test_an_excerpt_collects_text_from_markup_heavy_notes(self):
        # Each part of the notes holds little text, so the excerpt spans several parts.
        notes = ('<p><span data-x="' + "y" * 200 + '">word</span></p>') * 200
        self.assertEqual(entry_of(podcast_noting(notes)).excerpt, " ".join(["word"] * 60)[:300])

    def test_an_excerpt_skips_a_long_style_block(self):
        notes = "<style>" + "p {}" * 2000 + "</style><p>Text after the style</p>"
        self.assertEqual(entry_of(podcast_noting(notes)).excerpt, "Text after the style")

    def test_an_excerpt_keeps_words_of_adjacent_paragraphs_apart(self):
        body = podcast_noting("<p>First</p><p>Second, <b>bold</b>.</p>")
        self.assertEqual(entry_of(body).excerpt, "First Second, bold.")


class PlainTextTest(SimpleTestCase):
    def test_joins_text_nodes_with_a_space_and_drops_scripts(self):
        self.assertEqual(
            parser.plain_text("<p>One</p><p>two <b>three</b></p><script>x()</script>"),
            "One two  three",
        )
