# SPDX-License-Identifier: AGPL-3.0-or-later
"""Feed documents as publishers send them."""

import json
import re

from sikio.feeds.parser import MEDIATHEK_PUBLIC

PODCAST_SITE = "https://example.org/show"
PODCAST_PAGE = "https://example.org/episodes/1"
YOUTUBE_FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv"
YOUTUBE_SHORTS_URL = (
    "https://www.youtube.com/feeds/videos.xml?playlist_id=UUSHabcdefghijklmnopqrstuv"
)


def podcast(title: str = "Small Hours") -> str:
    return f"""<?xml version="1.0"?><rss version="2.0" xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel><title>{title}</title><link>{PODCAST_SITE}</link><description>A thoughtful podcast</description>
<itunes:image href="https://img.example.org/show.jpg" />
<item><guid>episode-1</guid><title>One &amp; two</title><link>{PODCAST_PAGE}</link><pubDate>Fri, 18 Sep 2026 09:00:00 GMT</pubDate>
<itunes:image href="https://img.example.org/1.jpg" />
<itunes:duration>01:02:03</itunes:duration>
<description>Plain summary</description>
<content:encoded><![CDATA[<p>Notes with a <a href="https://example.org">link</a>.</p><script>alert(1)</script>]]></content:encoded>
<enclosure url="https://audio.example.org/1.mp3" type="audio/mpeg" length="12" /></item></channel></rss>
"""  # noqa: E501


def thin_podcast() -> str:
    """The podcast without links, episode image, duration, description or show notes."""

    body = podcast()
    for removed in (
        f"<link>{PODCAST_SITE}</link>",
        f"<link>{PODCAST_PAGE}</link>",
        '<itunes:image href="https://img.example.org/1.jpg" />',
        "<itunes:duration>01:02:03</itunes:duration>",
        "<description>Plain summary</description>",
    ):
        body = body.replace(removed, "")

    return without_notes(body)


def without_notes(body: str) -> str:
    return re.sub(r"<content:encoded>.*?</content:encoded>", "", body, flags=re.S)


def podcast_naming(href: str) -> str:
    """The podcast with `href` in `atom:link rel="self"`."""

    feed = podcast().replace(
        '<rss version="2.0"', '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"'
    )
    return feed.replace("<channel>", f'<channel><atom:link rel="self" href="{href}" />')


def podcast_noting(notes: str) -> str:
    """The podcast with `notes` as the episode's HTML show notes."""

    return re.sub(r"<!\[CDATA\[.*?\]\]>", lambda _: f"<![CDATA[{notes}]]>", podcast(), flags=re.S)


def podcast_lasting(duration: str) -> str:
    return podcast().replace(
        "<itunes:duration>01:02:03</itunes:duration>",
        f"<itunes:duration>{duration}</itunes:duration>",
    )


def podcast_published(date: str) -> str:
    return podcast().replace(
        "<pubDate>Fri, 18 Sep 2026 09:00:00 GMT</pubDate>", f"<pubDate>{date}</pubDate>"
    )


def youtube() -> str:
    return """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/">
  <title>Good Channel</title><yt:channelId>abcdefghijklmnopqrstuv</yt:channelId>
  <entry><id>yt:video:abcdefghijk</id><yt:videoId>abcdefghijk</yt:videoId><title>A good video</title>
  <link rel="alternate" href="https://www.youtube.com/watch?v=abcdefghijk"/>
  <published>2026-09-17T12:00:00+00:00</published>
  <media:group>
    <media:thumbnail url="https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg" width="480" height="360" />
    <media:description>What the video is about.</media:description>
  </media:group>
  </entry>
</feed>
"""  # noqa: E501


