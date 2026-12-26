# SPDX-License-Identifier: AGPL-3.0-or-later
"""media.ccc.de: links to conferences and talks, the talks' files and the searches."""

import re
from dataclasses import replace
from urllib.parse import quote, unquote, urlencode, urlsplit

from sikio.feeds import http, refresh, search_rank
from sikio.feeds.discovery.base import (
    DiscoveryError,
    Found,
    SEARCH_HITS,
    SearchResult,
    Stream,
    is_https,
    read_json,
    string,
    term_of,
)
from sikio.feeds.discovery.polling import external_ids, fetch
from sikio.feeds.parser import CCC_PUBLIC, MAX_VALUE, ccc_feed, ccc_page, external_id

# The feeds of a conference on media.ccc.de in one of its video formats.
CCC_VIDEO_FEED = re.compile(r"\A(?:mp4|webm|av1)(?:-[hl]q)?\.xml\Z")
# The conference a link in one of its pages names.
CCC_CONFERENCE_LINK = re.compile(r'href="(?:https://media\.ccc\.de)?/c/([^/?#"]+)')
# Seconds to look up a conference the list of media.ccc.de leaves out.
CCC_LOOKUP_SECONDS = 2


def ccc_link(url: str) -> Found | None:
    """The conference a link of media.ccc.de leads to; None for another page or an audio feed.

    A talk's link names the talk as the episode, if the conference's feed lists it.
    """

    path = [unquote(part) for part in urlsplit(url).path.split("/") if part]
    match path:
        case ["v", slug, *_]:
            return _ccc_talk(slug)
        case ["c", conference, "podcast", name] if CCC_VIDEO_FEED.match(name):
            return fetch(ccc_feed(conference))
        case ["c", _, "podcast", *_]:
            return None
        case ["c", conference, *_]:
            return fetch(ccc_feed(conference), (ccc_page(conference),))
        case ["b", *_]:
            return _ccc_folder(url)
    return None


def _ccc_folder(url: str) -> Found:
    """The conference whose folder on media.ccc.de `url` is.

    A folder's page links every conference below it, so exactly one link names the conference.
    """

    try:
        response = http.get(url)
    except http.FetchError as error:
        raise DiscoveryError(type(error).__name__) from error

    if response.status != 200:
        raise DiscoveryError("unavailable" if http.transient(response) else "not_found")

    linked = set(CCC_CONFERENCE_LINK.findall(response.body.decode("utf-8", "replace")))
    if len(linked) != 1:
        raise DiscoveryError("not_found")

    conference = unquote(linked.pop())
    return fetch(ccc_feed(conference), (ccc_page(conference),))


def _ccc_talk(slug: str) -> Found:
    try:
        talk = read_json(f"{refresh.CCC_API}/events/{quote(slug, safe='')}")
    except DiscoveryError as error:
        raise DiscoveryError("not_found") from error

    conference = _ccc_acronym(talk)
    if not conference:
        raise DiscoveryError("not_found")

    found = fetch(ccc_feed(conference))
    held = external_id(string(talk.get("guid")))
    return replace(found, episode=held) if held in external_ids(found.feed) else found


def _ccc_acronym(talk: dict) -> str:
    """The acronym of a talk's conference, which the API names by its address."""

    return unquote(string(talk.get("conference_url")).rpartition("/")[2])


def ccc_conference_search(term: str) -> list[SearchResult]:
    """Conferences on media.ccc.de with every word of `term` in their title or acronym.

    The API lists every conference with talks and has no search for them. One without talks
    is asked for by its acronym.
    """

    term = term_of(term)
    words = search_rank.normalized(term).split()
    if not words:
        return []

    hits = []
    for hit in filter(None, map(_ccc_conference_hit, _ccc_list("conferences", "conferences"))):
        text = search_rank.normalized(f"{hit.title} {hit.author}")
        if all(word in text for word in words):
            hits.append(hit)

    # An acronym such as 40c3 or gpn22 holds a digit; other words are not asked for.
    listed = any(hit.author.lower() == term.lower() for hit in hits)
    if not listed and re.fullmatch(r"(?=.*\d)[\w-]+", term, re.ASCII):
        hits += _ccc_unlisted(term)

    hits.sort(key=lambda hit: -search_rank.score(term, hit.title, hit.author))
    return hits[:SEARCH_HITS]


