# SPDX-License-Identifier: AGPL-3.0-or-later
"""Adding a source: a pasted link shows the feeds it leads to, a term the hits of a search, and
one of them is subscribed.

Discovery and the searches run inside the request; the searches run at once, with a deadline.
The page keeps nothing on the server: each row carries a signed token with its feed's URL,
aliases and picture, and subscribing fetches the feed again through it. The signature keeps a
client from tying a link of its choice to a feed as an alias. A Mediathek programme's row
carries the programme itself, since the search cannot look one up again.
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from typing import cast

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.formats import date_format
from django.utils.functional import Promise
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext, pgettext_lazy
from django.views.decorators.http import require_http_methods

from sikio import library, paths, pictures
from sikio.feeds import discovery
from sikio.forms import SubscribeForm
from sikio.feeds.search_rank import score
from sikio.library import Filters
from sikio.models import PLATFORM_OFF, FeedAlias, FeedKind, Platforms, Subscription, User
from sikio.views import HtmxHttpRequest, load_page

SALT = "sikio.sources"
# A preview older than this asks for a new lookup.
TOKEN_SECONDS = 3600
# The page shows the hits once every search answered, or after this many seconds.
DEADLINE = 5
# Without a filter, the page shows this many of the best hits.
SHOWN = 20


@dataclass(frozen=True)
class Kind:
    """A kind of hit: its filter's label, its row's label, its search and its platform.

    app.css hides the rows of the other kinds by these names; a new kind needs a rule there.
    """

    filter: str | Promise
    label: str | Promise
    search: Callable[[str], list[discovery.SearchResult]]
    platform: str
    # A video's hit names its channel, whose name counts in the ranking too.
    names_channel: bool = False
    # A PeerTube index knows a channel's page, not its feed; subscribing looks the page up.
    names_page: bool = False
    # A Mediathek programme or a talk is saved on its own, not subscribed.
    saves: bool = False


KINDS = {
    "podcast": Kind(gettext_lazy("Podcasts"), gettext_lazy("Podcast"), discovery.search, "podcast"),
    "channel": Kind(
        gettext_lazy("YouTube channels"),
        gettext_lazy("YouTube channel"),
        discovery.youtube_channel_search,
        "youtube",
    ),
    "video": Kind(
        gettext_lazy("YouTube videos"),
        gettext_lazy("YouTube video"),
        discovery.youtube_video_search,
        "youtube",
        names_channel=True,
    ),
    "peertube-channel": Kind(
        gettext_lazy("PeerTube channels"),
        gettext_lazy("PeerTube channel"),
        discovery.peertube_channel_search,
        "peertube",
        names_page=True,
    ),
    "peertube-video": Kind(
        gettext_lazy("PeerTube videos"),
        gettext_lazy("PeerTube video"),
        discovery.peertube_video_search,
        "peertube",
        names_channel=True,
        names_page=True,
    ),
    # One search finds both kinds.
    "mediathek-series": Kind(
        gettext_lazy("Mediathek series"),
        # English uses one word for one and several series; German does not.
        pgettext_lazy("one", "Mediathek series"),
        discovery.mediathek_search,
        "mediathek",
    ),
    "mediathek-programme": Kind(
        gettext_lazy("Mediathek programmes"),
        gettext_lazy("Mediathek programme"),
        discovery.mediathek_search,
        "mediathek",
        names_channel=True,
        saves=True,
    ),
    # A conference's hit names its acronym, by which people search too.
    "ccc-conference": Kind(
        gettext_lazy("media.ccc.de conferences"),
        gettext_lazy("media.ccc.de conference"),
        discovery.ccc_conference_search,
        "ccc",
        names_channel=True,
    ),
    "ccc-talk": Kind(
        gettext_lazy("media.ccc.de talks"),
        gettext_lazy("media.ccc.de talk"),
        discovery.ccc_talk_search,
        "ccc",
        names_channel=True,
        saves=True,
    ),
}

# The searches of every request share these threads, so late searches cannot pile up.
SEARCHES = ThreadPoolExecutor(
    max_workers=len({kind.search for kind in KINDS.values()}), thread_name_prefix="search"
)
# Each feed kind as the kind of hit a search finds; see Offer.
FOUND_KINDS = {
    FeedKind.PODCAST: "podcast",
    FeedKind.YOUTUBE: "channel",
    FeedKind.PEERTUBE: "peertube-channel",
    FeedKind.MEDIATHEK: "mediathek-series",
    FeedKind.CCC: "ccc-conference",
}


@dataclass(frozen=True)
class Offer:
    """A feed the page offers before the account's subscriptions are known.

    `kind` is a key of KINDS; a feed found by a link counts as the kind a search would find.
    """

    url: str
    aliases: tuple[str, ...]
    title: str
    kind: str
    icon_url: str
    # The line below the title, such as the kind and the item count.
    detail: str
    # The URL names a page, not a feed; see Kind.names_page.
    page: bool = False
    # What a row saves on its own, a programme or the page `link` names; see Kind.saves.
    programme: discovery.Programme | None = None
    link: str = ""

    @property
    def saves(self) -> bool:
        return KINDS[self.kind].saves


@dataclass(frozen=True)
class Row:
    """An offer as the page shows it."""

    offer: Offer
    # Among the best hits, which the page shows without a filter.
    top: bool
    # The account's subscription's list; empty with the signed token to subscribe.
    subscribed: str
    token: str

    @property
    def picture(self) -> str:
        """The hit's icon, else a programme's page picture, then the feed's stand-in."""

        offer = self.offer
        page = offer.programme.page_url if offer.programme and not offer.icon_url else ""
        candidates = [pictures.PAGE + page] if page else []
        candidates += pictures.feed_icons(offer.url, offer.icon_url)
        return pictures.url(candidates) if candidates else ""