def described(text: str, published: str = "") -> str:
    """A watch page whose `ytInitialData` holds the video's description, as YouTube writes it.

    `published` adds the page's `datePublished` microdata.
    """

    secondary = {"videoSecondaryInfoRenderer": {"attributedDescription": {"content": text}}}
    contents = [{"videoPrimaryInfoRenderer": {}}, secondary]
    data = {
        "contents": {"twoColumnWatchNextResults": {"results": {"results": {"contents": contents}}}}
    }
    script = f"<script>var ytInitialData = {json.dumps(data)};</script>"
    meta = f'<meta itemprop="datePublished" content="{published}">' if published else ""
    return f"<!doctype html><html><head>{meta}</head><body>{script}</body></html>"


PEERTUBE_ORIGIN = "https://video.example.org"
PEERTUBE_FEED_URL = f"{PEERTUBE_ORIGIN}/feeds/videos.xml?videoChannelId=7"
PEERTUBE_WATCH = f"{PEERTUBE_ORIGIN}/w/kq1hZBTdKAD9bVpwFCyWGr"
PEERTUBE_EMBED = f"{PEERTUBE_ORIGIN}/videos/embed/9c9de5e8-0a1e-484a-b099-e80766180a6d"
PEERTUBE_AUDIO = f"{PEERTUBE_ORIGIN}/static/streaming-playlists/hls/x/audio-0.m4a"


def peertube(generator: str = f"PeerTube - {PEERTUBE_ORIGIN}") -> str:
    """A channel feed as PeerTube 7 writes it: the podcast namespace, renditions per item."""

    return f"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:media="http://search.yahoo.com/mrss/" xmlns:podcast="https://podcastindex.org/namespace/1.0">
  <channel>
    <title>Talks</title>
    <link>{PEERTUBE_ORIGIN}/c/talks/videos</link>
    <generator>{generator}</generator>
    <image><url>{PEERTUBE_ORIGIN}/lazy-static/avatars/talks.png</url></image>
    <item>
      <title>A talk</title>
      <link>{PEERTUBE_WATCH}</link>
      <guid>{PEERTUBE_WATCH}</guid>
      <pubDate>Thu, 17 Sep 2026 12:00:00 GMT</pubDate>
      <description><![CDATA[<p>What the talk is about.</p>]]></description>
      <enclosure url="{PEERTUBE_ORIGIN}/download/videos/talk-1080.mp4" length="1000" type="video/mp4"/>
      <media:group>
        <media:content url="{PEERTUBE_ORIGIN}/static/streaming-playlists/hls/x/1080.mp4" type="video/mp4" medium="video" height="1080" duration="1830"/>
        <media:content url="{PEERTUBE_AUDIO}" type="audio/mp4" medium="audio" height="0" duration="1830"/>
      </media:group>
      <media:embed url="{PEERTUBE_EMBED}"/>
      <media:thumbnail url="{PEERTUBE_ORIGIN}/lazy-static/thumbnails/talk.jpg" height="122" width="223"/>
    </item>
  </channel>