def _ccc_unlisted(acronym: str) -> list[SearchResult]:
    """The conference with this acronym, asked for as typed and then in lower case.

    The API tells the cases apart. A failure finds nothing, so the listed ones still count.
    """

    with http.deadline(CCC_LOOKUP_SECONDS):
        for name in dict.fromkeys((acronym, acronym.lower())):
            try:
                hit = _ccc_conference_hit(read_json(f"{refresh.CCC_API}/conferences/{name}"))
            except DiscoveryError:
                continue
            if hit:
                return [hit]

    return []


def _ccc_conference_hit(conference: dict) -> SearchResult | None:
    acronym, title = string(conference.get("acronym")), string(conference.get("title"))
    if not acronym or not title:
        return None

    logo = http.resolve(string(conference.get("logo_url")), CCC_PUBLIC) or ""
    return SearchResult(
        url=ccc_feed(acronym),
        title=title[:MAX_VALUE],
        author=acronym,
        # The picture cache takes no SVG.
        icon_url="" if logo.endswith(".svg") else logo,
        kind="ccc-conference",
    )


def ccc_talk_search(term: str) -> list[SearchResult]:
    """Talks on media.ccc.de that match `term` and have an MP4 file, best match first."""

    query = urlencode({"q": term_of(term)})
    return list(filter(None, map(_ccc_talk_hit, _ccc_list(f"events/search?{query}", "events"))))


def _ccc_talk_hit(talk: dict) -> SearchResult | None:
    slug, title = string(talk.get("slug")), string(talk.get("title")).strip()
    conference = _ccc_acronym(talk)
    if not slug or not title or not conference or not _ccc_files(talk, "video/mp4"):
        return None

    return SearchResult(
        url=ccc_feed(conference),
        title=title[:MAX_VALUE],
        author=string(talk.get("conference_title")),
        icon_url=http.resolve(string(talk.get("thumb_url")), CCC_PUBLIC) or "",
        kind="ccc-talk",
        link=f"{CCC_PUBLIC}/v/{quote(slug, safe='')}",
    )


def _ccc_list(path: str, name: str) -> list[dict]:
    """The objects in the list `name` of the API's answer to `path`."""

    try:
        found = read_json(f"{refresh.CCC_API}/{path}").get(name)
    except DiscoveryError as error:
        raise DiscoveryError("ccc_unavailable") from error

    if not isinstance(found, list):
        raise DiscoveryError("ccc_unavailable")
    return _dicts(found)


def _ccc_files(talk: dict, kind: str) -> dict[str, str]:
    """The https files of a talk with the MIME type `kind`, each with its first language.

    Files of high quality come first. Recordings of the slides alone are left out.
    """

    recordings = _dicts(talk.get("recordings"))
    files = {}
    for each in sorted(recordings, key=lambda each: each.get("high_quality") is not True):
        url = string(each.get("recording_url"))
        slides = string(each.get("folder")).startswith("slides")
        if each.get("mime_type") == kind and is_https(url) and not slides:
            files[url] = string(each.get("language")).split("-")[0]

    return files


def ccc_stream(talk_id: str, stored: str) -> Stream:
    """The MP4 file of a talk in its original language, and the MP3 file in the same one.

    A conference's feeds name a translation for some talks, so the API is asked. `stored`, the
    feed's file, plays when it is an original, or when the API names none or fails.
    """

    try:
        talk = read_json(f"{refresh.CCC_API}/events/{quote(talk_id, safe='')}")
    except DiscoveryError:
        return Stream(stored)

    original = string(talk.get("original_language"))
    videos = _ccc_files(talk, "video/mp4")
    video = stored if videos.get(stored) == original else _spoken(videos, original) or stored
    return Stream(video, _spoken(_ccc_files(talk, "audio/mpeg"), videos.get(video, "")))


def _spoken(files: dict[str, str], language: str) -> str:
    """The first of the files in `language`; "" without one or without a language."""

    return next((url for url, spoken in files.items() if language and spoken == language), "")


def _dicts(value: object) -> list[dict]:
    """The objects in a list of an API's answer; none for any other value."""

    return [each for each in value if isinstance(each, dict)] if isinstance(value, list) else []