def _rows(user: User, offers: list[Offer], top: int | None = None) -> list[Row]:
    """The rows of `offers`, each marked when the account follows it under any of its URLs.

    The first `top` rows are the best; without `top` every row is.
    """

    urls: dict[str, list[int]] = {}
    for n, offer in enumerate(offers):
        # A programme's or talk's row saves it, whether or not the account follows its source.
        if offer.saves:
            continue
        for url in (offer.url, *offer.aliases):
            urls.setdefault(url, []).append(n)

    following: dict[int, str] = {}
    # A search hit may name a page that became the feed's alias, such as a PeerTube channel's.
    aliased: dict[int, set[str]] = {}

    # A gone feed's page may name another feed now, such as a reused PeerTube channel name.
    current = FeedAlias.objects.filter(url__in=urls).exclude(feed__last_error="gone")
    for feed_id, url in current.values_list("feed_id", "url"):
        aliased.setdefault(feed_id, set()).add(url)

    subscriptions = Subscription.objects.filter(user=user).filter(
        Q(feed__url__in=urls) | Q(feed_id__in=aliased)
    )
    for subscription in subscriptions.select_related("feed"):
        feed = subscription.feed
        for url in {feed.url, *aliased.get(feed.pk, ())} & urls.keys():
            for n in urls[url]:
                following[n] = paths.source_path(feed.pk, str(subscription))

    rows = []
    for n, offer in enumerate(offers):
        if offer.programme:
            signed = {"programme": asdict(offer.programme)}
        elif offer.saves:
            signed = {"url": offer.link}
        else:
            signed = {"url": offer.url, "aliases": list(offer.aliases), "icon": offer.icon_url}
            if offer.page:
                signed["page"] = True

        rows.append(
            Row(
                offer=offer,
                top=top is None or n < top,
                subscribed=following.get(n, ""),
                token="" if n in following else signing.dumps(signed, salt=SALT),
            )
        )

    return rows


def _found(found: discovery.Found) -> Offer:
    feed = found.feed
    parts = [
        str(FeedKind(feed.kind).label),
        ngettext("%(count)d item", "%(count)d items", len(feed.entries))
        % {"count": len(feed.entries)},
    ]
    if dates := [entry.published_at for entry in feed.entries if entry.published_at]:
        parts.append(date_format(max(dates), "SHORT_DATE_FORMAT"))

    return Offer(
        url=feed.url,
        aliases=found.aliases,
        title=feed.title,
        kind=FOUND_KINDS.get(FeedKind(feed.kind), "podcast"),
        icon_url=feed.icon_url,
        detail=" · ".join(parts),
    )