</rss>
"""  # noqa: E501


MEDIATHEK_FEED_URL = (
    "https://mediathekviewweb.de/feed?query=%21ard+%23Die%2CSendung%2Cmit%2Cder%2CMaus&size=20"
)
MEDIATHEK_PAGE = "https://www.ardmediathek.de/video/maus-1"
MEDIATHEK_FILE = "https://ard.example.org/maus/1.mp4"


def mediathek(items: str = "") -> str:
    """A MediathekViewWeb search feed: one programme, its sign-language copy, one over http.

    `items` goes in front of the first item.
    """

    return f"""<?xml version="1.0" encoding="UTF-8"?><rss xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">
  <channel>
    <title><![CDATA[MVW - !ard #Die,Sendung,mit,der,Maus | Überall]]></title>
    <generator>RSS for Node</generator>
    <ttl>75</ttl>
    {items}
    <item>
      <title><![CDATA[Sachgeschichte: Immer geradeaus]]></title>
      <description><![CDATA[Wie fährt ein Zug geradeaus?]]></description>
      <link>{MEDIATHEK_FILE}</link>
      <guid isPermaLink="false">maus-1=</guid>
      <category><![CDATA[Die Sendung mit der Maus]]></category>
      <dc:creator><![CDATA[ARD]]></dc:creator>
      <pubDate>Sun, 04 Oct 2026 07:30:00 GMT</pubDate>
      <enclosure url="{MEDIATHEK_FILE}" length="1000" type="video/mp4"/>
      <duration>1800</duration>
      <websiteUrl>{MEDIATHEK_PAGE}</websiteUrl>
    </item>
    <item>
      <title><![CDATA[Sachgeschichte: Immer geradeaus (Gebärdensprache)]]></title>
      <link>https://ard.example.org/maus/1-dgs.mp4</link>
      <guid isPermaLink="false">maus-1-dgs=</guid>
      <category><![CDATA[Die Sendung mit der Maus]]></category>
      <dc:creator><![CDATA[ARD]]></dc:creator>
      <pubDate>Sun, 04 Oct 2026 07:30:00 GMT</pubDate>
      <enclosure url="https://ard.example.org/maus/1-dgs.mp4" length="1000" type="video/mp4"/>
    </item>
    <item>
      <title><![CDATA[Nur über http]]></title>
      <guid isPermaLink="false">maus-2=</guid>
      <pubDate>Sun, 27 Sep 2026 07:30:00 GMT</pubDate>
      <enclosure url="http://ard.example.org/maus/2.mp4" length="1000" type="video/mp4"/>
    </item>
  </channel>
</rss>
"""  # noqa: E501


def mediathek_programme(title: str, file: str, page: str = MEDIATHEK_PAGE, guid: str = "") -> str:
    """One item as MediathekViewWeb writes it, for `mediathek(items)`."""

    return f"""<item><title>{title}</title><guid>{guid or title}=</guid>
      <enclosure url="{file}" type="video/mp4"/><websiteUrl>{page}</websiteUrl></item>"""


# The series feed the Elixir version names, so a moved library finds it as followed.
MAUS_SERIES = (
    f"{MEDIATHEK_PUBLIC}/feed?everywhere=false&future=false"
    "&query=%21ARD+%23Die%2CSendung%2Cmit%2Cder%2CMaus&size=20"
)


def programme(**fields) -> dict:
    """A hit of MediathekViewWeb's query API."""

    return {
        "id": "maus-1=",
        "channel": "ARD",
        "topic": "Die Sendung mit der Maus",
        "title": "Sachgeschichte: Immer geradeaus",
        "description": "Wie fährt ein Zug geradeaus?",
        "timestamp": 1791099000,
        "duration": 1800,
        "url_video": "https://ard.example.org/maus/1.mp4",
        "url_video_hd": "https://ard.example.org/maus/1-hd.mp4",
        "url_website": "https://www.ardmediathek.de/video/maus-1",
    } | fields


def mediathek_results(*hits: object) -> dict:
    return {"result": {"results": list(hits)}, "err": None}


DJANGOTV_FEED_URL = "https://djangotv.com/conferences/djangocon-europe/feed/"
DJANGOTV_YEAR_FEED_URL = "https://djangotv.com/videos/djangocon-europe/2026/feed/"


def djangotv_link(slug: str, year: int = 2026) -> str:
    return f"https://djangotv.com/videos/djangocon-europe/{year}/{slug}/"


def djangotv_video(slug: str) -> str:
    """The YouTube video id of the item `slug`."""

    return slug[:11].ljust(11, "x")


def djangotv(*slugs: str, title: str = "Latest videos from DjangoCon Europe", day: int = 26) -> str:
    """A DjangoTV feed: its items name a page and a YouTube embed."""

    items = "".join(
        f"<item><title>Talk {slug}</title><link>{djangotv_link(slug)}</link>"
        f"<description>About {slug}\n\nBy a speaker.</description>"
        f"<pubDate>Mon, {day} Oct 2026 08:04:28 +0000</pubDate>"
        f"<guid>{djangotv_link(slug)}</guid>"
        '<media:content duration="1516" medium="video" '
        f'url="https://www.youtube.com/embed/{djangotv_video(slug)}"/>'
        f'<media:thumbnail url="https://i.ytimg.com/vi/{djangotv_video(slug)}/hqdefault.jpg"/>'
        "</item>"
        for slug in slugs or ("a-good-talk",)
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">'
        '<channel xmlns:media="http://search.yahoo.com/mrss/">'
        f"<title>{title}</title><link>https://djangotv.com/conferences/djangocon-europe/</link>"
        f'<atom:link href="{DJANGOTV_FEED_URL}" rel="self"/>{items}</channel></rss>'
    )


CCC_FEED_URL = "https://media.ccc.de/c/40c3/podcast/mp4-hq.xml"
CCC_API = "https://api.media.ccc.de/public"
# What media.ccc.de answers, with status 200, for a conference without a talk in this format.
CCC_NO_TALKS = """<?xml version="1.0" encoding="UTF-8"?>
<hash>
  <status type="symbol">error</status>
</hash>
"""


def ccc_guid(slug: str) -> str:
    return f"guid-of-{slug}"


def ccc_talk(slug: str, *, day: int = 27, uploaded: int = 1) -> str:
    """An item of a conference's feed. Its guid is the file with the time of its upload."""

    file = f"https://cdn.media.ccc.de/congress/2026/h264-hd/40c3-{slug}_hd.mp4"
    picture = f"https://static.media.ccc.de/media/congress/2026/{slug}.jpg"
    return (
        f"<item><title>Talk {slug} (40c3)</title>"
        f"<link>https://media.ccc.de/v/40c3-{slug}</link>"
        f"<description>About {slug}\n\nLicensed to the public.</description>"
        f'<enclosure url="{file}" length="971698428" type="video/mp4"/>'
        f"<pubDate>Sun, {day} Dec 2026 11:00:00 +0100</pubDate>"
        f'<guid isPermaLink="true">{file}?{uploaded}</guid>'
        f"<dc:identifier>{ccc_guid(slug)}</dc:identifier>"
        "<itunes:duration>01:01:36</itunes:duration>"
        f'<itunes:image href="{picture}"/></item>'
    )


def ccc(*talks: str) -> str:
    """The feed of a conference on media.ccc.de with the items `talks`."""

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>'
        "<title>Chaos Computer Club - 40C3: Model Citizens (high quality mp4)</title>"
        "<link>https://media.ccc.de/c/40c3</link>"
        f"{''.join(talks or (ccc_talk('opening'),))}</channel></rss>"
    )


def ccc_recording(name: str, kind: str = "video/mp4", language: str = "deu") -> dict:
    """A file of a talk, as the API lists it."""

    url = f"https://cdn.media.ccc.de/congress/2026/{name}"
    return {"mime_type": kind, "language": language, "recording_url": url}


def ccc_event(slug: str, *recordings: dict) -> dict:
    """What the API states about a talk; without `recordings`, its MP4 file alone."""

    return {
        "guid": ccc_guid(slug),
        "slug": f"40c3-{slug}",
        "title": f"Talk {slug}",
        "thumb_url": f"https://static.media.ccc.de/media/congress/2026/{slug}.jpg",
        "original_language": "deu",
        "conference_title": "40C3: Model Citizens",
        "conference_url": f"{CCC_API}/conferences/40c3",
        "recordings": list(recordings or (ccc_recording(f"h264-hd/40c3-{slug}_hd.mp4"),)),
    }


def ccc_conference(acronym: str = "40c3", **fields) -> dict:
    """A conference in the API's list."""

    return {
        "acronym": acronym,
        "title": "40C3: Model Citizens",
        "logo_url": f"https://static.media.ccc.de/media/{acronym}/logo.png",
        "event_last_released_at": None,
    } | fields
