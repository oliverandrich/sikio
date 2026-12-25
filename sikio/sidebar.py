# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sidebar of member pages: the lists, tags and subscriptions, each with its count."""

from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from sikio import library, paths, pictures
from sikio.feeds import refresh
from sikio.library import Filters
from sikio.models import Subscription, SubscriptionsShown, Tag, User

# The library's lists: status, label and icon. library.COUNTED names those with a count.
VIEWS = [
    ("inbox", _("Inbox"), "inbox"),
    ("queue", _("Queue"), "list-ordered"),
    ("heard", _("History"), "history"),
    ("favourites", _("Favourites"), "star"),
    ("", _("All items"), "library"),
]
CHOICES = [(SubscriptionsShown.NEW, _("New")), (SubscriptionsShown.ALL, _("All"))]


def list_title(filters: Filters) -> str:
    """The name of the list `filters` selects, outside a feed or tag."""

    return next(str(label) for status, label, _ in VIEWS if status == filters.status)


def view_id(status: str) -> str:
    return f"view-{status or 'all'}"


def tag_id(pk: int) -> str:
    return f"tag-{pk}"


def source_id(pk: int) -> str:
    return f"source-{pk}"


def counts(user: User, tally: library.Tally) -> list[dict]:
    """Every link's id and count, zero included, without the pictures and URLs of sidebar().

    It names every subscription, also those the sidebar leaves out; a page without the link
    ignores its count.
    """

    # The tally names every tag with a feed; one without stays at zero. It leaves out feeds
    # without unfinished entries, whose count may just have dropped to zero.
    feeds = Subscription.objects.filter(user=user).values_list("feed", flat=True)
    return [
        *({"id": view_id(status), "count": tally.lists.get(status, 0)} for status, *_ in VIEWS),
        *({"id": tag_id(pk), "count": count} for pk, count in tally.tags.items()),
        *({"id": source_id(pk), "count": tally.sources.get(pk, 0)} for pk in feeds),
    ]


def sidebar(user: User, filters: Filters | None, counts: library.Tally) -> dict:
    """The sidebar's links, each with its count and whether it is the page's place.

    `counts` is `library.tally(user)`, so they ignore the page's filters: a list counts all
    its items, a feed or tag its unfinished ones. Without `filters`, as on the settings, no
    link is the page's place.
    """

    if filters is None:
        # No list, feed or tag is "nothing"; an empty status would mark all items.
        filters, within = Filters(), False
    else:
        within = filters.feed is None and filters.tag is None

    views = [
        {
            "id": view_id(status),
            "status": status,
            "label": label,
            "icon": icon,
            "url": paths.library_path(Filters(status=status)),
            "count": counts.lists.get(status, 0),
            "active": within and filters.status == status,
        }
        for status, label, icon in VIEWS
    ]
    tags = [
        {
            "id": tag_id(tag.pk),
            "label": tag.name,
            "icon": "tag",
            "url": paths.library_path(Filters(status="open", tag=tag.pk), name=tag.name),
            "count": counts.tags.get(tag.pk, 0),
            "active": filters.tag == tag.pk,
        }
        for tag in Tag.objects.filter(user=user).order_by(Lower("name"))
    ]

    subscriptions = sorted(
        Subscription.objects.filter(user=user).select_related("feed"),
        key=lambda subscription: str(subscription).casefold(),
    )

    shown = user.subscriptions_shown
    rows = []
    for subscription in subscriptions:
        feed, name = subscription.feed, str(subscription)
        count = counts.sources.get(feed.pk, 0)
        active = filters.feed == feed.pk
        if shown == SubscriptionsShown.NEW and not (count or feed.last_error or active):
            continue

        icons = pictures.source_icons(feed)
        rows.append(
            {
                "id": source_id(feed.pk),
                "label": name,
                "image": pictures.url(icons) if icons else "",
                "url": paths.source_path(feed.pk, name),
                "count": count,
                "active": active,
                "problem": refresh.explain(feed.last_error),
            }
        )

    return {
        "views": views,
        "tags": tags,
        "subscriptions": rows,
        "shown": shown,
        "choices": CHOICES,
        "subscribed": bool(subscriptions),
    }