def _hit(hit: discovery.SearchResult) -> Offer:
    detail = " · ".join(filter(None, [str(KINDS[hit.kind].label), hit.author]))
    kind = KINDS[hit.kind]
    return Offer(
        url=hit.url,
        aliases=(),
        title=hit.title,
        kind=hit.kind,
        icon_url=hit.icon_url,
        detail=detail,
        page=kind.names_page,
        programme=hit.programme,
        link=hit.link,
    )


def _search(user: User, term: str) -> dict:
    """The hits of every search the platforms allow, best first, and the notices of failures."""

    try:
        term = discovery.term_of(term)
    except discovery.DiscoveryError:
        return {"notice": _("Enter between 2 and 120 characters to search.")}

    platforms = Platforms.load()
    # Kinds that share a search ask it once.
    searches: dict[Callable, list[str]] = {}
    for name, kind in KINDS.items():
        if getattr(platforms, kind.platform):
            searches.setdefault(kind.search, []).append(name)

    asked = {SEARCHES.submit(search, term): names for search, names in searches.items()}
    done, late = wait(asked, timeout=DEADLINE)

    hits: list[discovery.SearchResult] = []
    failed = {name for future in late for name in asked[future]}
    for future in done:
        try:
            hits += future.result()
        except discovery.DiscoveryError:
            failed.update(asked[future])

    hits.sort(
        key=lambda hit: -score(term, hit.title, hit.author if KINDS[hit.kind].names_channel else "")
    )

    # In the order of KINDS, one notice per platform.
    unavailable = (_unavailable(kind.platform) for name, kind in KINDS.items() if name in failed)
    notices = list(dict.fromkeys(unavailable))

    counts = {name: sum(hit.kind == name for hit in hits) for name in KINDS}
    filters = [(name, KINDS[name].filter, count) for name, count in counts.items() if count]

    return {
        "rows": _rows(user, [_hit(hit) for hit in hits], top=SHOWN),
        "filters": filters,
        "notices": notices,
        "searched": True,
    }


def _unavailable(platform: str) -> str:
    """The notice for a platform whose search failed."""

    match platform:
        case "podcast":
            return _("Apple Podcasts search is unavailable right now. You can still paste a link.")
        case "youtube":
            return _("YouTube search is unavailable right now.")
        case "mediathek":
            return _("The Mediathek search is unavailable right now. Try again later.")
        case "ccc":
            return _("media.ccc.de search is unavailable right now.")

    return _("PeerTube search is unavailable right now.")


@dataclass(frozen=True)
class ItemOffer:
    """One video or episode a link leads to, offered alone beside its feed."""

    title: str
    picture: str
    # The feed it comes from.
    detail: str
    token: str


def _item_offer(link: str, found: list[discovery.Found]) -> ItemOffer | None:
    """The single item a link leads to among the feeds it found, or None."""

    try:
        item = discovery.item_in(link, found)
    except discovery.DiscoveryError:
        return None

    return ItemOffer(
        title=item.entry.title,
        picture=pictures.url([item.entry.image_url]) if item.entry.image_url else "",
        detail=item.found.feed.title,
        token=signing.dumps({"url": link}, salt=SALT),
    )


def _look_up(user: User, text: str) -> dict:
    """The page's result for an entered text: rows, or a notice."""

    match discovery.intent(text):
        case None:
            return {}
        case ("search", term):
            return _search(user, term)
        case (_, link):
            try:
                found = discovery.discover(link)
            except discovery.DiscoveryError as error:
                return {"notice": discovery.explain(error.reason)}

            # A link to one video or episode offers it alone too, from the feeds it found.
            rows = _rows(user, [_found(each) for each in found])
            return {"rows": rows, "item": _item_offer(link, found)}


