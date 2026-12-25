# SPDX-License-Identifier: AGPL-3.0-or-later
"""The websites of the broadcasters MediathekViewWeb lists, by its channel names.

A series is the search for a topic on a channel, so its feed URL names the channel. The website
names the broadcaster's icon, which stands in for the series' missing picture. Broadcasters
whose site gave no usable icon or answered 403 are left out, so their series show their
initial. The Elixir version checked them on 2026-10-11: arte, NDR, ONE, Radio Bremen and SR.
"""

from sikio.feeds.parser import search_words

SITES = {
    "ard": "https://www.daserste.de",
    "ard-alpha": "https://www.ardalpha.de",
    "br": "https://www.br.de",
    "dw": "https://www.dw.com",
    "funk.net": "https://www.funk.net",
    "hr": "https://www.hr.de",
    "kika": "https://www.kika.de",
    "mdr": "https://www.mdr.de",
    "orf": "https://on.orf.at",
    "phoenix": "https://www.phoenix.de",
    "rbb": "https://www.rbb-online.de",
    "srf": "https://www.srf.ch",
    "swr": "https://www.swr.de",
    "tagesschau24": "https://www.tagesschau.de",
    "wdr": "https://www1.wdr.de",
    "zdf": "https://www.zdf.de",
    "zdf-tivi": "https://www.zdf.de",
    "3sat": "https://www.3sat.de",
}


def site(feed_url: str) -> str | None:
    """The website of the first channel a series' feed URL searches, or None."""

    channel = next((word[1:] for word in search_words(feed_url) if word.startswith("!")), "")
    return SITES.get(channel.lower())