@require_http_methods(["GET", "POST"])
@login_required
def add_source(request: HtmxHttpRequest) -> HttpResponse:
    """The page to add a source. `?url=` looks a link up at once, for share sheets."""

    user = cast(User, request.user)
    if request.method == "POST" and request.POST.get("action") == "subscribe":
        return _subscribe(request, user)
    if request.method == "POST" and request.POST.get("action") == "save":
        return _save(request, user)

    text = request.POST.get("q", "") if request.method == "POST" else request.GET.get("url", "")
    context = {"q": text, "form": SubscribeForm(auto_id="subscribe-%s")} | _look_up(user, text)

    # A boosted GET swaps #page-content and needs the whole page.
    if request.htmx and request.method == "POST":
        return render(request, "add_source.html#result", context)
    return render(request, "add_source.html", context)


def _notice(
    request: HtmxHttpRequest, text: str, status: int = 200, *, partial: str | None = None
) -> HttpResponse:
    """The result area, or a row's answer, with a notice; htmx swaps a 400 into it too."""

    return render(request, partial or "add_source.html#result", {"notice": text}, status=status)


def _expired(request: HtmxHttpRequest, partial: str | None = None) -> HttpResponse:
    text = _("This preview has expired. Look the link up again.")
    return _notice(request, text, 400, partial=partial)


def _subscribe(request: HtmxHttpRequest, user: User) -> HttpResponse:
    form = SubscribeForm(request.POST)
    if not form.is_valid():
        return _expired(request)

    try:
        signed = signing.loads(form.cleaned_data["token"], salt=SALT, max_age=TOKEN_SECONDS)
        if signed.get("page"):
            found = discovery.peertube_page(signed["url"])
        else:
            # A Mediathek series holds one page; taking every item asks once for more.
            whole = form.cleaned_data["existing"] == "all"
            found = discovery.fetch(signed["url"], signed["aliases"], whole=whole)

        # A YouTube feed names no picture; the search's avatar stands in.
        if not found.feed.icon_url:
            found.feed.icon_url = signed.get("icon", "")
    except signing.BadSignature, KeyError:
        # A programme's token names no feed to subscribe to.
        return _expired(request)
    except discovery.DiscoveryError as error:
        return _notice(request, discovery.explain(error.reason))

    try:
        subscription, _created = library.subscribe(
            user,
            found,
            existing=form.cleaned_data["existing"],
            delivery=form.cleaned_data["delivery"],
        )
    except library.PlatformOffError:
        return _notice(request, str(PLATFORM_OFF))

    return load_page(request, paths.source_path(subscription.feed.pk, str(subscription)))


def _save(request: HtmxHttpRequest, user: User) -> HttpResponse:
    """Saves the item a signed link or programme names, in the inbox or at the end of the queue.

    A search's row keeps the list: its answer replaces the row's form alone.
    """

    at = request.POST.get("at")
    partial = "add_source.html#saved-row" if request.POST.get("in") == "row" else None
    try:
        signed = signing.loads(request.POST.get("token", ""), salt=SALT, max_age=TOKEN_SECONDS)
    except signing.BadSignature:
        return _expired(request, partial)

    if at not in ("inbox", "queue"):
        return _expired(request, partial)

    try:
        if "programme" in signed:
            item = discovery.mediathek_item(discovery.Programme(**signed["programme"]))
        else:
            item = discovery.item(signed["url"])
        entry = library.save(user, item, at)
    except TypeError:
        # A token from before a release may name fields Programme no longer has.
        return _expired(request, partial)
    except discovery.DiscoveryError as error:
        return _notice(request, discovery.explain(error.reason), partial=partial)
    except library.PlatformOffError:
        return _notice(request, str(PLATFORM_OFF), partial=partial)

    message = (
        _("Added %(title)s to the queue.") if at == "queue" else _("Added %(title)s to the inbox.")
    )
    context = {
        "saved": message % {"title": entry.title},
        "saved_link": paths.library_path(Filters(status=at), item=entry),
    }
    return render(request, partial or "add_source.html#result", context)
